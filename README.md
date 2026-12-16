# boiler-metering-bot

Telegram bot that tracks solid-fuel briquette consumption in the boiler rooms of
a housing association. Boilers and houses are not hard-coded: an administrator
creates them in the bot, so a fresh deployment is set up entirely from the UI.

Stack: Python 3.12, aiogram 3, PostgreSQL 16, SQLAlchemy 2 (asyncpg),
Docker Compose. Outdoor temperature comes from the keyless
[Open-Meteo](https://open-meteo.com/) API (Kyiv by default).

## Quick start

```bash
cp .env.example .env      # fill in BOT_TOKEN, ADMINS, POSTGRES_PASSWORD
docker compose up -d --build
docker compose logs -f bot
```

`ADMINS` is a `;`-separated list of Telegram user ids. An admin can find the
id by sending `/id` to the bot.

Settings in `.env` (see `.env.example` for the full list):

| Variable | Meaning |
|----------|---------|
| `BOT_TOKEN` | bot token from @BotFather |
| `ADMINS` | Telegram ids of administrators, separated by `;` |
| `POSTGRES_*` | database name, user, password, host, port |
| `BOT_TZ` | time zone for "today", months and displayed times (default `Europe/Kyiv`) |
| `WEATHER_LAT`, `WEATHER_LON` | coordinates the outdoor temperature is requested for (default: Kyiv) |
| `MAX_LOAD_KG` | hard limit of a single load, kg (default 100) |
| `OPEN_ACCESS` | initial state of the open-access switch (default `true`) |

Apply a change with `docker compose up -d`.

The schema is created on start-up. The database starts empty: open the bot as
an admin and use "Management" to add boilers, houses, load norms and users.

## Roles

| Role | Can do |
|------|--------|
| admin | everything below + the "Management" menu: boilers, houses, recommended load table, users and roles |
| accountant | monthly consumption report (fuel cost by stock prices), stock deliveries and their journal, edit journal, premises (add / list / edit), everything a user can |
| stoker | enter loads, correct/delete own loads, the stoking schedule, everything a user can |
| user | today's load journal as a plain message; briquette stock by price and the average price; load norms with the current temperature (the upper bound of a range is the night load); statistics per boiler or total, for today / month / custom period |

Reports for the accountant are Excel workbooks (`.xlsx`, also opens in Google
Sheets) accompanied by a short text summary. Quick views (today's journal,
statistics) are plain messages.

Main menu: load and correction (stoker), norms, today's journal, "Accounting"
(statistics and stock for everybody, reports for accountants) and "Management"
(everything for the admin; an accountant sees it with premises only).

Admins are taken from `ADMINS` and cannot be demoted from inside the bot.

**Open access.** While it is on (the default, `OPEN_ACCESS=true`), anyone who
opens the bot is registered with the read-only `user` role by themselves; the
admin only assigns higher roles. The admin flips the switch in "Management";
with it off, strangers get a "no access" reply and must be added by the admin.
A user the admin has disabled never comes back through open access.

Users are added or promoted by an admin in two ways: share the person's
contact with the bot and pick a role, or — for people who hide their contact —
"Add by ID" with the numeric Telegram id (the person gets it with `/id`). A
contact without a Telegram id is registered by phone number; that person gets
the assigned role after sharing their own number with the bot.

Names shown in the bot are the people's own Telegram profile names (falling
back to the @username, then phone, then id) and link to their profiles.

## Management (admin)

All admin-only functions live under one main-menu button:

- **Boilers** — add, rename, delete, choose the houses a boiler heats, open
  its load norms. The boiler name is what a stoker types in a load message.
  Deleting a boiler that already has loads only archives it: it disappears
  from menus and input, past reports keep its data, and adding a boiler with
  the same name brings it back.
- **Houses** — add, rename, delete (together with its premises), choose the
  boiler, open its premises.
- **Load norms** and **Users** — see below.
- **Alerts** — switches of the free slot warnings, see "Stoking schedule".

Names of boilers and houses are up to 8 letters/digits without spaces and are
compared case-insensitively, Latin and Cyrillic letters alike (`2a` = `2А`).

## Entering loads

A stoker sends `boiler-kg`, for example `2a-40`, `4-30`, `4b-25`. The boiler
name is case-insensitive and may be typed in Latin or Cyrillic; the decimal
separator may be `.` or `,`. A name that is not in the boiler registry is an
error listing the existing boilers. A single load above `MAX_LOAD_KG` (100 by default) is
rejected. Each record stores the weight, the timestamp and the outdoor
temperature.

Every correction or deletion is written to the `load_edits` journal; deleted
loads are soft-deleted and excluded from all reports.

### Recommended load table

An admin maintains, per boiler, rows "outdoor temperature range → recommended
kg range" ("Management" → "Load norms"). A row is entered as
`t_from t_to kg_min kg_max`, e.g. `-10 -5 30 40`; `*` is an open bound. The
range is half-open: `t_from <= t < t_to`.

When a stoker enters a weight outside the row matching the current
temperature, the bot asks whether the value is correct and stores it only
after confirmation. With an empty table (the default), no temperature data or
no matching row, nothing is checked.

## Premises

Each house has a list of premises with a name, an area and a "residential"
flag. Admins and accountants manage them in the "Premises" menu: list per
house, add, rename, change area, toggle the flag, delete, and optionally set
an explicit total area of the house.

Bulk load from an Excel workbook (`.xlsx`, first sheet; from Google Sheets use
File → Download → Microsoft Excel) with the columns house, name, area,
residential. `residential` is optional (yes/no, default yes); the header row
is optional. A row whose name is `*` sets the explicit total area of the
house. The "Download the list as Excel" button in the "Premises" menu exports
the current list in exactly this format, so it doubles as a template: download,
edit, send back. CSV with the same columns is accepted too (see
`data/premises.example.csv`).

A "wide" sheet is accepted as well: house titles ("Дом 2а", "Дом 2б", ...) in
the first row, each over a pair of columns "premise, area". There a numeric
premise becomes an apartment ("кв. N") and a name starting with "НП" is stored
as non-residential. A premise without an area (or the reverse) is an error.

Either send the file to the bot, or import it from the host:

```bash
cp my-premises.xlsx data/premises.xlsx
docker compose run --rm bot python -m bot.import_areas data/premises.xlsx
```

The import is an upsert by (house, name): premises missing from the file are
left untouched. Houses are never created by an import: a row for a house that
is not in the registry rejects the whole file.

## Briquette stock

Accountants and admins record deliveries in the "Stock" menu: tonnes and the
price per tonne. Every role can open the same menu and see, as a plain
message, what is left grouped by price and the average price of a tonne on
stock.

- Nothing is stored as a running balance: the stock is computed from the
  deliveries and the loads recorded by stokers, so a corrected or deleted load
  is reflected at once and the figures cannot drift apart.
- Loads consume the stock first-in-first-out (oldest delivery first). Only
  loads made since the first delivery was entered count.
- If more was burnt than was ever entered (bookkeeping lags behind), the
  balance is shown as negative and the next delivery covers it first.
- The journal of deliveries shows who entered what and when. A wrong entry is
  cancelled, not erased: it stays in the journal, struck through, and no
  longer counts.

## Monthly report

Text summary plus an Excel workbook with two sheets:

- summary: tonnes burnt at each price with the total cost, then per boiler —
  kg and its share of the cost;
- by day: one row per load with its real local time, one coloured column per
  boiler, a blank line between days and a totals row with live `SUM` formulas.
  Days without loads are left out.

## Stoking schedule

Stokers and admins agree on who tends the boilers at 00:00, 06:00, 12:00 and
18:00 ("Schedule" in the main menu). The next 8 slots are shown as buttons, one
column per boiler; boilers tended in one go share a column (Management →
Boilers → a boiler → "Tended together with").

- A tap on a free slot books it; a slot can also be booked for every day.
- Somebody else's slot can be taken over after a confirmation; the previous
  stoker gets a message. Taking or releasing one day of a daily booking leaves
  the other days alone.
- 15 minutes before a slot nobody has taken, all stokers and admins get a
  warning with a button to take it (`bot/alerts.py`). An admin switches the
  warnings on and off per column and hour in "Management" → "Alerts"; 06:00 is
  off by default, so that nobody is woken up.

The schedule is an agreement only: loads can be entered by anyone at any time.

## Fuel cost

The monthly report prices the fuel by the stock deliveries it was taken from:
loads, in chronological order, consume deliveries first-in-first-out (a load
may straddle two deliveries). The report starts with how many tonnes were
burnt at which price; loads that no delivery covers — made before the stock
was tracked, or beyond everything delivered — are listed "without a price"
until a delivery arrives.

All boilers draw from one store, so the total cost is shared between them in
proportion to the kilograms burnt: every boiler pays the same average price,
whichever delivery its loads happened to fall on. Splitting the cost between
premises (debts) is deliberately not part of the bot.

## Updating a server deployment

On the server the project folder is a git checkout with its own `.env`:

```bash
/path/to/boiler-metering-bot/deploy/update.sh
```

The script refuses to run with local changes, dumps the database to
`~/backups` (the 14 newest dumps are kept; `BACKUP_DIR`, `BACKUP_KEEP`
override), does `git pull --ff-only`, rebuilds and restarts the stack and
waits until the bot reports healthy. Schema upgrades are applied by the bot on
start-up.

### Health check and restarts

Both containers have `restart: unless-stopped`, so a crashed process is
started again. The bot also has a health check: while it runs, it probes the
database and the Telegram API every 30 seconds and rewrites a heartbeat file
after each success (`bot/health.py`). The container is healthy while a recent
"ready" beat exists. If there has been no beat for 3 minutes (the bot hangs,
or has lost the database or Telegram for that long), the check kills the bot
process, the container exits and Docker starts it again — Docker alone never
restarts a container just for being unhealthy. `docker compose ps` shows the
state.

## Tests

```bash
docker compose -f docker-compose.test.yml run --rm tests
docker compose -f docker-compose.test.yml down -v
```

The suite runs unit tests and end-to-end flows through the real dispatcher
against a throwaway PostgreSQL with a fake Telegram transport.

## Project layout

```
bot/            application code (handlers, services, models)
bot/texts.py    all user-facing strings (the only localized module)
data/           premises tables for the CLI import (CSV is git-ignored except the example)
deploy/         server update script
tests/          unit and flow tests
```
