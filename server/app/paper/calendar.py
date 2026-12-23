"""The EURUSD session calendar: New York 17:00 day boundary, weekend close, listed holidays, IANA time zone.

Candle boundaries equal those of `app.aggregate` (tested), but work one M1 bar at a time."""
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

DAY_TZ, DAY_HOUR = "America/New_York", 17
ZONE = ZoneInfo(DAY_TZ)
MINUTE = 60_000
QUARTER, HOUR = 15 * MINUTE, 60 * MINUTE
FRIDAY, SUNDAY = 4, 6


def tzdata_version() -> str:
    from importlib.metadata import version

    return version("tzdata")


@lru_cache(maxsize=8192)
def _wall(hour_ms: int) -> datetime:
    """New York wall clock of a whole UTC hour (the offset only changes on whole hours)."""
    return datetime.fromtimestamp(hour_ms / 1000, ZONE).replace(tzinfo=None)


def local(t: int) -> datetime:
    return _wall(t - t % HOUR) + timedelta(milliseconds=t % HOUR)


def _utc(wall: datetime) -> int:
    return int(wall.replace(tzinfo=ZONE).astimezone(timezone.utc).timestamp() * 1000)  # fold=0: first occurrence


def session_date(t: int) -> str:
    """The trading day, named after the New York date on which it closes."""
    return (local(t) + timedelta(hours=24 - DAY_HOUR)).date().isoformat()


def is_open(t: int, holidays=()) -> bool:
    wall = local(t)
    day, hour = wall.weekday(), wall.hour
    if day == 5 or (day == FRIDAY and hour >= DAY_HOUR) or (day == SUNDAY and hour < DAY_HOUR):
        return False
    return session_date(t) not in holidays


@lru_cache(maxsize=4096)
def _h4(hour_ms: int):
    wall = _wall(hour_ms)
    start = wall - timedelta(hours=(wall.hour - DAY_HOUR) % 4)
    return _utc(start), _utc(start + timedelta(hours=4))


def bucket(t: int, timeframe: str) -> tuple:
    """(open, end) in UTC ms of the candle that the bar at `t` belongs to."""
    if timeframe == "H4":
        return _h4(t - t % HOUR)
    size = QUARTER if timeframe == "M15" else HOUR
    return t - t % size, t - t % size + size


def missing_minutes(previous: int, current: int, holidays=(), limit: int = 1 << 30) -> int:
    """Open-market minutes between two bars; counting stops just above `limit`."""
    count, t = 0, previous + MINUTE
    while t < current and count <= limit:
        if is_open(t, holidays):
            count += 1
            t += MINUTE
        else:
            t += MINUTE if t % HOUR else HOUR
    return count


def first_open(after: int, before: int, holidays=()):
    """The first open-market minute in (after, before), or None."""
    t = after + MINUTE
    while t < before:
        if is_open(t, holidays):
            return t
        t += MINUTE if t % HOUR else HOUR
    return None


def add_open(t: int, quarters: int, holidays=()) -> int:
    """The moment `quarters` M15 candles of open market after `t` have closed."""
    while quarters > 0:
        if is_open(t, holidays):
            quarters -= 1
        t += QUARTER
    return t


def rollovers(previous: int, current: int, holidays=(), triple_day: int = 2) -> list:
    """[(session date, nights)] for every weekday session that closed in (previous, current]."""
    first = date.fromisoformat(session_date(previous))
    last = date.fromisoformat(session_date(current))
    out = []
    while first < last:
        if first.weekday() <= FRIDAY and first.isoformat() not in holidays:
            out.append((first.isoformat(), 3 if first.weekday() == triple_day else 1))
        first += timedelta(days=1)
    return out
