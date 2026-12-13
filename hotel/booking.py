from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from enum import Enum
from threading import Lock


def periods_overlap(start: date, end: date, other_start: date, other_end: date) -> bool:
    """День выезда свободен. У пустого или обратного периода нет занятых ночей."""
    return max(start, other_start) < min(end, other_end)


def stay_price(arrival: date, departure: date, nightly_rate: int) -> int:
    return (departure - arrival).days * nightly_rate


class BookingRefusal(Enum):
    ROOM_NOT_FOUND = "Комната не найдена"
    GUEST_NOT_FOUND = "Гость не найден"
    INVALID_DATES = "Дата выезда должна быть позже даты заезда"
    INVALID_GUESTS = "Число гостей должно быть положительным"
    OVER_CAPACITY = "Число гостей превышает вместимость номера"
    OCCUPIED = "Номер занят на выбранные даты"


@dataclass(frozen=True)
class Guest:
    id: int
    name: str

    def __post_init__(self) -> None:
        if self.id <= 0:
            raise ValueError("ID гостя должен быть положительным")
        self.validate_name(self.name)

    @staticmethod
    def validate_name(name: str) -> None:
        if not name.strip():
            raise ValueError("Имя гостя не может быть пустым")


@dataclass(frozen=True)
class Room:
    number: str
    capacity: int
    nightly_rate: int  # Цена за ночь в рублях.

    def check_availability(
        self,
        arrival: date,
        departure: date,
        guests: int,
        occupied: Iterable[tuple[date, date]],
    ) -> BookingRefusal | None:
        if arrival >= departure:
            return BookingRefusal.INVALID_DATES
        if guests < 1:
            return BookingRefusal.INVALID_GUESTS
        if guests > self.capacity:
            return BookingRefusal.OVER_CAPACITY
        if any(
            periods_overlap(arrival, departure, booked_from, booked_until)
            for booked_from, booked_until in occupied
        ):
            return BookingRefusal.OCCUPIED
        return None


@dataclass(frozen=True)
class BookingTerms:
    """Согласованные условия до выдачи номера брони."""

    room: Room
    guest: Guest
    guests: int
    arrival: date
    departure: date

    @property
    def total_price(self) -> int:
        return stay_price(self.arrival, self.departure, self.room.nightly_rate)


@dataclass(frozen=True)
class Booking(BookingTerms):
    id: int
    cancelled: bool = False


def prepare_booking(
    room: Room,
    guest: Guest,
    guests: int,
    arrival: date,
    departure: date,
    occupied: Iterable[tuple[date, date]],
) -> BookingTerms | BookingRefusal:
    refusal = room.check_availability(arrival, departure, guests, occupied)
    if refusal is not None:
        return refusal
    return BookingTerms(room, guest, guests, arrival, departure)


class BookingDesk:
    """Номера и история бронирований одной гостиницы в памяти."""

    def __init__(self, rooms: Iterable[Room]) -> None:
        self._rooms = {room.number: room for room in rooms}
        self._bookings: dict[int, Booking] = {}
        self._next_id = 1
        self._lock = Lock()

    def _occupied(self, number: str) -> Iterable[tuple[date, date]]:
        for booking in self._bookings.values():
            if booking.room.number == number and not booking.cancelled:
                yield booking.arrival, booking.departure

    def find_rooms(self, arrival: date, departure: date, guests: int) -> list[Room]:
        with self._lock:
            return [
                room
                for room in self._rooms.values()
                if room.check_availability(
                    arrival, departure, guests, self._occupied(room.number)
                )
                is None
            ]

    def confirm(
        self, number: str, guest: Guest, guests: int, arrival: date, departure: date
    ) -> Booking | None:
        """Возвращает подтверждённую бронь или None при отказе."""
        with self._lock:
            room = self._rooms.get(number)
            if room is None:
                return None
            terms = prepare_booking(
                room, guest, guests, arrival, departure, self._occupied(number)
            )
            if isinstance(terms, BookingRefusal):
                return None
            booking_id = self._next_id
            booking = Booking(
                terms.room,
                terms.guest,
                terms.guests,
                terms.arrival,
                terms.departure,
                id=booking_id,
            )
            self._bookings[booking_id] = booking
            self._next_id += 1
            return booking

    def cancel(self, booking_id: int) -> Booking | None:
        """Отменяет бронь по номеру. Неизвестному номеру соответствует None."""
        with self._lock:
            booking = self._bookings.get(booking_id)
            if booking is not None and not booking.cancelled:
                booking = replace(booking, cancelled=True)
                self._bookings[booking_id] = booking
            return booking
