import unittest

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from hotel.api import create_app


class ErrorTests(unittest.TestCase):
    """Эти запросы не открывают соединений с PostgreSQL."""

    def setUp(self) -> None:
        app = create_app("postgresql+psycopg://")

        @app.get("/unexpected")
        def unexpected() -> None:
            raise RuntimeError("internal detail")

        @app.get("/unavailable")
        def unavailable() -> None:
            raise OperationalError("private query", {}, RuntimeError("internal detail"))

        self.client = self.enterContext(TestClient(app, raise_server_exceptions=False))

    def test_internal_errors_hide_details(self) -> None:
        for path, status, code in [
            ("/unexpected", 500, "internal_error"),
            ("/unavailable", 503, "database_unavailable"),
        ]:
            with self.subTest(path=path):
                result = self.client.get(path)
                self.assertEqual(result.status_code, status)
                self.assertEqual(set(result.json()), {"code", "detail"})
                self.assertEqual(result.json()["code"], code)
                self.assertNotIn("internal detail", result.text)
                self.assertNotIn("private query", result.text)

    def test_http_errors_keep_headers(self) -> None:
        unknown = self.client.get("/missing")
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(unknown.json()["code"], "not_found")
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
