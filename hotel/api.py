"""HTTP API бронирования гостиничных номеров."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Self

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from hotel.booking import BookingRefusal, Guest
from hotel.errors import ApiError, register_handlers
from hotel.storage import (
    BookingRecord,
    GuestRecord,
    RoomRecord,
    cancel_booking,
    capacity_fits_bookings,
    find_rooms,
    occupancy_for,
    reserve_room,
)

RecordId = Annotated[int, PathParam(ge=0, le=2147483647)]
type Responses = dict[int | str, dict[str, object]]
NOT_FOUND: Responses = {404: {"model": ApiError, "description": "Запись не найдена"}}
CONFLICT: Responses = {409: {"model": ApiError, "description": "Конфликт данных"}}


class Stay(BaseModel):
    arrival: date
    departure: date
    guests: int = Field(gt=0, le=2147483647)

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        if self.arrival >= self.departure:
            raise ValueError("Дата выезда должна быть позже даты заезда")
        return self


class BookingRequest(Stay):
    room_number: str = Field(min_length=1)
    guest_id: int = Field(gt=0, le=2147483647)

    @field_validator("room_number")
    @classmethod
    def check_number(cls, number: str) -> str:
        if not number.strip() or "\x00" in number:
            raise ValueError("Укажите номер комнаты")
        return number


class BookingCreate(BookingRequest):
    expected_nightly_rate: int | None = Field(default=None, ge=0, le=2147483647)


class RoomUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capacity: int = Field(strict=True, gt=0, le=2147483647)
    nightly_rate: int = Field(strict=True, ge=0, le=2147483647)


class RoomCreate(RoomUpdate):
    number: str = Field(min_length=1, max_length=128)

    @field_validator("number")
    @classmethod
    def validate_number(cls, number: str) -> str:
        number = number.strip()
        if not number or not number.isprintable() or "/" in number or "\\" in number:
            raise ValueError("Укажите номер комнаты без /, \\ и управляющих символов")
        if number in {".", "..", "available", "occupancy"}:
            raise ValueError("Это обозначение номера зарезервировано")
        return number


class RoomView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    number: str
    capacity: int
    nightly_rate: int


class NightLoad(BaseModel):
    night: date
    booked_beds: int
    percent: float


class OccupancyWeek(BaseModel):
    dates: list[date]
    rooms: dict[str, list[date]]
    total_beds: int
    daily: list[NightLoad]


class BookingView(BookingRequest):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nightly_rate: int
    total_price: int
    cancelled: bool


class GuestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str

    @field_validator("name")
    @classmethod
    def check_name(cls, name: str) -> str:
        Guest.validate_name(name)
        if "\x00" in name:
            raise ValueError("Недопустимый символ в имени")
        return name.strip()


class GuestView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class GuestCard(GuestView):
    bookings: list[BookingView]


def get_room(session: Session, number: str, *, lock: bool = False) -> RoomRecord:
    if "\x00" in number:
        raise HTTPException(422, "Недопустимый символ в номере")
    room = session.get(RoomRecord, number, with_for_update=lock)
    if room is None:
        raise HTTPException(404, "Номер не найден")
    return room


def get_guest(session: Session, guest_id: int, *, lock: bool = False) -> GuestRecord:
    guest = session.get(GuestRecord, guest_id, with_for_update=lock)
    if guest is None:
        raise HTTPException(404, "Гость не найден")
    return guest


def create_app(database_url: str | None = None) -> FastAPI:
    engine = create_engine(database_url or os.environ["DATABASE_URL"])
    sessions = sessionmaker(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="Бронирование номеров гостиницы",
        lifespan=lifespan,
        responses={
            422: {"model": ApiError, "description": "Проверьте данные запроса"},
            500: {"model": ApiError, "description": "Внутренняя ошибка"},
            503: {"model": ApiError, "description": "База данных недоступна"},
        },
    )
    register_handlers(app)
    web = Path(__file__).with_name("web")
    app.mount("/static", StaticFiles(directory=web), name="static")

    @app.get("/", include_in_schema=False)
    def home() -> FileResponse:
        return FileResponse(web / "index.html")

    @app.get("/guests", summary="Найти гостей по имени")
    def guests(name: str = "") -> list[GuestView]:
        if "\x00" in name:
            raise HTTPException(422, "Недопустимый символ в имени")
        query = (
            select(GuestRecord)
            .where(GuestRecord.name.icontains(name.strip(), autoescape=True))
            .order_by(GuestRecord.name, GuestRecord.id)
        )
        with sessions() as session:
            return [GuestView.model_validate(g) for g in session.scalars(query)]

    @app.post("/guests", status_code=201, summary="Создать карточку гостя")
    def create_guest(request: GuestRequest) -> GuestView:
        with sessions.begin() as session:
            guest = GuestRecord(name=request.name)
            session.add(guest)
            session.flush()
            return GuestView.model_validate(guest)

    @app.get(
        "/guests/{guest_id}",
        summary="Карточка гостя и его бронирования",
        responses=NOT_FOUND,
    )
    def guest_card(guest_id: RecordId) -> GuestCard:
        with sessions() as session:
            guest = get_guest(session, guest_id)
            query = (
                select(BookingRecord)
                .where(BookingRecord.guest_id == guest_id)
                .order_by(BookingRecord.arrival.desc(), BookingRecord.id.desc())
            )
            return GuestCard(
                id=guest.id,
                name=guest.name,
                bookings=[
                    BookingView.model_validate(b) for b in session.scalars(query)
                ],
            )

    @app.put("/guests/{guest_id}", summary="Изменить имя гостя", responses=NOT_FOUND)
    def update_guest(guest_id: RecordId, request: GuestRequest) -> GuestView:
        with sessions.begin() as session:
            guest = get_guest(session, guest_id, lock=True)
            guest.name = request.name
            return GuestView.model_validate(guest)

    @app.delete(
        "/guests/{guest_id}",
        status_code=204,
        summary="Удалить карточку без бронирований",
        responses=NOT_FOUND | CONFLICT,
    )
    def delete_guest(guest_id: RecordId) -> Response:
        with sessions.begin() as session:
            session.delete(get_guest(session, guest_id, lock=True))
        return Response(status_code=204)

    @app.get("/rooms", summary="Все номера гостиницы")
    def list_rooms() -> list[RoomView]:
        with sessions() as session:
            rooms = session.scalars(select(RoomRecord).order_by(RoomRecord.number))
            return [RoomView.model_validate(room) for room in rooms]

    @app.post("/rooms", status_code=201, summary="Добавить номер", responses=CONFLICT)
    def create_room(request: RoomCreate) -> RoomView:
        with sessions.begin() as session:
            room = RoomRecord(**request.model_dump())
            session.add(room)
            return RoomView.model_validate(room)

    @app.get("/rooms/available", summary="Найти свободные номера")
    def available(stay: Annotated[Stay, Query()]) -> list[RoomView]:
        with sessions() as session:
            rooms = find_rooms(session, stay.arrival, stay.departure, stay.guests)
            return [RoomView.model_validate(room) for room in rooms]

    @app.get(
        "/rooms/occupancy", summary="Занятость номеров и загрузка мест за семь ночей"
    )
    def occupancy(start: date) -> OccupancyWeek:
        """Загрузка за ночь — доля мест, занятых по подтверждённым броням."""
        if start > date.max - timedelta(days=6):
            raise HTTPException(422, "Невозможно показать семь ночей с этой даты")
        dates = [start + timedelta(days=i) for i in range(7)]
        with sessions() as session:
            week = occupancy_for(session, start, dates[-1])
            return OccupancyWeek(
                dates=dates,
                rooms=week.rooms,
                total_beds=week.total_beds,
                daily=[
                    NightLoad(
                        night=day,
                        booked_beds=week.booked_beds[day],
                        percent=week.percent(day),
                    )
                    for day in dates
                ],
            )

    @app.get("/rooms/{number}", summary="Посмотреть номер", responses=NOT_FOUND)
    def room_details(number: str) -> RoomView:
        with sessions() as session:
            return RoomView.model_validate(get_room(session, number))

    @app.put(
        "/rooms/{number}",
        summary="Изменить вместимость и тариф",
        responses=NOT_FOUND | CONFLICT,
    )
    def update_room(number: str, request: RoomUpdate) -> RoomView:
        with sessions.begin() as session:
            room = get_room(session, number, lock=True)
            if request.capacity < room.capacity and not capacity_fits_bookings(
                session, number, request.capacity
            ):
                raise HTTPException(409, "Вместимость меньше числа гостей в брони")
            room.capacity = request.capacity
            room.nightly_rate = request.nightly_rate
            return RoomView.model_validate(room)

    @app.delete(
        "/rooms/{number}",
        status_code=204,
        summary="Удалить номер без бронирований",
        responses=NOT_FOUND | CONFLICT,
    )
    def delete_room(number: str) -> Response:
        with sessions.begin() as session:
            session.delete(get_room(session, number, lock=True))
        return Response(status_code=204)

    @app.post(
        "/bookings",
        status_code=201,
        summary="Подтвердить бронь",
        responses=NOT_FOUND | CONFLICT,
    )
    def book(request: BookingCreate) -> BookingView:
        with sessions.begin() as session:
            booking = reserve_room(
                session,
                request.room_number,
                request.guest_id,
                request.guests,
                request.arrival,
                request.departure,
            )
            if isinstance(booking, BookingRefusal):
                status = {
                    BookingRefusal.ROOM_NOT_FOUND: 404,
                    BookingRefusal.GUEST_NOT_FOUND: 404,
                    BookingRefusal.OCCUPIED: 409,
                }.get(booking, 422)
                raise HTTPException(status, booking.value)
            if (
                request.expected_nightly_rate is not None
                and request.expected_nightly_rate != booking.nightly_rate
            ):
                raise HTTPException(409, "Тариф изменился. Повторите поиск номера.")
            return BookingView.model_validate(booking)

    @app.get("/bookings/{booking_id}", summary="Посмотреть бронь", responses=NOT_FOUND)
    def details(booking_id: RecordId) -> BookingView:
        with sessions() as session:
            booking = session.get(BookingRecord, booking_id)
            if booking is None:
                raise HTTPException(404, "Бронь не найдена")
            return BookingView.model_validate(booking)

    @app.post(
        "/bookings/{booking_id}/cancel", summary="Отменить бронь", responses=NOT_FOUND
    )
    def cancel(booking_id: RecordId) -> BookingView:
        with sessions.begin() as session:
            booking = cancel_booking(session, booking_id)
            if booking is None:
                raise HTTPException(404, "Бронь не найдена")
            return BookingView.model_validate(booking)

    return app
