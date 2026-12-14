import unittest

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from httpx import Response
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from sqlalchemy.exc import IntegrityError, OperationalError

from hotel.api import create_app


class ErrorTests(unittest.TestCase):
    """Эти запросы не открывают соединений с PostgreSQL."""

    def setUp(self) -> None:
        app = create_app("postgresql+psycopg://")

        @app.get("/failure/{value}")
        def fail() -> None:
            raise self.failure

        self.client = self.enterContext(TestClient(app, raise_server_exceptions=False))

    def request_error(self, exc: Exception) -> Response:
        self.failure = exc
        return self.client.get("/failure/private-path?name=private-name")

    def test_http_error_with_structured_detail(self) -> None:
        for detail in [{"field": "name"}, ["name", "number"]]:
            with self.subTest(detail=detail):
                result = self.request_error(
                    HTTPException(400, detail, headers={"X-Test": "ok"})
                )
                self.assertEqual(result.status_code, 400)
                self.assertEqual(result.headers["X-Test"], "ok")
                self.assertEqual(
                    result.json(), {"code": "http_error", "detail": str(detail)}
                )

    def test_validation_without_details_or_context(self) -> None:
        for errors, message in [
            ([], "Проверьте данные запроса"),
            ([{"ctx": None, "loc": ("body", "name")}], "Проверьте поле «имя гостя»"),
            ([{"type": "json_invalid"}], "Некорректный JSON"),
        ]:
            with self.subTest(errors=errors):
                result = self.request_error(RequestValidationError(errors))
                self.assertEqual(result.status_code, 422)
                self.assertEqual(
                    result.json(), {"code": "validation_error", "detail": message}
                )

    def test_database_conflicts_without_table_details(self) -> None:
        for cause, message in [
            (UniqueViolation(), "Нарушение уникальности данных"),
            (ForeignKeyViolation(), "Нарушение ссылочной целостности"),
        ]:
            with self.subTest(cause=type(cause).__name__):
                result = self.request_error(IntegrityError("private query", {}, cause))
                self.assertEqual(result.status_code, 409)
                self.assertEqual(result.json(), {"code": "conflict", "detail": message})

    def test_internal_errors_are_logged_without_private_data(self) -> None:
        cause = RuntimeError("internal detail")
        for exc, status, code in [
            (cause, 500, "internal_error"),
            (IntegrityError("private query", {}, cause), 500, "internal_error"),
            (OperationalError("private query", {}, cause), 503, "database_unavailable"),
        ]:
            with self.subTest(error=type(exc).__name__):
                with self.assertLogs("hotel.errors", level="ERROR") as logs:
                    result = self.request_error(exc)
                self.assertEqual(result.status_code, status)
                self.assertEqual(set(result.json()), {"code", "detail"})
                self.assertEqual(result.json()["code"], code)
                log = "\n".join(logs.output)
                self.assertIn(type(exc).__name__, log)
                self.assertIn("/failure/{value}", log)
                for private in (
                    "internal detail",
                    "private query",
                    "private-path",
                    "private-name",
                ):
                    self.assertNotIn(private, log)
                    self.assertNotIn(private, result.text)

    def test_http_errors_keep_headers(self) -> None:
        unknown = self.client.get("/missing")
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(unknown.json()["code"], "not_found")
        self.assertEqual(unknown.json()["detail"], "Ресурс не найден")
        wrong = self.client.put("/rooms")
        self.assertEqual(wrong.status_code, 405)
        self.assertIn("allow", wrong.headers)
        self.assertEqual(wrong.json()["code"], "method_not_allowed")

    def test_request_validation_and_schema(self) -> None:
        for result in [
            self.client.post(
                "/rooms", content="{", headers={"Content-Type": "application/json"}
            ),
            self.client.get("/rooms/occupancy?start=invalid"),
            self.client.put("/guests/3", json={"name": "  "}),
            self.client.get("/bookings/2147483648"),
        ]:
            self.assertEqual(result.status_code, 422)
            self.assertEqual(result.json()["code"], "validation_error")
            self.assertIsInstance(result.json()["detail"], str)
        paths = self.client.get("/openapi.json").json()["paths"]
        responses = paths["/rooms/{number}"]["put"]["responses"]
        for status in ("404", "409", "422", "500", "503"):
            schema = responses[status]["content"]["application/json"]["schema"]
            self.assertEqual(schema["$ref"], "#/components/schemas/ApiError")
