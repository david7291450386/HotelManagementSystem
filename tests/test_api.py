import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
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

    def test_room_crud(self) -> None:
        path = f"/rooms/{self.number}"
        self.assertEqual(self.client.delete(path).status_code, 204)
        self.assertEqual(self.client.get(path).status_code, 404)
        values = {"capacity": 4, "nightly_rate": 4300}
        self.assertEqual(self.client.put(path, json=values).status_code, 404)
        body = {"number": f" {self.number} ", **values}
        created = self.client.post("/rooms", json=body)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json(), {"number": self.number, **values})
        duplicate = self.client.post("/rooms", json=body)
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["code"], "conflict")
        self.assertEqual(duplicate.json()["detail"], "Такой номер уже существует")
        changed = self.client.put(path, json={"capacity": 1, "nightly_rate": 0})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json(), self.client.get(path).json())
        self.assertIn(changed.json(), self.client.get("/rooms").json())
        self.assertNotIn(self.number, self.available_numbers())
        self.assertEqual(self.client.delete(path).content, b"")
        self.assertEqual(self.client.delete(path).status_code, 404)

    def test_invalid_rooms(self) -> None:
        room = {"capacity": 1, "nightly_rate": 3000, "number": self.number}
        for patch in (
            {"capacity": 0},
            {"capacity": True},
            {"nightly_rate": -1},
            {"nightly_rate": 2147483648},
            {"number": " "},
            {"number": "1/2"},
            {"number": "available"},
            {"number": "occupancy"},
            {"number": "\x00"},
        ):
            with self.subTest(patch=patch):
                result = self.client.post("/rooms", json={**room, **patch})
                self.assertEqual(result.status_code, 422)
        path = f"/rooms/{self.number}"
        self.assertEqual(self.client.put(path, json=room).status_code, 422)
        self.assertEqual(self.client.get(path).json()["capacity"], 2)

    def test_edit_and_remove_guest(self) -> None:
        path = f"/guests/{self.guest_id}"
        name = f"Гость {self.number}"
        result = self.client.put(path, json={"name": f" {name} "})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {"id": self.guest_id, "name": name})
        self.assertEqual(self.client.put(path, json={"name": "\t"}).status_code, 422)
        self.assertEqual(self.client.get(path).json()["name"], name)
        removed = self.client.delete(path)
        self.assertEqual(removed.status_code, 204)
        self.assertEqual(removed.content, b"")
        self.assertEqual(self.client.delete(path).status_code, 404)
        self.assertEqual(self.client.put(path, json={"name": name}).status_code, 404)
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_changes_protect_booking_history(self) -> None:
        room = f"/rooms/{self.number}"
        guest = f"/guests/{self.guest_id}"
        created = self.client.post("/bookings", json=self.request).json()
        smaller = {"capacity": 1, "nightly_rate": 4400}
        self.assertEqual(self.client.put(room, json=smaller).status_code, 409)
        self.assertEqual(self.client.get(room).json()["nightly_rate"], 3000)
        self.client.put(guest, json={"name": "Анна Иванова"})
        for path in (room, guest):
            self.assertEqual(self.client.delete(path).status_code, 409)
        self.client.post(f"/bookings/{created['id']}/cancel")
        self.assertEqual(self.client.put(room, json=smaller).status_code, 200)
        for path in (room, guest):
            response = self.client.delete(path)
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json()["code"], "conflict")
            self.assertEqual(
                response.json()["detail"],
                "Нельзя удалить запись с историей бронирований",
            )
        card = self.client.get(guest).json()
        self.assertEqual(card["name"], "Анна Иванова")
        self.assertEqual(card["bookings"], [{**created, "cancelled": True}])

    def test_capacity_change_and_simultaneous_booking(self) -> None:
        start = Barrier(2, timeout=10)
        path = f"/rooms/{self.number}"

        def resize() -> int:
            start.wait()
            return self.client.put(
                path, json={"capacity": 1, "nightly_rate": 3000}
            ).status_code

        def book() -> int:
            start.wait()
            return self.client.post("/bookings", json=self.request).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            update = pool.submit(resize)
            booking = pool.submit(book)
            statuses = update.result(), booking.result()

        # Побеждает тот запрос, который первым заблокировал строку номера.
        self.assertIn(statuses, {(200, 422), (409, 201)})
        capacity = self.client.get(path).json()["capacity"]
        self.assertEqual(capacity, 1 if statuses[0] == 200 else 2)

    def test_changed_rate_requires_new_confirmation(self) -> None:
        self.client.put(
            f"/rooms/{self.number}", json={"capacity": 2, "nightly_rate": 4000}
        )
        old = {**self.request, "expected_nightly_rate": 3000}
        self.assertEqual(self.client.post("/bookings", json=old).status_code, 409)
        self.assertIn(self.number, self.available_numbers())
        new = {**self.request, "expected_nightly_rate": 4000}
        booking = self.client.post("/bookings", json=new)
        self.assertEqual(booking.status_code, 201)
        self.assertEqual(booking.json()["total_price"], 8000)

    def test_bed_load_counts_people_not_room_capacity(self) -> None:
        def week():
            return self.client.get("/rooms/occupancy?start=2026-12-11").json()

        before = week()
        total = sum(r["capacity"] for r in self.client.get("/rooms").json())
        first = self.client.post("/bookings", json={**self.request, "guests": 1}).json()
        self.client.post(
            "/bookings",
            json={**self.request, "arrival": "2026-12-12", "departure": "2026-12-13"},
        )
        data = week()
        self.assertEqual(data["total_beds"], total)
        self.assertEqual(len(data["daily"]), 7)
        for i, n in enumerate([1, 2, 0, 0, 0, 0, 0]):
            count = before["daily"][i]["booked_beds"] + n
            self.assertEqual(
                data["daily"][i],
                {
                    "night": data["dates"][i],
                    "booked_beds": count,
                    "percent": round(100 * count / total, 1),
                },
            )
        self.client.post(f"/bookings/{first['id']}/cancel")
        self.assertEqual(week()["daily"][0], before["daily"][0])
        self.assertEqual(week()["daily"][1], data["daily"][1])
        end = self.client.get("/rooms/occupancy?start=9999-12-25").json()
        self.assertEqual(end["daily"][-1]["night"], "9999-12-31")
