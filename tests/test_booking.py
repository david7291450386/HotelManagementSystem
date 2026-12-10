import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

from hotel.booking import Booking, BookingDesk, Guest, Room, periods_overlap

DAVID = Guest(1, "Давид")
ANNA = Guest(2, "Анна")
OLGA = Guest(3, "Ольга")

ARRIVAL = date(2026, 12, 10)
MIDDLE = date(2026, 12, 11)
DEPARTURE = date(2026, 12, 12)
NEXT_DAY = date(2026, 12, 13)


class BookingPeriodTests(unittest.TestCase):
    def test_shared_night_overlaps(self) -> None:
        self.assertTrue(periods_overlap(ARRIVAL, DEPARTURE, MIDDLE, NEXT_DAY))

    def test_arrival_on_departure_day_is_free(self) -> None:
        self.assertFalse(periods_overlap(ARRIVAL, DEPARTURE, DEPARTURE, NEXT_DAY))

    def test_empty_or_reversed_period_has_no_shared_nights(self) -> None:
        for start, end in [(MIDDLE, MIDDLE), (DEPARTURE, MIDDLE)]:
            with self.subTest(start=start, end=end):
                self.assertFalse(periods_overlap(start, end, ARRIVAL, NEXT_DAY))
                self.assertFalse(periods_overlap(ARRIVAL, NEXT_DAY, start, end))


class BookingDeskTests(unittest.TestCase):
    def setUp(self) -> None:
        self.double = Room("204", 2, 3000)
        self.single = Room("205", 1, 2000)
        self.desk = BookingDesk([self.double, self.single])

    def test_search_checks_capacity(self) -> None:
        self.assertEqual(self.desk.find_rooms(ARRIVAL, DEPARTURE, 2), [self.double])
        self.assertEqual(self.desk.find_rooms(ARRIVAL, DEPARTURE, 3), [])

    def test_confirm_records_guest_and_price_for_two_nights(self) -> None:
        booking = self.desk.confirm("204", DAVID, 2, ARRIVAL, DEPARTURE)
        self.assertIsNotNone(booking)
        assert booking is not None
        self.assertEqual(booking.guest, DAVID)
        self.assertEqual(booking.total_price, 6000)
        self.assertFalse(booking.cancelled)

    def test_conflict_blocks_only_the_booked_room_and_nights(self) -> None:
        self.desk.confirm("204", DAVID, 2, ARRIVAL, DEPARTURE)
        self.assertEqual(self.desk.find_rooms(MIDDLE, NEXT_DAY, 1), [self.single])
        self.assertIsNone(self.desk.confirm("204", ANNA, 1, MIDDLE, NEXT_DAY))
        self.assertIsNotNone(self.desk.confirm("205", ANNA, 1, MIDDLE, NEXT_DAY))
        self.assertIsNotNone(self.desk.confirm("204", OLGA, 1, DEPARTURE, NEXT_DAY))

    def test_invalid_requests_leave_room_available(self) -> None:
        for start, end, guests in [
            (MIDDLE, MIDDLE, 1),
            (DEPARTURE, ARRIVAL, 1),
            (ARRIVAL, DEPARTURE, 0),
            (ARRIVAL, DEPARTURE, -1),
            (ARRIVAL, DEPARTURE, 3),
        ]:
            with self.subTest(start=start, end=end, guests=guests):
                self.assertEqual(self.desk.find_rooms(start, end, guests), [])
                self.assertIsNone(self.desk.confirm("204", ANNA, guests, start, end))
        self.assertIsNone(self.desk.confirm("999", ANNA, 1, ARRIVAL, DEPARTURE))
        self.assertIsNone(
            self.desk.confirm("204", Guest(4, " "), 1, ARRIVAL, DEPARTURE)
        )
        self.assertEqual(self.desk.find_rooms(ARRIVAL, DEPARTURE, 2), [self.double])

    def test_cancel_releases_dates_and_preserves_new_booking(self) -> None:
        first = self.desk.confirm("204", DAVID, 2, ARRIVAL, DEPARTURE)
        assert first is not None
        cancelled = self.desk.cancel(first.id)
        assert cancelled is not None
        self.assertTrue(cancelled.cancelled)
        self.assertEqual(self.desk.find_rooms(ARRIVAL, DEPARTURE, 2), [self.double])
        second = self.desk.confirm("204", ANNA, 2, ARRIVAL, DEPARTURE)
        assert second is not None
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(self.desk.cancel(first.id), cancelled)
        self.assertIsNone(self.desk.cancel(999))
        self.assertEqual(self.desk.find_rooms(ARRIVAL, DEPARTURE, 2), [])

    def confirm_together(
        self, first_room: str, second_room: str
    ) -> tuple[Booking | None, Booking | None]:
        start = Barrier(2, timeout=5)

        def confirm(room: str, guest: Guest) -> Booking | None:
            start.wait()
            return self.desk.confirm(room, guest, 1, ARRIVAL, DEPARTURE)

        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(confirm, first_room, ANNA)
            second = workers.submit(confirm, second_room, OLGA)
            return first.result(), second.result()

    def test_two_confirmations_for_one_room_allow_only_one_booking(self) -> None:
        results = self.confirm_together("204", "204")
        confirmed = [booking for booking in results if booking is not None]

        self.assertEqual(len(confirmed), 1)
        self.assertEqual(self.desk.find_rooms(ARRIVAL, DEPARTURE, 1), [self.single])
        self.desk.cancel(confirmed[0].id)
        self.assertIn(self.double, self.desk.find_rooms(ARRIVAL, DEPARTURE, 1))

    def test_parallel_bookings_for_different_rooms_have_distinct_ids(self) -> None:
        first, second = self.confirm_together("204", "205")

        assert first is not None and second is not None
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(self.desk.find_rooms(ARRIVAL, DEPARTURE, 1), [])
        self.desk.cancel(first.id)
        self.assertEqual(self.desk.find_rooms(ARRIVAL, DEPARTURE, 1), [self.double])
        self.desk.cancel(second.id)
        self.assertCountEqual(
            self.desk.find_rooms(ARRIVAL, DEPARTURE, 1), [self.double, self.single]
        )
