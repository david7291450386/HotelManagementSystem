from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from threading import Lock


def periods_overlap(start: date, end: date, other_start: date, other_end: date) -> bool:
    """День выезда свободен. У пустого или обратного периода нет занятых ночей."""
    return max(start, other_start) < min(end, other_end)


@dataclass(frozen=True)
class Room:
    number: str
    capacity: int
    nightly_rate: int  # Цена за ночь в рублях.


@dataclass(frozen=True)
class Booking:
    id: int
    room: Room
    guest: str
    guests: int
    arrival: date
    departure: date
    cancelled: bool = False

    @property
    def total_price(self) -> int:
        return (self.departure - self.arrival).days * self.room.nightly_rate


class BookingDesk:
    """Номера и история бронирований одной гостиницы в памяти."""

    def __init__(self, rooms: Iterable[Room]) -> None:
        self._rooms = {room.number: room for room in rooms}
        self._bookings: dict[int, Booking] = {}
        self._next_id = 1
        self._lock = Lock()

    def _available(
        self, room: Room, arrival: date, departure: date, guests: int
    ) -> bool:
        return (
            arrival < departure
            and 0 < guests <= room.capacity
            and not any(
                booking.room == room
                and not booking.cancelled
                and periods_overlap(
                    arrival, departure, booking.arrival, booking.departure
                )
                for booking in self._bookings.values()
            )
        )

    def find_rooms(self, arrival: date, departure: date, guests: int) -> list[Room]:
        with self._lock:
            return [
                room
                for room in self._rooms.values()
                if self._available(room, arrival, departure, guests)
            ]

    def confirm(
        self, number: str, guest: str, guests: int, arrival: date, departure: date
    ) -> Booking | None:
        """Возвращает подтверждённую бронь или None при отказе."""
        with self._lock:
            room = self._rooms.get(number)
            if not guest.strip() or room is None:
                return None
            if not self._available(room, arrival, departure, guests):
                return None
            booking_id = self._next_id
            booking = Booking(
                booking_id, room, guest.strip(), guests, arrival, departure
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
