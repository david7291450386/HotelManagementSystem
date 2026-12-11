import os
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session

from hotel.api import create_app
from hotel.storage import BookingRecord, GuestRecord, RoomRecord


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Требуется тестовая PostgreSQL")
class BookingApiTests(unittest.TestCase):
    def setUp(self) -> None:
        url = os.environ["TEST_DATABASE_URL"]
        self.engine = create_engine(url)
        self.addCleanup(self.engine.dispose)
        self.number = uuid4().hex
        with Session(self.engine) as session, session.begin():
            guest = GuestRecord(name="Анна")
            session.add_all(
                [guest, RoomRecord(number=self.number, capacity=2, nightly_rate=3000)]
            )
            session.flush()
            self.guest_id = guest.id
        self.addCleanup(self.remove_test_records)
        self.client = self.enterContext(TestClient(create_app(url)))
        self.stay = {"arrival": "2026-12-10", "departure": "2026-12-12", "guests": 2}
        self.request = {
            **self.stay,
            "room_number": self.number,
            "guest_id": self.guest_id,
        }

    def remove_test_records(self) -> None:
        with Session(self.engine) as session, session.begin():
            session.execute(
                delete(BookingRecord).where(BookingRecord.room_number == self.number)
            )
            session.execute(delete(RoomRecord).where(RoomRecord.number == self.number))
            session.execute(delete(GuestRecord).where(GuestRecord.id == self.guest_id))

    def available_numbers(self) -> list[str]:
        found = self.client.get("/rooms/available", params=self.stay)
        self.assertEqual(found.status_code, 200)
        return [room["number"] for room in found.json()]

    def test_booking_lifecycle(self) -> None:
        self.assertEqual(self.client.get("/docs").status_code, 200)
        self.assertIn(
            "/rooms/available", self.client.get("/openapi.json").json()["paths"]
        )
        self.assertIn(self.number, self.available_numbers())
        created = self.client.post("/bookings", json=self.request)
        self.assertEqual(created.status_code, 201)
        booking = created.json()
        self.assertEqual(booking["total_price"], 6000)
        path = f"/bookings/{booking['id']}"
        self.assertEqual(self.client.get(path).json(), booking)
        self.assertNotIn(self.number, self.available_numbers())
        self.assertEqual(
            self.client.post("/bookings", json=self.request).status_code, 409
        )
        for _ in range(2):
            cancelled = self.client.post(f"{path}/cancel")
            self.assertEqual(cancelled.status_code, 200)
            self.assertTrue(cancelled.json()["cancelled"])
        self.assertIn(self.number, self.available_numbers())
        self.assertEqual(
            self.client.post("/bookings", json=self.request).status_code, 201
        )

    def test_request_errors(self) -> None:
        for changes, expected in [
            ({"departure": self.stay["arrival"]}, 422),
            ({"guests": 3}, 422),
            ({"guests": 0}, 422),
            ({"room_number": uuid4().hex}, 404),
            ({"guest_id": 2147483647}, 404),
        ]:
            with self.subTest(changes=changes):
                response = self.client.post(
                    "/bookings", json={**self.request, **changes}
                )
                self.assertEqual(response.status_code, expected)
        invalid = {**self.stay, "departure": "2026-12-09"}
        self.assertEqual(
            self.client.get("/rooms/available", params=invalid).status_code, 422
        )
        self.assertEqual(self.client.get("/bookings/0").status_code, 404)
        self.assertEqual(self.client.post("/bookings/0/cancel").status_code, 404)
        self.assertIn(self.number, self.available_numbers())

    def test_existing_guest_with_blank_name_cannot_book(self) -> None:
        with Session(self.engine) as session, session.begin():
            guest = session.get(GuestRecord, self.guest_id)
            assert guest is not None
            guest.name = "\t"
        response = self.client.post("/bookings", json=self.request)
        self.assertEqual(response.status_code, 404)
        self.assertIn(self.number, self.available_numbers())
