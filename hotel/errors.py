"""Единый формат ошибок HTTP API."""

import logging
from collections.abc import Mapping
from traceback import walk_tb

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)


class ApiError(BaseModel):
    code: str
    detail: str


def error(
    status: int, code: str, detail: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        ApiError(code=code, detail=detail).model_dump(),
        status_code=status,
        headers=headers,
    )


def log_failure(request: Request, exc: Exception) -> None:
    # Текст исключения и фактический URL могут содержать SQL и данные гостей.
    route = getattr(request.scope.get("route"), "path", "-")
    trace = " -> ".join(
        f"{frame.f_globals.get('__name__')}.{frame.f_code.co_name}:{line}"
        for frame, line in walk_tb(exc.__traceback__)
    )
    logger.error("%s %s: %s [%s]", request.method, route, type(exc).__name__, trace)


def server_error(request: Request, exc: Exception) -> JSONResponse:
    log_failure(request, exc)
    return error(500, "internal_error", "Внутренняя ошибка сервера")


def register_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        codes = {
            404: "not_found",
            405: "method_not_allowed",
            409: "conflict",
            422: "validation_error",
        }
        messages = {
            "Not Found": "Ресурс не найден",
            "Method Not Allowed": "Метод не поддерживается",
        }
        raw_detail = exc.detail
        if isinstance(raw_detail, str):
            detail = messages.get(raw_detail, raw_detail)
        else:
            detail = str(raw_detail)
        return error(
            exc.status_code,
            codes.get(exc.status_code, "http_error"),
            detail,
            exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        if not errors:
            return error(422, "validation_error", "Проверьте данные запроса")
        issue = errors[0]
        # Возвращаем только собственные сообщения проверок, без входного тела.
        ctx = issue.get("ctx") or {}
        cause = ctx.get("error")
        if isinstance(cause, ValueError):
            detail = str(cause)
        elif issue.get("type") == "json_invalid":
            detail = "Некорректный JSON"
        else:
            fields = {
                "number": "номер комнаты",
                "room_number": "номер комнаты",
                "name": "имя гостя",
                "capacity": "вместимость",
                "nightly_rate": "цена за ночь",
                "guests": "число гостей",
                "arrival": "дата заезда",
                "departure": "дата выезда",
                "start": "первая ночь",
                "guest_id": "номер карточки",
                "booking_id": "номер брони",
            }
            field = fields.get(issue["loc"][-1]) if issue.get("loc") else None
            detail = (
                f"Проверьте поле «{field}»" if field else "Проверьте данные запроса"
            )
        return error(422, "validation_error", detail)

    @app.exception_handler(IntegrityError)
    async def integrity(request: Request, exc: IntegrityError) -> JSONResponse:
        # Ограничения БД действуют и при одновременных запросах.
        orig = exc.orig
        table = getattr(getattr(orig, "diag", None), "table_name", None)
        if isinstance(orig, UniqueViolation):
            if table == "rooms":
                return error(409, "conflict", "Такой номер уже существует")
            return error(409, "conflict", "Нарушение уникальности данных")
        if isinstance(orig, ForeignKeyViolation):
            if request.method == "DELETE" and table == "bookings":
                return error(
                    409, "conflict", "Нельзя удалить запись с историей бронирований"
                )
            return error(409, "conflict", "Нарушение ссылочной целостности")
        return server_error(request, exc)

    @app.exception_handler(OperationalError)
    async def unavailable(request: Request, exc: OperationalError) -> JSONResponse:
        log_failure(request, exc)
        return error(503, "database_unavailable", "База данных временно недоступна")

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        return server_error(request, exc)
