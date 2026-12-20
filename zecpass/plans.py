"""Parsing access plans: `/plan 2000 KZT 30d VIP Club`."""
import re

from .pricing import parse_price

_DUR = re.compile(r"^(\d+)\s*(d|day|days|h|hour|hours|m|min|mins|w|week|weeks|д|дн|дней|ч|мин)?$", re.I)
_UNIT = {"d": 86400, "day": 86400, "days": 86400, "д": 86400, "дн": 86400, "дней": 86400,
         "h": 3600, "hour": 3600, "hours": 3600, "ч": 3600,
         "m": 60, "min": 60, "mins": 60, "мин": 60,
         "w": 604800, "week": 604800, "weeks": 604800}


def parse_duration(tok: str) -> int:
    """'30d' / '30' (days) / '12h' / '10m' / '2w' -> seconds. Raises ValueError."""
    m = _DUR.match(tok.strip())
    if not m:
        raise ValueError("bad duration")
    n = int(m.group(1))
    if n <= 0:
        raise ValueError("duration must be positive")
    unit = (m.group(2) or "d").lower()
    secs = n * _UNIT[unit]
    if secs > 366 * 86400:
        raise ValueError("max 1 year")
    return secs


def parse_plan(args: list[str]):
    """['2000','KZT','30d','VIP','Club'] -> (amount, currency, seconds, title)."""
    amount, cur, rest = parse_price(args)       # rest = "30d VIP Club"
    parts = rest.split()
    secs = parse_duration(parts[0])
    title = " ".join(parts[1:]).strip()
    if not title:
        raise ValueError("no title")
    return amount, cur, secs, title[:60]


def human_duration(secs: int) -> str:
    for unit, n in (("week", 604800), ("day", 86400), ("hour", 3600), ("minute", 60)):
        if secs % n == 0 and secs >= n:
            k = secs // n
            return f"{k} {unit}{'s' if k != 1 else ''}"
    return f"{secs} seconds"
