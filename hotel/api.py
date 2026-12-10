"""HTTP API бронирования гостиничных номеров."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Self

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from hotel.booking import BookingRefusal
from hotel.storage import (
    BookingRecord,
    cancel_booking,
    find_rooms,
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


class BookingView(BookingRequest):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nightly_rate: int
    total_price: int
    cancelled: bool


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

    @app.get("/rooms/available", summary="Найти свободные номера")
    def available(stay: Annotated[Stay, Query()]) -> list[RoomView]:
        with sessions() as session:
            rooms = find_rooms(session, stay.arrival, stay.departure, stay.guests)
            return [RoomView.model_validate(room) for room in rooms]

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
