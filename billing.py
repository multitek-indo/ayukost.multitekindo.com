"""Calendar rules for simulated electricity. All boundaries use the server's WIB date."""
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone

WIB = timezone(timedelta(hours=7), "WIB")
ROOM_COUNT = 60
CAPACITY_VA = 900


def today():
    return datetime.now(WIB).date()


def monthly(start: date, paid: int) -> date:
    # Recalculate from the original day so Jan 31 → Feb 28 → Mar 31.
    year, month = divmod(start.year * 12 + start.month - 1 + paid, 12)
    return date(year, month + 1, min(start.day, monthrange(year, month + 1)[1]))


def details(room, day: date) -> dict:
    r = dict(room)
    r.update(va=CAPACITY_VA, due=None, cutoff=None, next_due=None, next_cutoff=None,
             state="empty", on=False)
    if not r["start"]:
        return r
    start = date.fromisoformat(r["start"])
    due = monthly(start, r["paid"])
    until = due + timedelta(days=r["grace"])
    upcoming = monthly(start, r["paid"] + 1)
    if day < start:
        state = "planned"
    elif day >= until:
        state = "off"
    elif day >= due:
        state = "grace"
    else:
        state = "active"
    r.update(due=due.isoformat(), cutoff=until.isoformat(), next_due=upcoming.isoformat(),
             next_cutoff=(upcoming + timedelta(days=r["grace"])).isoformat(),
             state=state, on=state in ("active", "grace"))
    return r
