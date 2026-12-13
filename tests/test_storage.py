import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from uuid import uuid4

from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session

from hotel.storage import (
    BookingRecord,
    GuestRecord,
    Occupancy,
    RoomRecord,
    cancel_booking,
    confirm_booking,
    find_rooms,
)

ARRIVAL = date(2026, 12, 10)
DEPARTURE = date(2026, 12, 12)


class LoadTests(unittest.TestCase):
    def test_no_rooms(self) -> None:
        empty = Occupancy({}, 0, {ARRIVAL: 0})
        self.assertEqual(empty.percent(ARRIVAL), 0.0)

    def test_percent_is_rounded_per_night(self) -> None:
        week = Occupancy({"101": [ARRIVAL, DEPARTURE]}, 3, {ARRIVAL: 1, DEPARTURE: 3})
        self.assertEqual(week.percent(ARRIVAL), 33.3)
        self.assertEqual(week.percent(DEPARTURE), 100.0)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Требуется тестовая PostgreSQL")
class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(os.environ["TEST_DATABASE_URL"])
        self.addCleanup(self.engine.dispose)
        self.number = uuid4().hex
        with Session(self.engine) as session, session.begin():
            room = RoomRecord(number=self.number, capacity=2, nightly_rate=3000)
            guest = GuestRecord(name="Анна")
            session.add_all([room, guest])
            session.flush()
            self.guest_id = guest.id
        self.addCleanup(self.remove_test_records)

    def remove_test_records(self) -> None:
        with Session(self.engine) as session, session.begin():
            session.execute(
                delete(BookingRecord).where(BookingRecord.room_number == self.number)
            )
            session.execute(delete(RoomRecord).where(RoomRecord.number == self.number))
            session.execute(delete(GuestRecord).where(GuestRecord.id == self.guest_id))

    def test_booking_survives_reconnect_and_rate_change(self) -> None:
        with Session(self.engine) as session, session.begin():
            booking = confirm_booking(
                session, self.number, self.guest_id, 2, ARRIVAL, DEPARTURE
            )
            assert booking is not None
            booking_id = booking.id
            room = session.get(RoomRecord, self.number)
            assert room is not None
            room.nightly_rate = 4500
        self.engine.dispose()
        with Session(self.engine) as session:
            stored = session.get(BookingRecord, booking_id)
            assert stored is not None
            self.assertEqual(stored.guest_id, self.guest_id)
            self.assertEqual(stored.room_number, self.number)
            self.assertEqual(stored.nightly_rate, 3000)
            self.assertEqual(stored.total_price, 6000)
            self.assertFalse(stored.cancelled)

    def test_availability_conflict_and_cancellation(self) -> None:
        with Session(self.engine) as session, session.begin():
            self.assertIsNone(
                confirm_booking(
                    session, self.number, self.guest_id, 3, ARRIVAL, DEPARTURE
                )
            )
            self.assertIsNone(
                confirm_booking(
                    session, self.number, self.guest_id, 1, ARRIVAL, ARRIVAL
                )
            )
            first = confirm_booking(
                session, self.number, self.guest_id, 1, ARRIVAL, DEPARTURE
            )
            assert first is not None
            self.assertIsNone(
                confirm_booking(
                    session, self.number, self.guest_id, 1, ARRIVAL, DEPARTURE
                )
            )
            self.assertNotIn(
                self.number,
                [r.number for r in find_rooms(session, ARRIVAL, DEPARTURE, 1)],
            )
            self.assertIsNotNone(
                confirm_booking(
                    session,
                    self.number,
                    self.guest_id,
                    1,
                    DEPARTURE,
                    date(2026, 12, 13),
                )
            )
            cancel_booking(session, first.id)
            self.assertIn(
                self.number,
                [r.number for r in find_rooms(session, ARRIVAL, DEPARTURE, 2)],
            )
            second = confirm_booking(
                session, self.number, self.guest_id, 2, ARRIVAL, DEPARTURE
            )
            assert second is not None
            self.assertNotEqual(first.id, second.id)
            self.assertTrue(first.cancelled)

    def test_separate_connections_cannot_book_same_room_twice(self) -> None:
        start = Barrier(2, timeout=10)

        def confirm() -> bool:
            with Session(self.engine) as session, session.begin():
                start.wait()
                return (
                    confirm_booking(
                        session, self.number, self.guest_id, 1, ARRIVAL, DEPARTURE
                    )
                    is not None
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(confirm) for _ in range(2)]
            self.assertEqual(sum(f.result() for f in attempts), 1)
