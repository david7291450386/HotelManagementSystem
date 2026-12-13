"""Хранение номеров, карточек гостей и бронирований в PostgreSQL."""

from datetime import date, timedelta

from psycopg.errors import ExclusionViolation
from sqlalchemy import CheckConstraint, ForeignKey, Identity, and_, false, select, text
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from hotel.booking import BookingRefusal, Guest, Room, prepare_booking, stay_price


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
        return stay_price(self.arrival, self.departure, self.nightly_rate)


def occupied_nights(session: Session, first: date, last: date) -> dict[str, list[date]]:
    """Возвращает каждый номер и занятые ночи в окне от first до last включительно."""
    stays = (
        select(RoomRecord.number, BookingRecord.arrival, BookingRecord.departure)
        .outerjoin(
            BookingRecord,
            and_(
                BookingRecord.room_number == RoomRecord.number,
                BookingRecord.cancelled.is_(False),
                BookingRecord.arrival <= last,
                BookingRecord.departure > first,
            ),
        )
        .order_by(RoomRecord.number, BookingRecord.arrival)
    )
    rooms: dict[str, list[date]] = {}
    for number, arrival, departure in session.execute(stays):
        nights = rooms.setdefault(number, [])
        if arrival is not None:
            start = max(first, arrival)
            count = min((departure - start).days, (last - start).days + 1)
            nights.extend(start + timedelta(days=offset) for offset in range(count))
    return rooms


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


def reserve_room(
    session: Session,
    number: str,
    guest_id: int,
    guests: int,
    arrival: date,
    departure: date,
) -> BookingRecord | BookingRefusal:
    """Сохраняет бронь по действующему тарифу в транзакции вызывающего кода."""
    room = session.scalar(
        select(RoomRecord)
        .where(RoomRecord.number == number)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if room is None:
        return BookingRefusal.ROOM_NOT_FOUND
    guest = session.get(GuestRecord, guest_id)
    if guest is None:
        return BookingRefusal.GUEST_NOT_FOUND
    try:
        booking_guest = Guest(guest.id, guest.name)
    except ValueError:
        # В старой карточке могло сохраниться имя из одних табуляций.
        return BookingRefusal.GUEST_NOT_FOUND
    # Если самая ранняя из этих броней начинается в день выезда или позже,
    # ни одна из следующих броней тоже не пересечётся с запрошенными ночами.
    occupied = (
        select(BookingRecord.arrival, BookingRecord.departure)
        .where(
            BookingRecord.room_number == number,
            BookingRecord.cancelled.is_(False),
            BookingRecord.departure > arrival,
        )
        .order_by(BookingRecord.arrival)
        .limit(1)
    )
    terms = prepare_booking(
        Room(room.number, room.capacity, room.nightly_rate),
        booking_guest,
        guests,
        arrival,
        departure,
        session.execute(occupied).tuples(),
    )
    if isinstance(terms, BookingRefusal):
        return terms
    booking = BookingRecord(
        room_number=terms.room.number,
        guest_id=terms.guest.id,
        guests=terms.guests,
        arrival=terms.arrival,
        departure=terms.departure,
        nightly_rate=terms.room.nightly_rate,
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
            return BookingRefusal.OCCUPIED
        raise
    return booking


def confirm_booking(
    session: Session,
    number: str,
    guest_id: int,
    guests: int,
    arrival: date,
    departure: date,
) -> BookingRecord | None:
    """Возвращает запись брони или None при отказе."""
    result = reserve_room(session, number, guest_id, guests, arrival, departure)
    return result if isinstance(result, BookingRecord) else None


def cancel_booking(session: Session, booking_id: int) -> BookingRecord | None:
    booking = session.get(BookingRecord, booking_id)
    if booking is not None:
        booking.cancelled = True
        session.flush()
    return booking
