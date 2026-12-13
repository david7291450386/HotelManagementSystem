"""Единый формат ошибок HTTP API."""

from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.exceptions import HTTPException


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


def server_error() -> JSONResponse:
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
        return error(
            exc.status_code,
            codes.get(exc.status_code, "http_error"),
            messages.get(exc.detail, exc.detail),
            exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        issue = exc.errors()[0]
        # Возвращаем только собственные сообщения проверок, без входного тела.
        cause = issue.get("ctx", {}).get("error")
        if isinstance(cause, ValueError):
            detail = str(cause)
        elif issue["type"] == "json_invalid":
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
        if (
            isinstance(exc.orig, UniqueViolation)
            and exc.orig.diag.table_name == "rooms"
        ):
            return error(409, "conflict", "Такой номер уже существует")
        if isinstance(exc.orig, ForeignKeyViolation):
            return error(
                409, "conflict", "Нельзя удалить запись с историей бронирований"
            )
        return server_error()

    @app.exception_handler(OperationalError)
    async def unavailable(request: Request, exc: OperationalError) -> JSONResponse:
        return error(503, "database_unavailable", "База данных временно недоступна")

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        return server_error()
