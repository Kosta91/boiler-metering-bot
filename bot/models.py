"""Database schema.

Boilers and houses are separate registries maintained by an administrator. A
house may be linked to the boiler that heats it (one boiler may heat several
houses). Loads are recorded per boiler; premises are kept per house.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Role(str, enum.Enum):
    ADMIN = "admin"
    ACCOUNTANT = "accountant"
    STOKER = "stoker"
    USER = "user"


class Boiler(Base):
    __tablename__ = "boilers"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Short name given by the administrator, in canonical form (see parsing.normalize_code)
    code: Mapped[str] = mapped_column(String(8), unique=True)
    # False = archived: removed by the administrator but kept for past reports
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Another boiler this one is tended together with: one column in the stoking schedule
    tended_with_id: Mapped[int | None] = mapped_column(ForeignKey("boilers.id"))

    houses: Mapped[list[House]] = relationship(
        back_populates="boiler", lazy="selectin", order_by="House.code"
    )


class House(Base):
    __tablename__ = "houses"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(8), unique=True)
    # The boiler heating this house; NULL until the administrator links one
    boiler_id: Mapped[int | None] = mapped_column(ForeignKey("boilers.id"))
    # Optional explicit total area; when NULL the sum of premise areas is used
    total_area: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))

    boiler: Mapped[Boiler | None] = relationship(back_populates="houses", lazy="joined")
    premises: Mapped[list[Premise]] = relationship(back_populates="house")


class Premise(Base):
    """A heated unit of a house: an apartment, a shop, an office, etc."""

    __tablename__ = "premises"
    __table_args__ = (UniqueConstraint("house_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    house_id: Mapped[int] = mapped_column(ForeignKey("houses.id"))
    name: Mapped[str] = mapped_column(String(64))
    area: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    is_residential: Mapped[bool] = mapped_column(Boolean, default=True)

    house: Mapped[House] = relationship(back_populates="premises", lazy="joined")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    # NULL until a user added by phone number opens the bot for the first time
    tg_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    phone: Mapped[str | None] = mapped_column(String(20), unique=True)
    full_name: Mapped[str] = mapped_column(String(128), default="")
    # Public @username from the Telegram profile, without "@"; NULL if not set
    username: Mapped[str | None] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(16), default=Role.USER.value)
    # Fingerprint of the main menu last sent to this person (see MenuRefreshMiddleware)
    menu_hash: Mapped[str | None] = mapped_column(String(16))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Load(Base):
    """A single fuel load put into a boiler."""

    __tablename__ = "loads"

    id: Mapped[int] = mapped_column(primary_key=True)
    boiler_id: Mapped[int] = mapped_column(ForeignKey("boilers.id"), index=True)
    kg: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    loaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    # Outdoor temperature at the moment of loading; NULL if the lookup failed
    temp_c: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)

    boiler: Mapped[Boiler] = relationship(lazy="joined")
    user: Mapped[User] = relationship(lazy="joined")


class LoadEdit(Base):
    """Audit journal of corrections made to loads."""

    __tablename__ = "load_edits"

    ACTION_EDIT = "edit"
    ACTION_DELETE = "delete"

    id: Mapped[int] = mapped_column(primary_key=True)
    load_id: Mapped[int] = mapped_column(ForeignKey("loads.id"), index=True)
    editor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(8))
    old_kg: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    new_kg: Mapped[Decimal | None] = mapped_column(Numeric(8, 1))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    load: Mapped[Load] = relationship(lazy="joined")
    editor: Mapped[User] = relationship(lazy="joined")


class LoadNorm(Base):
    """Recommended load for a boiler within an outdoor temperature range.

    The range is half-open: temp_from <= t < temp_to; a NULL bound is open.
    A load outside [kg_min, kg_max] must be confirmed by the stoker.
    """

    __tablename__ = "load_norms"

    id: Mapped[int] = mapped_column(primary_key=True)
    boiler_id: Mapped[int] = mapped_column(ForeignKey("boilers.id"), index=True)
    temp_from: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    temp_to: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    kg_min: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    kg_max: Mapped[Decimal] = mapped_column(Numeric(8, 1))


class ShiftBooking(Base):
    """Who tends the boilers at one particular time (see services/schedule.py).

    A row without a user frees the slot on that day despite a daily booking.
    """

    __tablename__ = "shift_bookings"
    __table_args__ = (UniqueConstraint("boiler_id", "slot_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    boiler_id: Mapped[int] = mapped_column(ForeignKey("boilers.id"))
    slot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    user: Mapped[User | None] = relationship(lazy="joined")


class ShiftDaily(Base):
    """Who tends the boilers at this hour (local time) every day."""

    __tablename__ = "shift_daily"
    __table_args__ = (UniqueConstraint("boiler_id", "hour"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    boiler_id: Mapped[int] = mapped_column(ForeignKey("boilers.id"))
    hour: Mapped[int]
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

    user: Mapped[User] = relationship(lazy="joined")


class StockDelivery(Base):
    """A batch of briquettes put on stock: tonnes at a price per tonne.

    The table doubles as the journal of deliveries: a cancelled entry stays,
    marked as deleted, and no longer counts towards the stock.
    """

    __tablename__ = "stock_deliveries"

    id: Mapped[int] = mapped_column(primary_key=True)
    tonnes: Mapped[Decimal] = mapped_column(Numeric(10, 3))
    price_per_ton: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(lazy="joined", foreign_keys=[user_id])
    remover: Mapped[User | None] = relationship(lazy="joined", foreign_keys=[deleted_by])


class AppSetting(Base):
    """Switches the administrator changes in the bot (key -> value)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[str] = mapped_column(String(64))
