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
        self.extra_guests: list[int] = []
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
            session.execute(
                delete(GuestRecord).where(
                    GuestRecord.id.in_([self.guest_id, *self.extra_guests])
                )
            )

    def available_numbers(self) -> list[str]:
        found = self.client.get("/rooms/available", params=self.stay)
        self.assertEqual(found.status_code, 200)
        return [room["number"] for room in found.json()]

    def test_guest_card_lifecycle(self) -> None:
        self.assertEqual(
            self.client.post("/guests", json={"name": " \t"}).status_code, 422
        )
        name = f"Гость_{self.number}"
        for _ in range(2):
            created = self.client.post("/guests", json={"name": f" {name} "})
            self.assertEqual(created.status_code, 201)
            self.extra_guests.append(created.json()["id"])
            self.assertEqual(created.json()["name"], name)
        matches = self.client.get("/guests", params={"name": self.number[:12]}).json()
        self.assertEqual([g["id"] for g in matches], self.extra_guests)
        first, second = self.extra_guests
        created = self.client.post(
            "/bookings", json={**self.request, "guest_id": first}
        )
        self.assertEqual(created.status_code, 201)
        booking = created.json()
        path = f"/guests/{first}"
        self.assertEqual(self.client.get(path).json()["bookings"], [booking])
        self.assertEqual(self.client.get(f"/guests/{second}").json()["bookings"], [])
        self.client.post(f"/bookings/{booking['id']}/cancel")
        self.assertTrue(self.client.get(path).json()["bookings"][0]["cancelled"])
        self.assertEqual(self.client.get("/guests/0").status_code, 404)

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

    def test_occupancy_week(self) -> None:
        def nights(start: str) -> list[str]:
            response = self.client.get("/rooms/occupancy", params={"start": start})
            self.assertEqual(response.status_code, 200)
            week = response.json()
            self.assertEqual(week["dates"][0], start)
            self.assertEqual(len(week["dates"]), 7)
            return week["rooms"][self.number]

        self.assertEqual(nights("2026-12-10"), [])
        first = self.client.post("/bookings", json=self.request)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(nights("2026-12-10"), ["2026-12-10", "2026-12-11"])
        self.assertEqual(nights("2026-12-04"), ["2026-12-10"])
        self.assertEqual(nights("2026-12-11"), ["2026-12-11"])
        self.assertEqual(nights("2026-12-12"), [])
        second = self.client.post(
            "/bookings",
            json={**self.request, "arrival": "2026-12-12", "departure": "2026-12-13"},
        )
        self.assertEqual(second.status_code, 201)
        cancelled = self.client.post(f"/bookings/{first.json()['id']}/cancel")
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(nights("2026-12-10"), ["2026-12-12"])
        for invalid in ("2026-02-30", "9999-12-26"):
            self.assertEqual(
                self.client.get(
                    "/rooms/occupancy", params={"start": invalid}
                ).status_code,
                422,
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
