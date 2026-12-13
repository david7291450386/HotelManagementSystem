"""HTTP API бронирования гостиничных номеров."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Self

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from hotel.booking import BookingRefusal, Guest
from hotel.storage import (
    BookingRecord,
    GuestRecord,
    cancel_booking,
    find_rooms,
    occupied_nights,
    reserve_room,
)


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


class RoomView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    number: str
    capacity: int
    nightly_rate: int


class OccupancyWeek(BaseModel):
    dates: list[date]
    rooms: dict[str, list[date]]


class BookingView(BookingRequest):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nightly_rate: int
    total_price: int
    cancelled: bool


class GuestRequest(BaseModel):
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


def create_app(database_url: str | None = None) -> FastAPI:
    engine = create_engine(database_url or os.environ["DATABASE_URL"])
    sessions = sessionmaker(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="Бронирование номеров гостиницы", lifespan=lifespan)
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

    @app.get("/guests/{guest_id}", summary="Карточка гостя и его бронирования")
    def guest_card(guest_id: int) -> GuestCard:
        with sessions() as session:
            guest = session.get(GuestRecord, guest_id)
            if guest is None:
                raise HTTPException(404, "Гость не найден")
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

    @app.get("/rooms/available", summary="Найти свободные номера")
    def available(stay: Annotated[Stay, Query()]) -> list[RoomView]:
        with sessions() as session:
            rooms = find_rooms(session, stay.arrival, stay.departure, stay.guests)
            return [RoomView.model_validate(room) for room in rooms]

    @app.get("/rooms/occupancy", summary="Календарь занятости на семь ночей")
    def occupancy(start: date) -> OccupancyWeek:
        if start > date.max - timedelta(days=6):
            raise HTTPException(422, "Невозможно показать семь ночей с этой даты")
        dates = [start + timedelta(days=i) for i in range(7)]
        with sessions() as session:
            rooms = occupied_nights(session, start, dates[-1])
            return OccupancyWeek(dates=dates, rooms=rooms)

    @app.post(
        "/bookings",
        status_code=201,
        summary="Подтвердить бронь",
        responses={
            404: {"description": "Комната или гость не найдены"},
            409: {"description": "Номер занят на выбранные даты"},
        },
    )
    def book(request: BookingRequest) -> BookingView:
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
            return BookingView.model_validate(booking)

    @app.get("/bookings/{booking_id}", summary="Посмотреть бронь")
    def details(booking_id: int) -> BookingView:
        with sessions() as session:
            booking = session.get(BookingRecord, booking_id)
            if booking is None:
                raise HTTPException(404, "Бронь не найдена")
            return BookingView.model_validate(booking)

    @app.post("/bookings/{booking_id}/cancel", summary="Отменить бронь")
    def cancel(booking_id: int) -> BookingView:
        with sessions.begin() as session:
            booking = cancel_booking(session, booking_id)
            if booking is None:
                raise HTTPException(404, "Бронь не найдена")
            return BookingView.model_validate(booking)

    return app
