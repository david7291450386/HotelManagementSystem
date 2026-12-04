# Информационная система «Гостиница»

**Автор:** Хачатрян Давид Арамович

**Группа:** ИПС411-2

**Семестр:** 5

**Год:** 2026

**Тема курсовой работы:** Информационная система «Гостиница»

## Описание проекта

Информационная система «Гостиница» — курсовой проект,
предназначенный для автоматизации работы гостиницы.

## Возможности первой версии

Модуль `hotel.storage` хранит номера, гостей и брони в PostgreSQL.
Модель `BookingDesk` также доступна для работы в памяти.

- Подбирает свободный номер на весь период с учётом числа гостей.
- Подтверждает бронь с расчётом стоимости по числу ночей. День выезда свободен для нового заезда.
- Отменяет бронь по её номеру. Запись об отмене сохраняется, а даты освобождаются.

При ошибке в датах поиск возвращает пустой список, а подтверждение отклоняет заявку.

## Запуск с PostgreSQL

Понадобятся Python 3.12 и пустая база PostgreSQL (проверено на версии 17).
Роль для миграции должна иметь право создавать таблицы и расширение `btree_gist`.
В PowerShell из корня проекта укажите адрес своей базы и примените первую миграцию:

```powershell
python -m pip install -r requirements.txt
$env:DATABASE_URL = "postgresql+psycopg://USER:PASSWORD@localhost:5432/hotel"
python -m alembic upgrade head
```

Для первого бронирования выполните пример в Python на пустой базе:

```python
import os
from datetime import date
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from hotel.storage import GuestRecord, RoomRecord, confirm_booking

engine = create_engine(os.environ["DATABASE_URL"])
with Session(engine) as session, session.begin():
    guest = GuestRecord(name="Анна")
    session.add_all([guest, RoomRecord(number="204", capacity=2, nightly_rate=3000)])
    session.flush()
    booking = confirm_booking(session, "204", guest.id, 2, date(2026, 12, 10), date(2026, 12, 12))
    assert booking is not None
    print("Бронь:", booking.id, "Сумма:", booking.total_price, "Гость:", guest.id)
```

После выхода из Python запустите его снова в том же окружении и укажите полученный номер брони:

```python
import os
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from hotel.storage import BookingRecord

with Session(create_engine(os.environ["DATABASE_URL"])) as session:
    booking = session.get(BookingRecord, int(input("Номер брони: ")))
    if booking is not None:
        print(booking.room_number, booking.nightly_rate, booking.total_price)
```

Сумма за две ночи в примере — 6000 рублей. Тариф хранится в самой брони и сохраняется при изменении цены номера.

## Веб-интерфейс и Swagger UI

После миграции запустите сервер из корня проекта в окружении с `DATABASE_URL`:

```powershell
python -m uvicorn hotel.api:create_app --factory
```

Откройте [рабочее место администратора](http://127.0.0.1:8000/).
Введите даты и число гостей, найдите номер и проверьте стоимость проживания.
Выберите номер, укажите ID существующего гостя и подтвердите бронь.
Запишите номер брони: по нему можно открыть карточку во вкладке «Бронь по номеру»
и при необходимости отменить бронь. Интерфейс запускается вместе с API.

Запросы также доступны в [Swagger UI](http://127.0.0.1:8000/docs). Для демонстрации подойдут
комната 204 и ID гостя из примера выше. Выберите заезд 12 декабря 2026 года
и выезд 14 декабря: эти ночи свободны после первой брони.

| Запрос | Результат |
|---|---|
| `GET /rooms/available` | Список номеров по датам и числу гостей |
| `POST /bookings` | Созданная бронь с номером, тарифом и полной стоимостью |
| `GET /bookings/{booking_id}` | Сведения о брони и статус отмены |
| `POST /bookings/{booking_id}/cancel` | Отмена брони и освобождение дат |

В Swagger UI нажмите **Try it out**, введите параметры и нажмите **Execute**.
Для подтверждения укажите `room_number`, `guest_id`, `guests`, `arrival`
и `departure`. Скопируйте `id` из ответа для просмотра и отмены.
Подтверждение возвращает 201, конфликт дат с другой бронью — 409,
неверные даты или число гостей — 422, неизвестная комната, гость или бронь — 404.

## Запланированные функции

- Ведение карточек гостей, номерного фонда и категорий номеров.
- Регистрация фактических заездов и выездов.
- Скидки и отчёты о загрузке гостиницы и выручке.

## Технологический стек

- Python — основной язык программирования.
- FastAPI — разработка REST API.
- PostgreSQL — система управления базами данных.
- SQLAlchemy — взаимодействие с базой данных.
- Alembic — управление миграциями базы данных.
- Pydantic — валидация данных.
- unittest — модульные тесты.
- Ruff — проверка и форматирование кода.
- DBeaver — работа с базой данных.
- Git и GitHub — контроль версий и совместная работа.
- GitHub Actions — автоматизация проверок проекта.

## Материалы курсовой

[Анализ предметной области](docs/word/domain-analysis.docx)

## Проверки

Команды для запуска из корня проекта (Python 3.12 и Node.js 22):

```text
python -m pip install -r requirements-dev.txt
npm install
python -m ruff check .
python -m ruff format --check .
python -m mypy hotel
python -m unittest discover -s tests
npm run spell
```

Интеграционные тесты включаются при заданной `TEST_DATABASE_URL`. Для локального запуска
укажите в `DATABASE_URL` адрес отдельной тестовой базы, примените миграции и задайте
`$env:TEST_DATABASE_URL = $env:DATABASE_URL` перед запуском тестов.
GitHub Actions автоматически поднимает тестовую PostgreSQL и применяет миграции.
