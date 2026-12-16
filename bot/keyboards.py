"""Reply and inline keyboards."""

from __future__ import annotations

import hashlib
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from . import texts
from .models import Boiler, House, Load, LoadNorm, Premise, Role, StockDelivery, User
from .services.schedule import SLOT_HOURS, Group, Holding, slot_key

ASSIGNABLE_ROLES = (Role.STOKER, Role.ACCOUNTANT, Role.USER, Role.ADMIN)


def _inline(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
            for row in rows
        ]
    )


def main_menu(role: str) -> ReplyKeyboardMarkup:
    staff = role == Role.ADMIN.value
    buttons: list[str] = []
    if staff or role == Role.STOKER.value:
        buttons.append(texts.BTN_LOAD)
    buttons.append(texts.BTN_NORMS)
    if staff or role == Role.STOKER.value:
        buttons.append(texts.BTN_FIX)
    buttons.append(texts.BTN_JOURNAL)
    if staff or role == Role.STOKER.value:
        buttons.append(texts.BTN_SCHEDULE)
    buttons.append(texts.BTN_ACCOUNT)
    if staff or role == Role.ACCOUNTANT.value:
        buttons.append(texts.BTN_MANAGE)
    buttons.append(texts.BTN_HELP)
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=t) for t in row] for row in rows],
        resize_keyboard=True,
    )


def menu_hash(role: str) -> str:
    """Fingerprint of the main menu of a role: changes whenever its buttons do."""
    layout = "\n".join("|".join(button.text for button in row) for row in main_menu(role).keyboard)
    return hashlib.sha1(layout.encode()).hexdigest()[:12]


def share_phone() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=texts.BTN_SHARE_PHONE, request_contact=True)]],
        resize_keyboard=True,
    )


# --- loads -------------------------------------------------------------------
def boilers_for_load(boilers: list[Boiler]) -> InlineKeyboardMarkup:
    return _inline([[(texts.boiler_label(b), f"ld:b:{b.id}")] for b in boilers])


def load_actions(load_id: int) -> InlineKeyboardMarkup:
    return _inline([[(texts.IB_EDIT, f"ld:e:{load_id}"), (texts.IB_DELETE, f"ld:d:{load_id}")]])


def confirm_load(boiler_id: int, kg: Decimal) -> InlineKeyboardMarkup:
    """Confirmation of a load that is outside the recommended range."""
    return _inline(
        [[(texts.IB_LOAD_CONFIRM, f"ld:ok:{boiler_id}:{kg}"), (texts.IB_LOAD_REJECT, "ld:no")]]
    )


def confirm_delete(load_id: int) -> InlineKeyboardMarkup:
    return _inline(
        [[(texts.IB_CONFIRM_DELETE, f"ld:dd:{load_id}"), (texts.IB_CANCEL, f"ld:c:{load_id}")]]
    )


def loads_list(loads: list[Load], tz: ZoneInfo) -> InlineKeyboardMarkup:
    return _inline([[(texts.load_button(load, tz), f"ld:c:{load.id}")] for load in loads])


# --- accounting menu ---------------------------------------------------------
def account_menu(role: str) -> InlineKeyboardMarkup:
    """Statistics and stock for everybody, reports for accountants and admins."""
    rows = [[(texts.IB_ACC_STATS, "acc:stats")], [(texts.IB_ACC_STOCK, "acc:stock")]]
    if role in (Role.ADMIN.value, Role.ACCOUNTANT.value):
        rows.append([(texts.IB_ACC_REPORTS, "acc:reports")])
    return _inline(rows)


# --- statistics --------------------------------------------------------------
def stats_periods() -> InlineKeyboardMarkup:
    return _inline(
        [
            [(texts.IB_TODAY, "st:p:today"), (texts.IB_MONTH, "st:p:month")],
            [(texts.IB_PREV_MONTH, "st:p:prev"), (texts.IB_CUSTOM, "st:p:custom")],
        ]
    )


def stats_scopes(period_key: str, boilers: list[Boiler]) -> InlineKeyboardMarkup:
    rows = [[(texts.IB_ALL_BOILERS, f"st:s:{period_key}:all")]]
    rows += [[(texts.boiler_label(b), f"st:s:{period_key}:{b.id}")] for b in boilers]
    return _inline(rows)


# --- accounting --------------------------------------------------------------
def reports_menu() -> InlineKeyboardMarkup:
    return _inline(
        [
            [(texts.IB_REPORT_MONTH, "ac:month:0")],
            [(texts.IB_REPORT_PREV_MONTH, "ac:month:-1")],
            [(texts.IB_JOURNAL, "ac:journal")],
        ]
    )


# --- administration ----------------------------------------------------------
USERS_PAGE_SIZE = 20


def users_groups(counts: dict[str, int]) -> InlineKeyboardMarkup:
    """First level of the user list: one button per role (and the disabled ones)."""
    rows = [
        [(texts.users_group_button(group, counts[group]), f"us:g:{group}:0")]
        for group in texts.USER_GROUPS
        if counts[group] or group != "off"
    ]
    rows.append([(texts.IB_ADD_BY_ID, "us:addid")])
    rows.append([(texts.IB_ADD_USER, "us:add")])
    rows.append([(texts.IB_MANAGE, "mg:menu")])
    return _inline(rows)


def users_group(users: list[User], group: str, page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [[(texts.user_line(u), f"us:card:{u.id}")] for u in users]
    if pages > 1:
        nav = []
        if page > 0:
            nav.append((texts.IB_PREV, f"us:g:{group}:{page - 1}"))
        if page < pages - 1:
            nav.append((texts.IB_NEXT, f"us:g:{group}:{page + 1}"))
        rows.append(nav)
    rows.append([(texts.IB_BACK, "us:list")])
    return _inline(rows)


def roles_for_contact() -> InlineKeyboardMarkup:
    rows = [[(texts.ROLE_LABELS[r.value].capitalize(), f"us:new:{r.value}")] for r in ASSIGNABLE_ROLES]
    rows.append([(texts.IB_CANCEL, "us:new:cancel")])
    return _inline(rows)


def user_card(user: User, locked: bool) -> InlineKeyboardMarkup:
    rows: list[list[tuple[str, str]]] = []
    if not locked:
        rows += [
            [(texts.ROLE_LABELS[r.value].capitalize(), f"us:role:{user.id}:{r.value}")]
            for r in ASSIGNABLE_ROLES
            if r.value != user.role or not user.is_active
        ]
        if user.is_active:
            rows.append([(texts.IB_DEACTIVATE, f"us:off:{user.id}")])
    group = user.role if user.is_active else "off"
    # Plain users have no list of their own: go back to the groups
    back = f"us:g:{group}:0" if group in texts.USER_GROUPS else "us:list"
    rows.append([(texts.IB_BACK, back)])
    return _inline(rows)


# --- premises ----------------------------------------------------------------
PREMISES_PAGE_SIZE = 20


def premises_houses(houses: list[House]) -> InlineKeyboardMarkup:
    return _inline(
        [
            [(texts.house_label(h.code), f"pr:h:{h.id}:0") for h in houses],
            [(texts.IB_EXPORT, "pr:export")],
            [(texts.IB_MANAGE, "mg:menu")],
        ]
    )


def premises_list(house: House, units: list[Premise], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [[(texts.premise_button(p), f"pr:c:{p.id}")] for p in units]
    if pages > 1:
        nav = []
        if page > 0:
            nav.append((texts.IB_PREV, f"pr:h:{house.id}:{page - 1}"))
        if page < pages - 1:
            nav.append((texts.IB_NEXT, f"pr:h:{house.id}:{page + 1}"))
        rows.append(nav)
    rows.append([(texts.IB_ADD_PREMISE, f"pr:add:{house.id}")])
    rows.append([(texts.IB_HOUSE_TOTAL, f"pr:ht:{house.id}"), (texts.IB_HOUSES, "pr:houses")])
    return _inline(rows)


def premise_kind() -> InlineKeyboardMarkup:
    return _inline(
        [[(texts.IB_RESIDENTIAL, "pr:new:1"), (texts.IB_NON_RESIDENTIAL, "pr:new:0")]]
    )


def premise_card(premise: Premise) -> InlineKeyboardMarkup:
    toggle = texts.IB_MAKE_NON_RESIDENTIAL if premise.is_residential else texts.IB_MAKE_RESIDENTIAL
    return _inline(
        [
            [(texts.IB_RENAME, f"pr:n:{premise.id}"), (texts.IB_AREA, f"pr:a:{premise.id}")],
            [(toggle, f"pr:t:{premise.id}")],
            [(texts.IB_DELETE, f"pr:d:{premise.id}")],
            [(texts.IB_BACK, f"pr:h:{premise.house_id}:0")],
        ]
    )


def premise_confirm_delete(premise: Premise) -> InlineKeyboardMarkup:
    return _inline(
        [[(texts.IB_CONFIRM_DELETE, f"pr:dd:{premise.id}"), (texts.IB_CANCEL, f"pr:c:{premise.id}")]]
    )


# --- load norms --------------------------------------------------------------
def norms_boilers(boilers: list[Boiler]) -> InlineKeyboardMarkup:
    rows = [[(texts.boiler_label(b), f"nm:b:{b.id}")] for b in boilers]
    rows.append([(texts.IB_MANAGE, "mg:menu")])
    return _inline(rows)


def norms_table(boiler: Boiler, norms: list[LoadNorm]) -> InlineKeyboardMarkup:
    rows = [[(texts.norm_button(n), f"nm:del:{n.id}")] for n in norms]
    rows.append([(texts.IB_ADD_NORM, f"nm:add:{boiler.id}")])
    rows.append([(texts.IB_BOILERS, "nm:list")])
    return _inline(rows)


def norm_confirm_delete(norm: LoadNorm) -> InlineKeyboardMarkup:
    return _inline(
        [[(texts.IB_CONFIRM_DELETE, f"nm:dd:{norm.id}"), (texts.IB_CANCEL, f"nm:b:{norm.boiler_id}")]]
    )


# --- management --------------------------------------------------------------
def manage_menu(open_access: bool, role: str = Role.ADMIN.value) -> InlineKeyboardMarkup:
    """Everything for an admin; an accountant manages premises only."""
    premises = [(texts.IB_M_PREMISES, "pr:houses")]
    if role != Role.ADMIN.value:
        return _inline([premises])
    return _inline(
        [
            [(texts.IB_M_BOILERS, "mg:boilers"), (texts.IB_M_HOUSES, "mg:houses")],
            premises,
            [(texts.IB_M_NORMS, "nm:list")],
            [(texts.IB_M_USERS, "us:list")],
            [(texts.IB_M_ALERTS, "mg:alerts")],
            [(texts.IB_OPEN_ON if open_access else texts.IB_OPEN_OFF, "mg:open")],
        ]
    )


def alerts_menu(
    groups: list[Group], switches: dict[tuple[int, int], bool]
) -> InlineKeyboardMarkup:
    """Free slot warnings: a column per group of boilers, a switch per hour."""
    rows = []
    if groups:
        rows.append([(texts.group_label(g), "gr:title") for g in groups])
        rows += [
            [(texts.alert_button(hour, switches[(g.id, hour)]), f"mg:al:{g.id}:{hour}") for g in groups]
            for hour in SLOT_HOURS
        ]
    rows.append([(texts.IB_MANAGE, "mg:menu")])
    return _inline(rows)


def boilers_registry(boilers: list[Boiler]) -> InlineKeyboardMarkup:
    rows = [[(texts.boiler_label(b), f"bl:c:{b.id}")] for b in boilers]
    rows.append([(texts.IB_ADD_BOILER, "bl:add")])
    rows.append([(texts.IB_MANAGE, "mg:menu")])
    return _inline(rows)


def boiler_card(boiler: Boiler) -> InlineKeyboardMarkup:
    return _inline(
        [
            [(texts.IB_RENAME, f"bl:n:{boiler.id}"), (texts.IB_BOILER_HOUSES, f"bl:h:{boiler.id}")],
            [(texts.IB_BOILER_NORMS, f"nm:b:{boiler.id}"), (texts.IB_TENDED_WITH, f"bl:w:{boiler.id}")],
            [(texts.IB_DELETE, f"bl:d:{boiler.id}")],
            [(texts.IB_BACK, "mg:boilers")],
        ]
    )


def boiler_houses(boiler: Boiler, houses: list[House]) -> InlineKeyboardMarkup:
    rows = [[(texts.boiler_house_button(h, boiler), f"bl:t:{boiler.id}:{h.id}")] for h in houses]
    rows.append([(texts.IB_BACK, f"bl:c:{boiler.id}")])
    return _inline(rows)


def boiler_tended_with(boiler: Boiler, leads: list[Boiler]) -> InlineKeyboardMarkup:
    options = [(texts.IB_TENDED_ALONE, None), *((texts.boiler_label(b), b.id) for b in leads)]
    rows = [
        [(("✅ " if boiler.tended_with_id == lead else "") + label, f"bl:sw:{boiler.id}:{lead or 0}")]
        for label, lead in options
    ]
    rows.append([(texts.IB_BACK, f"bl:c:{boiler.id}")])
    return _inline(rows)


def boiler_confirm_delete(boiler: Boiler) -> InlineKeyboardMarkup:
    return _inline(
        [[(texts.IB_CONFIRM_DELETE, f"bl:dd:{boiler.id}"), (texts.IB_CANCEL, f"bl:c:{boiler.id}")]]
    )


def houses_registry(houses: list[House]) -> InlineKeyboardMarkup:
    rows = [[(texts.house_title(h), f"hs:c:{h.id}")] for h in houses]
    rows.append([(texts.IB_ADD_HOUSE, "hs:add")])
    rows.append([(texts.IB_MANAGE, "mg:menu")])
    return _inline(rows)


def house_card(house: House) -> InlineKeyboardMarkup:
    return _inline(
        [
            [(texts.IB_RENAME, f"hs:n:{house.id}"), (texts.IB_HOUSE_BOILER, f"hs:b:{house.id}")],
            [(texts.IB_HOUSE_PREMISES, f"pr:h:{house.id}:0")],
            [(texts.IB_DELETE, f"hs:d:{house.id}")],
            [(texts.IB_BACK, "mg:houses")],
        ]
    )


def house_boiler_choice(house: House, boilers: list[Boiler]) -> InlineKeyboardMarkup:
    rows = [
        [(("✅ " if house.boiler_id == b.id else "") + texts.boiler_label(b), f"hs:sb:{house.id}:{b.id}")]
        for b in boilers
    ]
    rows.append([(("✅ " if house.boiler_id is None else "") + texts.IB_NO_BOILER, f"hs:sb:{house.id}:0")])
    rows.append([(texts.IB_BACK, f"hs:c:{house.id}")])
    return _inline(rows)


def house_confirm_delete(house: House) -> InlineKeyboardMarkup:
    return _inline(
        [[(texts.IB_CONFIRM_DELETE, f"hs:dd:{house.id}"), (texts.IB_CANCEL, f"hs:c:{house.id}")]]
    )


# --- stoking schedule --------------------------------------------------------
def schedule_grid(groups: list[Group], slots: list[datetime], found: dict) -> InlineKeyboardMarkup:
    """One column per group of boilers, one row per slot; taken slots carry the name."""
    names = texts.short_names([h.user for h in found.values() if h.user is not None])
    rows = [[(texts.group_label(g), "gr:title") for g in groups]]
    for slot in slots:
        rows.append(
            [
                (
                    texts.slot_button(slot, names.get(getattr(found[(g.id, slot)].user, "id", None))),
                    f"gr:s:{g.id}:{slot_key(slot)}",
                )
                for g in groups
            ]
        )
    return _inline(rows)


def schedule_own(
    group: Group, slot: datetime, current: Holding, others: list[Group]
) -> InlineKeyboardMarkup:
    """Actions with the person's own slot."""
    at = f"{group.id}:{slot_key(slot)}"
    rows = [[(texts.IB_SLOT_FREE, f"gr:free:{at}")]]
    rows += [[(texts.slot_also(g), f"gr:s:{g.id}:{slot_key(slot)}")] for g in others]
    if current.is_daily:
        rows.append([(texts.IB_DAILY_DROP, f"gr:nod:{at}:{current.user.id}")])
    else:
        rows.append([(texts.IB_DAILY, f"gr:day:{at}:0")])
    rows.append([(texts.IB_BACK, "gr:grid")])
    return _inline(rows)


def schedule_foreign(
    group: Group, slot: datetime, current: Holding, is_admin: bool
) -> InlineKeyboardMarkup:
    """Somebody else's slot: take it over; an admin may also cancel a daily booking."""
    at = f"{group.id}:{slot_key(slot)}:{current.user.id}"
    rows = [[(texts.IB_SLOT_TAKE, f"gr:take:{at}"), (texts.IB_CANCEL, "gr:grid")]]
    if is_admin and current.is_daily:
        rows.append([(texts.IB_DAILY_DROP, f"gr:nod:{at}")])
    return _inline(rows)


def schedule_confirm_daily(group: Group, slot: datetime, holder: User) -> InlineKeyboardMarkup:
    at = f"{group.id}:{slot_key(slot)}"
    return _inline(
        [[(texts.IB_SLOT_TAKE, f"gr:day:{at}:{holder.id}"), (texts.IB_CANCEL, f"gr:s:{at}")]]
    )


def schedule_free(groups: list[Group], slot: datetime) -> InlineKeyboardMarkup:
    """Under the "nobody has taken it" warning."""
    return _inline([[(texts.slot_claim(g), f"gr:s:{g.id}:{slot_key(slot)}")] for g in groups])


# --- stock -------------------------------------------------------------------
def stock_actions() -> InlineKeyboardMarkup:
    return _inline([[(texts.IB_STOCK_ADD, "sk:add"), (texts.IB_STOCK_LOG, "sk:log")]])


def stock_journal(entries: list[StockDelivery], tz: ZoneInfo) -> InlineKeyboardMarkup | None:
    """One "cancel" button per entry that still counts towards the stock."""
    rows = [
        [(texts.stock_journal_button(e, tz), f"sk:d:{e.id}")] for e in entries if not e.is_deleted
    ]
    return _inline(rows) if rows else None


def stock_confirm_cancel(entry: StockDelivery) -> InlineKeyboardMarkup:
    return _inline([[(texts.IB_STOCK_CANCEL, f"sk:dd:{entry.id}"), (texts.IB_CANCEL, "sk:back")]])
