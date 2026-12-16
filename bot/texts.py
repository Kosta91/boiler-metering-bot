"""All user-facing strings of the bot.

This is the only module that contains localized (Russian) text: the bot is
used by Russian-speaking staff. Everything else in the code base is English.
To translate the bot, edit this file only.
"""

from __future__ import annotations

import math
import unicodedata
from datetime import date, datetime
from decimal import Decimal
from html import escape
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from .models import Boiler, House, Load, LoadEdit, LoadNorm, Premise, Role, StockDelivery, User
from .parsing import ParseError
from .periods import Period

if TYPE_CHECKING:  # services import this module
    from .services.schedule import Group, Holding

# --- main menu buttons -------------------------------------------------------
BTN_LOAD = "🔥 Внести загрузку"
BTN_FIX = "✏️ Исправить записи"
BTN_JOURNAL = "📋 Журнал за сегодня"
BTN_SCHEDULE = "📅 График"
BTN_ACCOUNT = "📊 Учёт"
BTN_MANAGE = "⚙️ Управление"
BTN_NORMS = "📏 Нормы"
BTN_HELP = "ℹ️ Помощь"
BTN_SHARE_PHONE = "📱 Отправить мой номер"

# Sections of the "accounting" menu (inline)
IB_ACC_STATS = "📈 Статистика"
IB_ACC_STOCK = "📦 Запасы"
IB_ACC_REPORTS = "📑 Отчёты"
ACCOUNT_MENU = "Учёт:"

# Labels of main-menu buttons that no longer exist. A person may still press
# one on a stale keyboard: it must not be taken for a load message.
RETIRED_BUTTONS = frozenset({"🏠 Помещения", "📊 Статистика", "📑 Отчёты", "📦 Запасы", "🌡 Температура"})

MENU_BUTTONS = RETIRED_BUTTONS | frozenset(
    {BTN_LOAD, BTN_FIX, BTN_JOURNAL, BTN_SCHEDULE, BTN_ACCOUNT, BTN_MANAGE, BTN_NORMS, BTN_HELP}
)

# --- inline buttons ----------------------------------------------------------
IB_EDIT = "✏️ Исправить"
IB_DELETE = "🗑 Удалить"
IB_CONFIRM_DELETE = "Да, удалить"
IB_CANCEL = "Отмена"
IB_BACK = "« Назад"
IB_TODAY = "Сегодня"
IB_MONTH = "Текущий месяц"
IB_PREV_MONTH = "Прошлый месяц"
IB_CUSTOM = "Задать период"
IB_ALL_BOILERS = "Все котлы"
IB_REPORT_MONTH = "Расход за текущий месяц"
IB_REPORT_PREV_MONTH = "Расход за прошлый месяц"
IB_JOURNAL = "Журнал правок"
IB_ADD_USER = "➕ Как добавить пользователя"
IB_ADD_BY_ID = "➕ Добавить / найти по ID"
IB_DEACTIVATE = "🚫 Отключить"
IB_ADD_PREMISE = "➕ Добавить помещение"
IB_HOUSE_TOTAL = "Общая площадь дома"
IB_RENAME = "Название"
IB_AREA = "Площадь"
IB_MAKE_RESIDENTIAL = "Сделать жилым"
IB_MAKE_NON_RESIDENTIAL = "Сделать нежилым"
IB_RESIDENTIAL = "Жилое"
IB_NON_RESIDENTIAL = "Нежилое"
IB_PREV = "‹"
IB_NEXT = "›"
IB_HOUSES = "« К домам"
IB_EXPORT = "⬇️ Скачать список в Excel"
IB_ADD_NORM = "➕ Добавить диапазон"
IB_BOILERS = "« К котлам"
IB_M_BOILERS = "🔥 Котлы"
IB_M_HOUSES = "🏠 Дома"
IB_M_PREMISES = "🚪 Помещения"
IB_M_NORMS = "🌡 Нормы загрузки"
IB_M_USERS = "👥 Пользователи"
IB_M_ALERTS = "🔔 Оповещения"
IB_ADD_BOILER = "➕ Добавить котёл"
IB_ADD_HOUSE = "➕ Добавить дом"
IB_BOILER_HOUSES = "Дома котла"
IB_BOILER_NORMS = "Нормы загрузки"
IB_TENDED_WITH = "Топится вместе с"
IB_TENDED_ALONE = "Отдельно"
IB_HOUSE_BOILER = "Котёл дома"
IB_HOUSE_PREMISES = "Помещения"
IB_NO_BOILER = "Без котла"
IB_MANAGE = "« Управление"
IB_OPEN_ON = "🔓 Открытый доступ: вкл"
IB_OPEN_OFF = "🔒 Открытый доступ: выкл"
IB_SLOT_FREE = "Освободить"
IB_SLOT_TAKE = "Да, забрать себе"
IB_DAILY = "Каждый день"
IB_DAILY_DROP = "Убрать «каждый день»"
IB_STOCK_ADD = "➕ Пополнить"
IB_STOCK_LOG = "Журнал пополнений"
IB_STOCK_CANCEL = "Да, отменить запись"
IB_LOAD_CONFIRM = "Да, записать"
IB_LOAD_REJECT = "Нет, не записывать"

ROLE_LABELS = {
    Role.ADMIN.value: "администратор",
    Role.ACCOUNTANT.value: "бухгалтер",
    Role.STOKER.value: "кочегар",
    Role.USER.value: "пользователь",
}


BOT_COMMANDS = {
    "start": "Главное меню",
    "help": "Справка",
    "cancel": "Отменить текущий ввод",
    "id": "Мой Telegram ID",
}


# --- formatting helpers ------------------------------------------------------
def house_label(code: str) -> str:
    """Names are stored in their display form already."""
    return code


def boiler_label(boiler: Boiler) -> str:
    """A boiler is always shown by its own name; houses are never appended."""
    return f"Котёл {house_label(boiler.code)}"


def boiler_short(boiler: Boiler) -> str:
    return house_label(boiler.code)


def xlsx_boiler(boiler: Boiler) -> str:
    return f"Котел {house_label(boiler.code).lower()}"


def fmt_num(value: Decimal | float | int, places: int = 1) -> str:
    text = f"{Decimal(value):,.{places}f}".replace(",", " ")
    if "." in text and places == 1:
        text = text.rstrip("0").rstrip(".")
    return text


def fmt_kg(value: Decimal | float | int) -> str:
    return f"{fmt_num(value)} кг"


def fmt_money(value: Decimal) -> str:
    return f"{fmt_num(value, 2)} грн"


def fmt_temp(value: Decimal | float | None) -> str:
    if value is None:
        return "нет данных"
    return f"{Decimal(value):+.1f}°C".replace("-", "−")


def fmt_dt(value: datetime, tz: ZoneInfo) -> str:
    return value.astimezone(tz).strftime("%d.%m.%Y %H:%M")


def fmt_day(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def fmt_period(period: Period) -> str:
    if period.is_single_day:
        return fmt_day(period.first_day)
    return f"{fmt_day(period.first_day)} – {fmt_day(period.last_day)}"


# Characters people use to make a Telegram name look empty
_BLANK_CHARS = {"\u3164", "\u115f", "\u1160", "\u2800", "\uffa0"}


def is_blank(text: str | None) -> bool:
    """True if the text has no visible characters (spaces, zero-width, fillers)."""
    return not any(
        ch not in _BLANK_CHARS and unicodedata.category(ch)[0] not in ("Z", "C")
        for ch in text or ""
    )


def display_name(user: User) -> str:
    """Name to show: profile name, else @username, else phone, else Telegram id."""
    if not is_blank(user.full_name):
        return user.full_name.strip()
    if user.username:
        return f"@{user.username}"
    return user.phone or str(user.tg_id or user.id)


def user_name(user: User) -> str:
    return escape(display_name(user))


# --- common ------------------------------------------------------------------
def user_link(user: User) -> str:
    """The name as a link that opens the person's Telegram profile.

    A public @username gives the most reliable link; otherwise the account id
    is used (Telegram shows it as plain text if the person forbids such links).
    """
    name = user_name(user)
    if user.username:
        return f'<a href="https://t.me/{escape(user.username)}">{name}</a>'
    if user.tg_id:
        return f'<a href="tg://user?id={user.tg_id}">{name}</a>'
    return name


def welcome(user: User) -> str:
    return (
        f"Здравствуйте, {user_name(user)}!\n"
        f"Ваша роль: <b>{ROLE_LABELS[user.role]}</b>.\n"
        "Выберите действие в меню."
    )


def no_access(tg_id: int) -> str:
    return (
        "У вас пока нет доступа к боту.\n\n"
        "Попросите администратора добавить вас. Чтобы он мог это сделать, "
        "нажмите кнопку ниже и отправьте свой номер телефона — либо сообщите "
        f"администратору ваш Telegram ID: <code>{tg_id}</code>."
    )


ACCESS_GRANTED = "Доступ открыт."
PHONE_NOT_FOUND = (
    "Этого номера нет в списке. Сообщите администратору ваш Telegram ID: <code>{tg_id}</code>."
)
FOREIGN_CONTACT = "Отправьте, пожалуйста, собственный номер кнопкой ниже."
CANCELLED = "Ввод отменён."
MENU_UPDATED = "Меню обновлено."
UNKNOWN = "Не понял сообщение. Воспользуйтесь меню ниже или командой /help."
FORBIDDEN = "Недостаточно прав."
YOUR_ID = "Ваш Telegram ID: <code>{tg_id}</code>"


def help_text(role: str, boilers: list[str]) -> str:
    lines = ["<b>Учёт расхода топливных брикетов</b>", ""]
    if role in (Role.ADMIN.value, Role.STOKER.value):
        lines += [
            "<b>Внесение загрузки</b>",
            "Отправьте сообщение в формате <code>котёл-кг</code>, например "
            "<code>2а-40</code>, <code>4-30</code>, <code>4б-25</code>. "
            "Регистр букв не важен. Или нажмите «" + BTN_LOAD + "» и выберите котёл.",
            "Котлы: " + (", ".join(boilers) or "пока не заведены") + ".",
            "Если количество не соответствует рекомендуемому для текущей "
            "температуры, бот попросит подтвердить значение.",
            "Ошиблись — «" + BTN_FIX + "». Все исправления попадают в журнал.",
            "",
            "<b>График топки</b>",
            "«" + BTN_SCHEDULE + "» — кто и когда топит: 🟢 свободно, 🟡 занято. Нажмите на свободное "
            "время, чтобы занять его; на своё — чтобы освободить, взять второй котёл или занять "
            "на каждый день; на чужое — чтобы забрать себе (прежний кочегар получит уведомление).",
            "Если за 15 минут до топки время никто не занял, бот предупредит всех кочегаров (кроме топки в 06:00).",
            "",
        ]
    lines += [
        "<b>Журнал за сегодня</b>",
        "«" + BTN_JOURNAL + "» — когда и сколько загружено в каждый котёл сегодня, одним сообщением.",
        "",
        "<b>Запасы</b>",
        "«" + BTN_ACCOUNT + "» → «" + IB_ACC_STOCK + "» — сколько брикетов осталось на складе, по ценам, и средняя цена тонны.",
        "",
        "<b>Нормы</b>",
        "«" + BTN_NORMS + "» — рекомендуемая загрузка каждого котла по температуре.",
        "",
        "<b>Статистика</b>",
        "«" + BTN_ACCOUNT + "» → «" + IB_ACC_STATS + "» — расход по котлам за день, месяц или произвольный период.",
    ]
    if role in (Role.ADMIN.value, Role.ACCOUNTANT.value):
        lines += [
            "",
            "<b>Отчёты</b>",
            "«" + BTN_ACCOUNT + "» → «" + IB_ACC_REPORTS + "» — расход за месяц со стоимостью по ценам поставок "
            "(расход списывается с самых ранних поставок), "
            "журнал правок.",
            "",
            "<b>Пополнение запасов</b>",
            "В «" + IB_ACC_STOCK + "»: «" + IB_STOCK_ADD + "» — тонны и цена за тонну; "
            "«" + IB_STOCK_LOG + "» — кто, когда и сколько внёс, там же можно отменить ошибочную запись. "
            "Остаток уменьшается на загрузки, внесённые кочегарами, начиная с первого пополнения; "
            "сначала расходуются самые ранние партии. Если сожгли больше, чем внесено, "
            "остаток показывается отрицательным, и следующее пополнение сначала покрывает его.",
            "",
            "<b>Помещения</b>",
            "«" + BTN_MANAGE + "» → «" + IB_M_PREMISES + "» — список помещений каждого дома: добавление, "
            "изменение названия, площади и признака «жилое».",
            "Можно загрузить списком: отправьте боту файл Excel (.xlsx; из Google "
            "Таблиц — «Файл → Скачать → Microsoft Excel») с колонками "
            "<b>дом, название, площадь, жилое</b> (жилое: да/нет, по умолчанию да). "
            "Строка с названием <code>*</code> задаёт общую площадь дома. "
            "Шаблон — кнопка «" + IB_EXPORT + "». CSV тоже принимается.",
            "Подходит и таблица, где дома стоят рядом: в первой строке «Дом 2а», "
            "«Дом 2б»…, под каждым — пара столбцов «квартира, площадь»; "
            "помещения с названием на «НП» считаются нежилыми.",
        ]
    if role == Role.ADMIN.value:
        lines += [
            "",
            "<b>Управление</b>",
            "«" + BTN_MANAGE + "» — котлы и дома (добавление, переименование, удаление, "
            "привязка домов к котлам), нормы загрузки по температуре, пользователи и роли.",
            "«" + IB_M_ALERTS + "» — напоминания о незанятой топке: 🔔 включено, 🔕 выключено.",
            "Чтобы добавить пользователя, перешлите боту его контакт "
            "(скрепка → Контакт) и выберите роль.",
            "Переключатель «Открытый доступ»: когда включён, любой, кто откроет бота, "
            "сам получает роль «пользователь»; роли выше назначаете вы.",
        ]
    lines += ["", "/cancel — отменить текущий ввод."]
    return "\n".join(lines)


# --- loads -------------------------------------------------------------------
CHOOSE_BOILER = "Выберите котёл:"
NO_BOILERS = "Котлы ещё не заведены. Администратор добавляет их в «" + BTN_MANAGE + "» → «Котлы»."
LOAD_FORMAT_HINT = (
    "Формат: <code>котёл-кг</code>, например <code>2а-40</code>, <code>4-30</code>, "
    "<code>4б-25</code>."
)


def ask_kg(boiler: Boiler) -> str:
    return f"{boiler_label(boiler)}.\nСколько килограммов загружено? Отправьте число."


def parse_error(error: ParseError, boilers: list[str] | None = None) -> str:
    if error.reason == ParseError.BOILER:
        if not boilers:
            return NO_BOILERS
        return (
            f"❌ Котла «{escape(error.detail)}» нет. Котлы: {', '.join(boilers)}.\n" + LOAD_FORMAT_HINT
        )
    if error.reason == ParseError.AMOUNT:
        return "❌ Количество должно быть положительным числом, например <code>40</code>."
    if error.reason == ParseError.TOO_MUCH:
        return f"❌ Слишком много для одной загрузки (максимум {fmt_kg(Decimal(error.detail))})."
    return "❌ Не удалось разобрать сообщение.\n" + LOAD_FORMAT_HINT


def load_line(load: Load, tz: ZoneInfo) -> str:
    return (
        f"{fmt_dt(load.loaded_at, tz)} · {boiler_short(load.boiler)} · "
        f"<b>{fmt_kg(load.kg)}</b> · {fmt_temp(load.temp_c)}"
    )


def load_button(load: Load, tz: ZoneInfo) -> str:
    stamp = load.loaded_at.astimezone(tz).strftime("%d.%m %H:%M")
    return f"{stamp} · {boiler_short(load.boiler)} · {fmt_kg(load.kg)}"


def load_saved(load: Load, tz: ZoneInfo, today_total: Decimal) -> str:
    return "\n".join(
        [
            "✅ Записано",
            f"{boiler_label(load.boiler)}: <b>{fmt_kg(load.kg)}</b>",
            f"Время: {fmt_dt(load.loaded_at, tz)}",
            f"Температура на улице: {fmt_temp(load.temp_c)}",
            f"Сегодня по котлу: {fmt_kg(today_total)}",
        ]
    )


def _whole_degrees(value: int) -> str:
    return f"{value:+d}".replace("-", "−").replace("+0", "0")


def norm_range(norm: LoadNorm) -> str:
    """Show the range in whole degrees, the way the paper table is written.

    Stored bounds are half-open [temp_from, temp_to); e.g. [-9.5, -4.5) covers
    exactly the temperatures that round to -9…-5.
    """
    low = None if norm.temp_from is None else math.ceil(norm.temp_from)
    high = None if norm.temp_to is None else math.ceil(norm.temp_to) - 1
    if low is None and high is None:
        return "при любой температуре"
    if low is None:
        return f"{_whole_degrees(high)}°C и ниже"
    if high is None:
        return f"{_whole_degrees(low)}°C и выше"
    return f"{_whole_degrees(low)}…{_whole_degrees(high)}°C"


def norm_kg(norm: LoadNorm) -> str:
    if norm.kg_min == norm.kg_max:
        return fmt_kg(norm.kg_min)
    return f"{fmt_num(norm.kg_min)}–{fmt_kg(norm.kg_max)}"


def norm_mismatch(boiler: Boiler, kg: Decimal, temp: float, norm: LoadNorm) -> str:
    return (
        f"⚠️ {boiler_label(boiler)}: вы ввели <b>{fmt_kg(kg)}</b>.\n"
        f"Сейчас на улице {fmt_temp(temp)}; рекомендуемая загрузка "
        f"({norm_range(norm)}) — <b>{norm_kg(norm)}</b>.\n"
        "Это правильное значение?"
    )


LOAD_REJECTED = "Загрузка не записана. Отправьте правильное значение."


def load_card(load: Load, tz: ZoneInfo) -> str:
    return (
        f"Запись №{load.id}\n{boiler_label(load.boiler)}: <b>{fmt_kg(load.kg)}</b>\n"
        f"Время: {fmt_dt(load.loaded_at, tz)}\n"
        f"Температура: {fmt_temp(load.temp_c)}\n"
        f"Внёс: {user_link(load.user)}"
    )


NO_LOADS_TO_FIX = "Записей для исправления нет."
CHOOSE_LOAD = "Выберите запись для исправления:"
LOAD_NOT_FOUND = "Запись не найдена или уже удалена."
ASK_NEW_KG = "Запись №{id}: сейчас {kg}. Отправьте правильное количество килограммов."
CONFIRM_DELETE = "Удалить запись №{id} ({kg})?"


def load_updated(load: Load, old_kg: Decimal) -> str:
    return f"✅ Запись №{load.id} исправлена: {fmt_kg(old_kg)} → <b>{fmt_kg(load.kg)}</b>."


def load_deleted(load_id: int) -> str:
    return f"🗑 Запись №{load_id} удалена."


def norms_overview(
    tables: list[tuple[Boiler, list[LoadNorm]]],
    temp: float | None,
    current_ids: frozenset[int] = frozenset(),
) -> str:
    """Read-only norms of every boiler; boilers without norms are omitted.

    The first line is the temperature outside; rows whose ids are in
    current_ids (the ones that apply at that temperature) are marked. The upper
    bound of a range is the night load: it gets an asterisk and a footnote.
    """
    blocks = []
    starred = False
    for boiler, norms in tables:
        if not norms:
            continue
        lines = [f"Котел {boiler.code.lower()}:"]
        for norm in norms:
            if norm.kg_min == norm.kg_max:
                kg = f"{fmt_num(norm.kg_min)}кг"
            else:
                kg = f"{fmt_num(norm.kg_min)}–{fmt_num(norm.kg_max)}*кг"
                starred = True
            line = f"{norm_range(norm)} - {kg}"
            lines.append(f"<b>{line} ✅</b>" if norm.id in current_ids else line)
        blocks.append("\n".join(lines))
    if not blocks:
        return NORMS_EMPTY
    if starred:
        blocks.append(NORMS_NIGHT_NOTE)
    return "\n\n".join([current_temp(temp), *blocks])


NORMS_EMPTY = "Нормы загрузки не заданы."
NORMS_NIGHT_NOTE = "* - ночная загрузка"


def current_temp(value: float | None) -> str:
    if value is None:
        return "Не удалось получить температуру, попробуйте позже."
    return f"Сейчас на улице {fmt_temp(value)}"


# --- statistics --------------------------------------------------------------
CHOOSE_PERIOD = "За какой период показать расход?"
ASK_PERIOD = (
    "Отправьте период в формате <code>ДД.ММ.ГГГГ-ДД.ММ.ГГГГ</code>, "
    "например <code>01.12.2026-14.12.2026</code>. Можно одну дату."
)
BAD_PERIOD = "❌ Не удалось разобрать период.\n" + ASK_PERIOD
PERIOD_EXPIRED = "Период не задан, начните заново: «" + IB_ACC_STATS + "»."


def choose_scope(period: Period) -> str:
    return f"Период: {fmt_period(period)}.\nПо какому котлу?"


def stats_summary(period: Period, totals: list) -> str:
    lines = ["📊 <b>Расход брикетов</b>", f"Период: {fmt_period(period)}", ""]
    for total in totals:
        line = f"{boiler_label(total.boiler)}: <b>{fmt_kg(total.kg)}</b>"
        if total.count:
            line += f"\n   загрузок: {total.count}, ср. температура: {fmt_temp(total.avg_temp)}"
        lines.append(line)
    if len(totals) > 1:
        lines += ["", f"Итого: <b>{fmt_kg(sum((t.kg for t in totals), Decimal(0)))}</b>"]
    return "\n".join(lines)


def stats_loads(loads: list[Load], tz: ZoneInfo) -> str:
    if not loads:
        return ""
    lines = ["", "<b>Загрузки:</b>"]
    for load in loads:
        stamp = load.loaded_at.astimezone(tz).strftime("%H:%M")
        lines.append(f"{stamp} — {fmt_kg(load.kg)} ({fmt_temp(load.temp_c)})")
    return "\n".join(lines)


def stats_daily(days: list, limit: int = 62) -> str:
    if not days:
        return ""
    lines = ["", "<b>По дням:</b>"]
    for day in days[:limit]:
        lines.append(
            f"{day.day.strftime('%d.%m')} — {fmt_kg(day.kg)} "
            f"(загрузок: {day.count}, {fmt_temp(day.avg_temp)})"
        )
    if len(days) > limit:
        lines.append("…")
    return "\n".join(lines)


def day_journal(boilers: list[Boiler], loads: list[Load], tz: ZoneInfo) -> str:
    """Today's loads grouped by boiler; boilers without loads are omitted."""
    blocks = []
    for boiler in boilers:
        own = [load for load in loads if load.boiler_id == boiler.id]
        if not own:
            continue
        lines = [f"Котел {house_label(boiler.code).lower()}:"]
        for load in own:
            stamp = load.loaded_at.astimezone(tz).strftime("%H:%M")
            lines.append(f"{stamp} - {fmt_num(load.kg)}кг ({user_link(load.user)})")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) or JOURNAL_DAY_EMPTY


JOURNAL_DAY_EMPTY = "Сегодня загрузок не было."


# --- stoking schedule ----------------------------------------------------------
_WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


def group_label(group: Group) -> str:
    return "Котел " + ",".join(house_label(b.code).lower() for b in group.boilers)


def fmt_slot(slot: datetime) -> str:
    return f"{_WEEKDAYS[slot.weekday()]} {slot:%H:%M}"


def short_names(users: list[User]) -> dict[int, str]:
    """User id -> first name for a button; the full name if first names coincide."""
    full = {user.id: display_name(user) for user in users}
    first = {}
    for user_id, name in full.items():
        word = name.split()[0]
        first[user_id] = word if any(ch.isalnum() for ch in word) else name
    words = [word.casefold() for word in first.values()]
    return {
        user_id: word if words.count(word.casefold()) == 1 else full[user_id]
        for user_id, word in first.items()
    }


def slot_button(slot: datetime, name: str | None) -> str:
    return f"🟢 {fmt_slot(slot)}" if name is None else f"🟡 {fmt_slot(slot)} {name}"


SCHEDULE_TITLE = "График топки"
SLOT_PAST = "Это время уже прошло."
SLOT_CHANGED = "График только что изменился, посмотрите ещё раз."


def _slot_title(group: Group, slot: datetime) -> str:
    return f"{group_label(group)}, {fmt_slot(slot)}"


def slot_card(group: Group, slot: datetime, current: Holding, viewer: User) -> str:
    daily = " 🔁 каждый день" if current.is_daily else ""
    if current.user.id == viewer.id:
        return f"{_slot_title(group, slot)} - вы{daily}"
    text = f"{_slot_title(group, slot)} - {user_link(current.user)}{daily}\nЗабрать себе?"
    return text + (" Только на этот день." if current.is_daily else "")


def slot_also(group: Group) -> str:
    return f"Взять и {group_label(group).lower()}"


def slot_claim(group: Group) -> str:
    return f"Беру {group_label(group).lower()}"


def slot_booked(group: Group, slot: datetime) -> str:
    return f"Записано: {_slot_title(group, slot)}"


def slot_freed(group: Group, slot: datetime) -> str:
    return f"Свободно: {_slot_title(group, slot)}"


def daily_booked(group: Group, slot: datetime) -> str:
    return f"Записано: {group_label(group)}, каждый день в {slot:%H:%M}"


def daily_removed(group: Group, slot: datetime) -> str:
    return f"Снято: {group_label(group)}, каждый день в {slot:%H:%M}"


def confirm_daily(group: Group, slot: datetime, holder: User) -> str:
    return (
        f"{group_label(group)}, каждый день в {slot:%H:%M} - {user_link(holder)}\n"
        "Забрать себе насовсем?"
    )


def slot_lost(group: Group, slot: datetime, by: User, was_daily: bool) -> str:
    text = f"📅 {_slot_title(group, slot)}: вместо вас топит {user_link(by)}."
    return text + (" Только в этот день, дальше по графику вы." if was_daily else "")


def daily_lost(group: Group, slot: datetime, by: User) -> str:
    return f"📅 {group_label(group)}, каждый день в {slot:%H:%M}: вместо вас теперь топит {user_link(by)}."


def daily_cancelled(group: Group, slot: datetime, by: User) -> str:
    return f"📅 {group_label(group)}: {user_link(by)} снимает вашу ежедневную бронь на {slot:%H:%M}."


def not_notified(user: User) -> str:
    return f"График изменён, но уведомление не дошло: {display_name(user)}. Предупредите лично."


def alert_button(hour: int, is_on: bool) -> str:
    return f"{'🔔' if is_on else '🔕'} {hour:02d}:00"


def slot_free_warning(slot: datetime, groups: list[Group], minutes: int) -> str:
    names = "\n".join(group_label(g) for g in groups)
    return f"⚠️ Топка в {slot:%H:%M} (через {minutes} мин) никем не занята:\n{names}"


# --- stock ---------------------------------------------------------------------
def fmt_tonnes(value: Decimal) -> str:
    text = f"{value:,.3f}".replace(",", " ").rstrip("0").rstrip(".").replace("-", "−")
    return f"{text} т"


def fmt_price(value: Decimal) -> str:
    text = f"{value:,.2f}".replace(",", " ")
    return (text[:-3] if text.endswith(".00") else text) + " грн"


def _compact_tonnes(value: Decimal) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".").replace("-", "−") + "т"


def _compact_price(value: Decimal) -> str:
    text = f"{value:.2f}"
    return (text[:-3] if text.endswith(".00") else text) + "грн"


def stock_summary(summary) -> str:
    """What is left on stock: one "tonnes - price" line per price, then the average.

    The layout was given by the customer. With nothing left (or a negative
    balance, when more was burnt than entered) only the balance is shown.
    """
    if not summary.tracked:
        return STOCK_EMPTY
    if not summary.groups:
        balance = summary.total_tonnes - summary.shortage_tonnes
        return f"Запасы брикетов: {_compact_tonnes(balance)}"
    lines = ["Запасы брикетов:"]
    lines += [f"{_compact_tonnes(tonnes)} - {_compact_price(price)}" for price, tonnes in summary.groups]
    lines += ["", f"Средняя цена: {fmt_price(summary.average_price)} / тонна"]
    return "\n".join(lines)


STOCK_EMPTY = "Запасы не внесены."
ASK_STOCK_TONNES = "Сколько тонн поступило? Отправьте число, например <code>5</code> или <code>5,5</code>."
ASK_STOCK_PRICE = "Цена за тонну в гривнах? Например <code>9500</code>."
BAD_STOCK_TONNES = "❌ Количество — положительное число тонн, например <code>5,5</code>."
BAD_STOCK_PRICE = "❌ Цена — положительное число, например <code>9500</code> или <code>9500,50</code>."
STOCK_ENTRY_NOT_FOUND = "Запись не найдена или уже отменена."
STOCK_JOURNAL_EMPTY = "Пополнений ещё не было."


def stock_entry(delivery: StockDelivery) -> str:
    return f"{fmt_tonnes(delivery.tonnes)} по {fmt_price(delivery.price_per_ton)}"


def stock_added(delivery: StockDelivery) -> str:
    return f"✅ Внесено: {stock_entry(delivery)}"


def stock_journal(entries: list[StockDelivery], tz: ZoneInfo) -> str:
    if not entries:
        return STOCK_JOURNAL_EMPTY
    lines = ["Журнал пополнений:"]
    for entry in entries:
        line = f"{fmt_dt(entry.created_at, tz)} - {stock_entry(entry)} ({user_link(entry.user)})"
        if entry.is_deleted:
            who = f" ({user_link(entry.remover)})" if entry.remover is not None else ""
            line = f"<s>{line}</s> отменено{who}"
        lines.append(line)
    return "\n".join(lines)


def stock_journal_button(entry: StockDelivery, tz: ZoneInfo) -> str:
    stamp = entry.created_at.astimezone(tz).strftime("%d.%m %H:%M")
    return f"🗑 {stamp} · {stock_entry(entry)}"


def confirm_stock_cancel(entry: StockDelivery, tz: ZoneInfo) -> str:
    return (
        f"Отменить пополнение {fmt_dt(entry.created_at, tz)} — {stock_entry(entry)}? "
        "Запись останется в журнале как отменённая, из запасов она будет вычтена."
    )


# --- accounting --------------------------------------------------------------
REPORTS_MENU = "Отчёты и расчёты:"
def month_report(period: Period, totals: list, costs) -> str:
    """Monthly report: what was burnt at which price, the cost and its split by boiler.

    costs is None while no stock delivery has been entered.
    """
    lines = [f"📑 <b>Отчёт за {fmt_period(period)}</b>", ""]
    if costs is None:
        lines += ["Стоимость не рассчитана: запасы не внесены («" + IB_ACC_STOCK + "»).", ""]
    else:
        lines.append("Израсходовано:")
        lines += [
            f"{_compact_tonnes(kg / Decimal(1000))} - {_compact_price(price)}"
            for price, kg in costs.by_price
        ]
        if costs.unpriced_kg > 0:
            lines.append(f"{_compact_tonnes(costs.unpriced_kg / Decimal(1000))} - без цены")
        lines += ["", f"Стоимость: <b>{fmt_price(costs.total)}</b>", ""]
    for item in totals:
        line = f"{boiler_label(item.boiler)}: {fmt_kg(item.kg)}"
        if costs is not None and item.kg > 0:
            line += f" — {fmt_price(costs.by_boiler.get(item.boiler.id, Decimal(0)))}"
        lines.append(line)
    lines += ["", f"Итого: {fmt_kg(sum((t.kg for t in totals), Decimal(0)))}"]
    return "\n".join(lines)


def journal(edits: list[LoadEdit], tz: ZoneInfo) -> str:
    lines = ["<b>Журнал правок</b> (последние записи)", ""]
    for edit in edits:
        if edit.action == LoadEdit.ACTION_DELETE:
            change = f"удалено {fmt_kg(edit.old_kg)}"
        else:
            change = f"{fmt_kg(edit.old_kg)} → {fmt_kg(edit.new_kg)}"
        lines.append(
            f"{fmt_dt(edit.created_at, tz)} · {user_link(edit.editor)}\n"
            f"   запись №{edit.load_id} ({boiler_short(edit.load.boiler)}, "
            f"{fmt_dt(edit.load.loaded_at, tz)}): {change}"
        )
    return "\n".join(lines)


# --- spreadsheet captions ----------------------------------------------------
XLSX_SUMMARY_SHEET = "Сводка"
XLSX_PREMISES_SHEET = "Помещения"
XLSX_DAILY_SHEET = "По дням"
XLSX_PREMISES_IMPORT_HEADER = ["Дом", "Название", "Площадь, м²", "Жилое"]
PREMISES_FILE = "pomeshcheniya.xlsx"
PREMISES_EXPORT_CAPTION = (
    "Список помещений. Файл можно отредактировать в Excel или Google Таблицах "
    "и отправить боту обратно."
)
XLSX_PERIOD = "Период"
XLSX_SUMMARY_HEADER = ["Котёл", "Расход, кг", "Стоимость, грн"]
XLSX_PRICES_HEADER = ["Цена тонны, грн", "Израсходовано, т", "Сумма, грн"]
XLSX_UNPRICED = "без цены"
XLSX_TOTAL = "Итого"
XLSX_GRAND_TOTAL = "ВСЕГО"
MONTH_FILE = "rashod_{first}_{last}.xlsx"


# --- administration ----------------------------------------------------------
MANAGE_MENU = "Управление:"
ALERTS_MENU = "Оповещения о незанятой топке:"
OPEN_ACCESS_ON = (
    "Открытый доступ включён: любой, кто откроет бота, получает роль «пользователь» "
    "(журнал, статистика, температура, нормы)."
)
OPEN_ACCESS_OFF = (
    "Открытый доступ выключен: новых людей добавляет только администратор. "
    "Уже зашедшие пользователи остаются — отключить их можно в «Пользователи»."
)

# --- boilers and houses registry ---------------------------------------------
BOILERS_MENU = "Котлы. Выберите котёл или добавьте новый."
HOUSES_MENU = "Дома. Выберите дом или добавьте новый."
ASK_BOILER_NAME = (
    "Отправьте название котла: цифры и буквы без пробелов, до 8 символов, "
    "например <code>2а</code>. Именно так кочегар будет указывать котёл в сообщении."
)
ASK_HOUSE_NAME = (
    "Отправьте название (номер) дома: цифры и буквы без пробелов, до 8 символов, "
    "например <code>2б</code>."
)
BAD_REGISTRY_NAME = "❌ Только цифры и буквы, без пробелов и знаков, до 8 символов."
BOILER_DUPLICATE = "❌ Котёл с таким названием уже есть."
HOUSE_DUPLICATE = "❌ Дом с таким названием уже есть."
BOILER_NOT_FOUND = "Котёл не найден."
HOUSE_NOT_FOUND = "Дом не найден."
BOILER_DELETED = "🗑 Котёл удалён."
BOILER_ARCHIVED = "🗑 Котёл убран. Его прошлые загрузки остались в отчётах."
HOUSE_DELETED = "🗑 Дом удалён."
CHOOSE_HOUSE_BOILER = "Какой котёл отапливает дом {house}?"


def house_title(house: House) -> str:
    return f"Дом {house.code}"


def boiler_card(boiler: Boiler) -> str:
    houses = ", ".join(h.code for h in boiler.houses) or "не привязаны"
    return f"<b>Котёл {boiler.code}</b>\nДома: {houses}"


def choose_tended_with(boiler: Boiler) -> str:
    return (
        f"С каким котлом вместе топится котёл {boiler.code}? В графике у них будет один столбец.\n"
        "Брони самого котла при объединении удалятся."
    )


def boiler_houses(boiler: Boiler) -> str:
    return (
        f"<b>Котёл {boiler.code}</b>\nОтметьте дома, которые он отапливает. "
        "У дома может быть только один котёл."
    )


def boiler_house_button(house: House, boiler: Boiler) -> str:
    if house.boiler_id == boiler.id:
        return f"✅ Дом {house.code}"
    if house.boiler is not None:
        return f"Дом {house.code} (сейчас котёл {house.boiler.code})"
    return f"Дом {house.code}"


def confirm_boiler_delete(boiler: Boiler, loads_count: int) -> str:
    text = f"Удалить котёл {boiler.code}? Его нормы загрузки будут удалены, дома отвязаны."
    if loads_count:
        text += (
            f"\nПо котлу есть записи о загрузках ({loads_count}): они сохранятся в отчётах, "
            "а сам котёл исчезнет из меню и ввода."
        )
    return text


def house_card(house: House, premises_count: int) -> str:
    boiler = house.boiler.code if house.boiler is not None else "не привязан"
    return f"<b>Дом {house.code}</b>\nКотёл: {boiler}\nПомещений: {premises_count}"


def confirm_house_delete(house: House, premises_count: int) -> str:
    text = f"Удалить дом {house.code}?"
    if premises_count:
        text += f"\nВместе с ним будут удалены его помещения ({premises_count})."
    return text


USER_GROUPS = {
    Role.ADMIN.value: "Администраторы",
    Role.ACCOUNTANT.value: "Бухгалтеры",
    Role.STOKER.value: "Кочегары",
    "off": "Отключённые",
}


def users_menu(plain_users: int) -> str:
    return (
        "Пользователи бота. Выберите группу.\n"
        f"Обычных пользователей: {plain_users} — в списках они не показываются. "
        "Чтобы открыть карточку любого человека, нажмите «" + IB_ADD_BY_ID + "» и отправьте его ID."
    )


def users_group(group: str, count: int, page: int, pages: int) -> str:
    text = f"{USER_GROUPS[group]}: {count}"
    if pages > 1:
        text += f"\nСтраница {page + 1} из {pages}"
    return text


def users_group_button(group: str, count: int) -> str:
    return f"{USER_GROUPS[group]} ({count})"
ADD_USER_HINT = (
    "Два способа добавить пользователя:\n\n"
    "1. Отправьте боту его контакт: скрепка → «Контакт» (или профиль человека → "
    "«Поделиться контактом»), затем выберите роль. Если у контакта нет "
    "Telegram-аккаунта в вашей адресной книге, человек будет добавлен по номеру "
    "телефона и получит свою роль, когда откроет бота и отправит ему свой номер "
    "(скрепка → «Контакт» → свой).\n\n"
    "2. Если человек запретил пересылать свой контакт — кнопка «" + IB_ADD_BY_ID + "». "
    "Свой Telegram ID он узнает, отправив боту команду /id."
)
ASK_USER_ID = (
    "Отправьте Telegram ID пользователя — число, например <code>123456789</code>. "
    "Человек узнает свой ID, отправив боту /id.\n"
    "Если такой пользователь уже есть, откроется его карточка: там можно сменить роль или отключить."
)
BAD_USER_ID = "❌ Telegram ID — это положительное число, например <code>123456789</code>."
ENV_ADMIN_LOCKED = "Этот администратор задан в конфигурации (ADMINS), изменить его роль в боте нельзя."
CONTACT_EXPIRED = "Контакт не найден, отправьте его ещё раз."
USER_NOT_FOUND = "Пользователь не найден."


def user_line(user: User) -> str:
    """Button label inside a group: the group already tells the role."""
    return display_name(user)


def ask_role(name: str, phone: str | None, has_tg: bool) -> str:
    text = f"Контакт: <b>{escape(name)}</b>"
    if phone:
        text += f", +{phone}"
    if not has_tg:
        text += "\n<i>Telegram ID неизвестен — пользователь получит доступ после того, как отправит боту свой номер.</i>"
    text += "\n<i>В боте будет имя из профиля Telegram этого человека, а не из ваших контактов.</i>"
    return text + "\nВыберите роль:"


def user_card(user: User, is_env_admin: bool) -> str:
    lines = [
        f"<b>{user_link(user)}</b>",
        f"Роль: {ROLE_LABELS[user.role]}",
        f"Телефон: {'+' + user.phone if user.phone else '—'}",
        f"Telegram ID: {user.tg_id or 'ещё не привязан'}",
        f"Статус: {'активен' if user.is_active else 'отключён'}",
    ]
    if is_env_admin:
        lines.append("<i>Задан в конфигурации (ADMINS).</i>")
    return "\n".join(lines)


def role_assigned(user: User) -> str:
    return f"✅ {user_name(user)}: роль «{ROLE_LABELS[user.role]}»."


def user_deactivated(user: User) -> str:
    return f"🚫 {user_name(user)} отключён."


ROLE_GRANTED_NOTICE = "Вам открыт доступ к боту учёта брикетов. Роль: {role}. Напишите боту любое сообщение — меню обновится."


# --- premises ----------------------------------------------------------------
APARTMENT_NAME = "кв. {number}"


def residential_label(is_residential: bool) -> str:
    return "жилое" if is_residential else "нежилое"


def yes_no(value: bool) -> str:
    return "да" if value else "нет"


def fmt_area(value: Decimal) -> str:
    return f"{fmt_num(value, 2)} м²"


def houses_overview(rows: list[tuple[House, list[Premise]]]) -> str:
    lines = ["<b>Помещения по домам</b>", ""]
    for house, units in rows:
        living = sum((p.area for p in units if p.is_residential), Decimal(0))
        other = sum((p.area for p in units if not p.is_residential), Decimal(0))
        line = (
            f"Дом {house_label(house.code)}: помещений {len(units)}, "
            f"жилая площадь {fmt_area(living)}, нежилая {fmt_area(other)}"
        )
        if house.total_area:
            line += f", общая площадь дома {fmt_area(house.total_area)}"
        lines.append(line)
    if not rows:
        lines.append("Дома ещё не заведены. Администратор добавляет их в «" + BTN_MANAGE + "» → «Дома».")
    lines += ["", "Выберите дом. Список можно загрузить файлом Excel (см. /help)."]
    return "\n".join(lines)


def house_premises(house: House, units: list[Premise], page: int, pages: int) -> str:
    total = sum((p.area for p in units), Decimal(0))
    lines = [
        f"<b>Дом {house_label(house.code)}</b>",
        f"Помещений: {len(units)}, сумма площадей: {fmt_area(total)}",
        "Общая площадь дома: "
        + (fmt_area(house.total_area) if house.total_area else "не задана (берётся сумма площадей)"),
    ]
    if pages > 1:
        lines.append(f"Страница {page + 1} из {pages}")
    return "\n".join(lines)


def premise_button(premise: Premise) -> str:
    mark = "" if premise.is_residential else " · нежилое"
    return f"{premise.name} — {fmt_area(premise.area)}{mark}"


def premise_card(premise: Premise) -> str:
    return (
        f"Дом {house_label(premise.house.code)}\n"
        f"Помещение: <b>{escape(premise.name)}</b>\n"
        f"Площадь: {fmt_area(premise.area)}\n"
        f"Тип: {residential_label(premise.is_residential)}"
    )


ASK_PREMISE_NAME = "Отправьте название помещения, например <code>кв. 12</code> или <code>Магазин</code>."
ASK_PREMISE_AREA = "Отправьте площадь помещения в м², например <code>45.6</code>."
ASK_PREMISE_KIND = "Помещение жилое?"
ASK_HOUSE_TOTAL = (
    "Отправьте общую площадь дома в м². Отправьте <code>0</code>, чтобы сбросить "
    "(тогда в расчёте берётся сумма площадей помещений)."
)
BAD_PREMISE_NAME = "❌ Название должно быть непустым и не длиннее 64 символов."
BAD_PREMISE_AREA = "❌ Площадь должна быть положительным числом, например <code>45.6</code>."
PREMISE_DUPLICATE = "❌ Помещение с таким названием в этом доме уже есть."
PREMISE_NOT_FOUND = "Помещение не найдено."
PREMISE_SAVED = "✅ Сохранено."
CONFIRM_PREMISE_DELETE = "Удалить помещение «{name}»?"
PREMISE_DELETED = "🗑 Помещение удалено."
HOUSE_TOTAL_SAVED = "✅ Общая площадь дома сохранена."
INPUT_EXPIRED = "Ввод устарел, начните заново."


def premises_imported(premises: int, totals: int) -> str:
    return f"✅ Загружено: помещений — {premises}, общих площадей домов — {totals}."


def unknown_house(line: int, house: str, known: list[str]) -> str:
    listed = ", ".join(known) if known else "пока ни одного"
    return (
        f"❌ Строка {line}: дома «{escape(house)}» нет в справочнике (дома: {listed}). "
        "Ничего не загружено. Дома добавляет администратор: «" + BTN_MANAGE + "» → «Дома»."
    )


def table_error(line: int, reason: str) -> str:
    return f"❌ Ошибка в файле, строка {line}: {escape(reason)}"


# --- load norms --------------------------------------------------------------
NORMS_MENU = (
    "Рекомендуемая загрузка по диапазонам температуры. Если кочегар вводит "
    "значение вне рекомендуемого, бот просит подтверждение. Выберите котёл:"
)
ASK_NORM = (
    "Отправьте строку: <code>t_от t_до кг_мин кг_макс</code>. Граница «от» входит "
    "в диапазон, «до» — нет; <code>*</code> — без границы.\n"
    "Чтобы получить диапазон в целых градусах как в бумажной таблице, ставьте "
    "границы на половинах: <code>-9.5 -4.5 50 50</code> — это −9…−5°C, 50 кг; "
    "<code>* -9.5 60 70</code> — −10°C и ниже, 60–70 кг; "
    "<code>5 * 30 30</code> — +5°C и выше."
)
BAD_NORM_FORMAT = "❌ Не удалось разобрать строку.\n" + ASK_NORM
BAD_NORM_RANGE = "❌ Нижняя граница должна быть меньше верхней, а кг_мин — не больше кг_макс."
NORM_OVERLAP = "❌ Диапазон пересекается с уже заданным для этого котла. Сначала удалите старый."
NORM_NOT_FOUND = "Строка не найдена."


def norms_table(boiler: Boiler, norms: list[LoadNorm]) -> str:
    lines = [f"<b>{boiler_label(boiler)}</b> — нормы загрузки", ""]
    if not norms:
        lines.append("Таблица пуста: проверка количества не выполняется.")
    for norm in norms:
        lines.append(f"{norm_range(norm)}: <b>{norm_kg(norm)}</b>")
    if norms:
        lines += ["", "Чтобы изменить диапазон, удалите его и добавьте заново."]
    return "\n".join(lines)


def confirm_norm_delete(boiler: Boiler | None, norm: LoadNorm) -> str:
    name = f"Котёл {boiler.code}: " if boiler is not None else ""
    return f"Удалить норму? {name}{norm_range(norm)} — {norm_kg(norm)}"


def norm_button(norm: LoadNorm) -> str:
    return f"🗑 {norm_range(norm)}: {norm_kg(norm)}"


TABLE_BAD_FILE = "❌ Нужен файл Excel (.xlsx) или CSV (UTF-8 / Windows-1251) размером до 2 МБ."
