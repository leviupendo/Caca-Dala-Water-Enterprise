from datetime import date, datetime, time, timedelta, timezone

# Kenya has no daylight saving, so a fixed +3 offset is always correct.
EAT = timezone(timedelta(hours=3))


def utcnow() -> datetime:
    """Naive UTC now. All timestamps in the database are naive UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_eat(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc).astimezone(EAT)


def eat_today() -> date:
    return datetime.now(EAT).date()


def eat_day_bounds(day: date) -> tuple[datetime, datetime]:
    """Start (inclusive) and end (exclusive) of an EAT calendar day as naive UTC."""
    start_eat = datetime.combine(day, time.min, tzinfo=EAT)
    start = start_eat.astimezone(timezone.utc).replace(tzinfo=None)
    return start, start + timedelta(days=1)
