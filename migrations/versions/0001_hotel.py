"""Создать таблицы номеров, гостей и бронирований."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ExcludeConstraint

revision = "0001_hotel"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.create_table(
        "rooms",
        sa.Column("number", sa.String(), primary_key=True),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("nightly_rate", sa.Integer(), nullable=False),
        sa.CheckConstraint("btrim(number) <> ''", name="room_number_present"),
        sa.CheckConstraint("capacity > 0", name="room_capacity_positive"),
        sa.CheckConstraint("nightly_rate >= 0", name="room_rate_nonnegative"),
    )
    op.create_table(
        "guests",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.CheckConstraint("btrim(name) <> ''", name="guest_name_present"),
    )
    op.create_table(
        "bookings",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column(
            "room_number", sa.String(), sa.ForeignKey("rooms.number"), nullable=False
        ),
        sa.Column("guest_id", sa.Integer(), sa.ForeignKey("guests.id"), nullable=False),
        sa.Column("guests", sa.Integer(), nullable=False),
        sa.Column("arrival", sa.Date(), nullable=False),
        sa.Column("departure", sa.Date(), nullable=False),
        sa.Column("nightly_rate", sa.Integer(), nullable=False),
        sa.Column("cancelled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.CheckConstraint("arrival < departure", name="booking_valid_dates"),
        sa.CheckConstraint("guests > 0", name="booking_guests_positive"),
        sa.CheckConstraint("nightly_rate >= 0", name="booking_rate_nonnegative"),
        ExcludeConstraint(
            ("room_number", "="),
            (sa.text("daterange(arrival, departure, '[)')"), "&&"),
            where=sa.text("NOT cancelled"),
            name="booking_room_nights",
        ),
    )


def downgrade() -> None:
    op.drop_table("bookings")
    op.drop_table("guests")
    op.drop_table("rooms")
