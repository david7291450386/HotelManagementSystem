"""Хранение номеров, карточек гостей и бронирований в PostgreSQL."""

from datetime import date

from psycopg.errors import ExclusionViolation
from sqlalchemy import CheckConstraint, ForeignKey, Identity, false, select, text
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class RoomRecord(Base):
    __tablename__ = "rooms"
    __table_args__ = (
        CheckConstraint("btrim(number) <> ''", name="room_number_present"),
        CheckConstraint("capacity > 0", name="room_capacity_positive"),
        CheckConstraint("nightly_rate >= 0", name="room_rate_nonnegative"),
    )

    number: Mapped[str] = mapped_column(primary_key=True)
    capacity: Mapped[int]
    nightly_rate: Mapped[int]


class GuestRecord(Base):
    __tablename__ = "guests"
    __table_args__ = (CheckConstraint("btrim(name) <> ''", name="guest_name_present"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    name: Mapped[str]


class BookingRecord(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("arrival < departure", name="booking_valid_dates"),
        CheckConstraint("guests > 0", name="booking_guests_positive"),
        CheckConstraint("nightly_rate >= 0", name="booking_rate_nonnegative"),
        ExcludeConstraint(  # type: ignore[no-untyped-call]
            ("room_number", "="),
            (text("daterange(arrival, departure, '[)')"), "&&"),
            where=text("NOT cancelled"),
            name="booking_room_nights",
        ),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    room_number: Mapped[str] = mapped_column(ForeignKey("rooms.number"))
    guest_id: Mapped[int] = mapped_column(ForeignKey("guests.id"))
    guests: Mapped[int]
    arrival: Mapped[date]
    departure: Mapped[date]
    nightly_rate: Mapped[int]
    cancelled: Mapped[bool] = mapped_column(server_default=false())

    @property
    def total_price(self) -> int:
        return (self.departure - self.arrival).days * self.nightly_rate


def find_rooms(
    session: Session, arrival: date, departure: date, guests: int
) -> list[RoomRecord]:
    if arrival >= departure or guests < 1:
        return []
    occupied = select(BookingRecord.id).where(
        BookingRecord.room_number == RoomRecord.number,
        BookingRecord.cancelled.is_(False),
        BookingRecord.arrival < departure,
        BookingRecord.departure > arrival,
    )
    rooms = select(RoomRecord).where(RoomRecord.capacity >= guests, ~occupied.exists())
    return list(session.scalars(rooms.order_by(RoomRecord.number)))


def confirm_booking(
    session: Session,
    number: str,
    guest_id: int,
    guests: int,
    arrival: date,
    departure: date,
) -> BookingRecord | None:
    """Сохраняет бронь по действующему тарифу в транзакции вызывающего кода."""
    if arrival >= departure or guests < 1:
        return None
    room = session.scalar(
        select(RoomRecord)
        .where(RoomRecord.number == number)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        room is None
        or guests > room.capacity
        or session.get(GuestRecord, guest_id) is None
    ):
        return None
    booking = BookingRecord(
        room_number=number,
        guest_id=guest_id,
        guests=guests,
        arrival=arrival,
        departure=departure,
        nightly_rate=room.nightly_rate,
    )
    try:
        with session.begin_nested():
            session.add(booking)
            session.flush()
    except IntegrityError as error:
        if (
            isinstance(error.orig, ExclusionViolation)
            and error.orig.diag.constraint_name == "booking_room_nights"
        ):
            return None
        raise
    return booking


def cancel_booking(session: Session, booking_id: int) -> BookingRecord | None:
    booking = session.get(BookingRecord, booking_id)
    if booking is not None:
        booking.cancelled = True
        session.flush()
    return booking
