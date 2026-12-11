"""When the vault hands pieces to couriers (build E46; Figma "08b · Book your courier";
the lead chose the Figma's hours over "open 24/7": D130).

``settings.VAULT_HANDOVER_HOURS`` maps ``mon`` … ``sun`` to ``["10:00", "18:00"]`` (opens,
closes) or ``None`` (closed), in ``settings.VAULT_TIMEZONE`` (Chicago). A pickup must
start at or after opening and before closing. An empty mapping allows any time.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SHORT = {
    "mon": "Mon",
    "tue": "Tue",
    "wed": "Wed",
    "thu": "Thu",
    "fri": "Fri",
    "sat": "Sat",
    "sun": "Sun",
}


@dataclass(frozen=True)
class OpenDay:
    day: date
    opens_at: datetime
    closes_at: datetime


def zone() -> ZoneInfo:
    return ZoneInfo(settings.VAULT_TIMEZONE)


def _clock(text: str) -> time:
    hour, minute = text.split(":")
    return time(int(hour), int(minute))


def schedule() -> dict[str, tuple[time, time] | None]:
    """The hours by day; empty when any time is allowed."""
    raw = settings.VAULT_HANDOVER_HOURS or {}
    found: dict[str, tuple[time, time] | None] = {}
    for day in DAYS:
        if day not in raw:
            continue
        value = raw[day]
        found[day] = (_clock(value[0]), _clock(value[1])) if value else None
    return found


def restricted() -> bool:
    return bool(schedule())


def hours_on(day: date) -> tuple[datetime, datetime] | None:
    """Opening and closing on that day in the vault's timezone, or None when closed."""
    hours = schedule().get(DAYS[day.weekday()])
    if not hours:
        return None
    return (
        datetime.combine(day, hours[0], tzinfo=zone()),
        datetime.combine(day, hours[1], tzinfo=zone()),
    )


def is_open_at(moment: datetime) -> bool:
    if not restricted():
        return True
    local = moment.astimezone(zone())
    hours = hours_on(local.date())
    return hours is not None and hours[0] <= local < hours[1]


def next_open_days(count: int = 5, now: datetime | None = None) -> list[OpenDay]:
    """The next days a courier can collect, starting today if the vault is still open
    (the Figma's day chips: THU 19, FRI 20, SAT 21, MON 23, TUE 24)."""
    now = (now or timezone.now()).astimezone(zone())
    found: list[OpenDay] = []
    day = now.date()
    for _ in range(31):
        hours = (
            hours_on(day)
            if restricted()
            else (
                datetime.combine(day, time(0, 0), tzinfo=zone()),
                datetime.combine(day + timedelta(days=1), time(0, 0), tzinfo=zone()),
            )
        )
        if hours is not None and hours[1] > now:
            found.append(OpenDay(day, hours[0], hours[1]))
            if len(found) == count:
                break
        day += timedelta(days=1)
    return found


def _range(hours: tuple[time, time]) -> str:
    return f"{hours[0]:%H:%M}–{hours[1]:%H:%M}"


def hours_text() -> str:
    """Such as "Mon-Fri 10:00-18:00, Sat 10:00-14:00" (with en dashes; closed days left
    out); empty when any time is allowed."""
    found = schedule()
    if not found:
        return ""
    parts: list[str] = []
    run: list[str] = []
    for day in [*DAYS, None]:
        same = run and day is not None and found.get(day) == found.get(run[0])
        if same:
            run.append(day)  # type: ignore[arg-type]
            continue
        if run and found.get(run[0]):
            names = SHORT[run[0]] if len(run) == 1 else f"{SHORT[run[0]]}–{SHORT[run[-1]]}"
            parts.append(f"{names} {_range(found[run[0]])}")  # type: ignore[arg-type]
        run = [day] if day is not None else []
    return ", ".join(parts)


def outside_hours_message(moment: datetime, now: datetime | None = None) -> str:
    """The Figma's wording: today's closing time if the day is today, else the hours."""
    now = (now or timezone.now()).astimezone(zone())
    local = moment.astimezone(zone())
    if local.date() == now.date():
        hours = hours_on(now.date())
        if hours is not None and now < hours[1]:
            return f"It's {now:%H:%M} now. Today the vault hands over until {hours[1]:%H:%M}."
    return f"The vault hands over {hours_text()}."
