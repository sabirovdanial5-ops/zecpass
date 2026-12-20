"""Prices in ZEC or local fiat (KZT, USD), converted to ZEC at invoice time."""
import os
import re
import time
from decimal import Decimal, ROUND_UP

from .zip321 import ZAT_PER_ZEC, zec_to_zat

FIAT = {"KZT": "₸", "USD": "$"}
_ALIASES = {"KZT": "KZT", "ТГ": "KZT", "ТЕНГЕ": "KZT", "₸": "KZT", "USD": "USD", "$": "USD", "ZEC": "ZEC", "TAZ": "ZEC"}
_NUM_CUR = re.compile(r"^([0-9]+(?:[.,][0-9]+)?)\s*([A-Za-zА-Яа-я₸$]*)$")

_cache: dict[str, tuple[float, Decimal]] = {}
RATE_TTL = 300


def parse_price(args: list[str]):
    """['25000','KZT','sneakers'] / ['25000kzt','sneakers'] / ['0.5','sneakers']
    -> (amount: Decimal, currency: 'ZEC'|'KZT'|'USD', item: str). Raises ValueError."""
    if not args:
        raise ValueError("no price")
    m = _NUM_CUR.match(args[0].strip())
    if not m:
        raise ValueError("bad price")
    amount = Decimal(m.group(1).replace(",", "."))
    if amount <= 0:
        raise ValueError("price must be positive")
    cur_txt, rest = m.group(2), args[1:]
    if not cur_txt and rest and rest[0].upper() in _ALIASES:
        cur_txt, rest = rest[0], rest[1:]
    elif not cur_txt and rest and re.fullmatch(r"[A-Z]{3}", rest[0]):
        raise ValueError(f"unsupported currency {rest[0]}")   # e.g. EUR — don't silently treat as ZEC
    cur = _ALIASES.get(cur_txt.upper(), None) if cur_txt else "ZEC"
    if cur is None:
        raise ValueError(f"unknown currency {cur_txt}")
    item = " ".join(rest).strip()
    if not item:
        raise ValueError("no item")
    return amount, cur, item[:80]


def fiat_label(amount: Decimal, cur: str) -> str:
    if cur == "ZEC":
        return ""
    n = f"{amount:,.0f}" if amount == amount.to_integral() else f"{amount:,.2f}"
    return f"{n.replace(',', ' ')} {FIAT[cur]}"


async def zec_rate(cur: str, fetch=None) -> Decimal:
    """Price of 1 ZEC in `cur`. Uses CoinGecko, cached 5 min; env ZEC_<CUR>_RATE as a fallback."""
    hit = _cache.get(cur)
    if hit and time.time() - hit[0] < RATE_TTL:
        return hit[1]
    try:
        if fetch is None:
            import httpx
            async with httpx.AsyncClient(timeout=8) as c:
                r = await c.get("https://api.coingecko.com/api/v3/simple/price",
                                params={"ids": "zcash", "vs_currencies": cur.lower()})
                r.raise_for_status()
                val = r.json()["zcash"][cur.lower()]
        else:
            val = await fetch(cur)
        rate = Decimal(str(val))
        if rate <= 0:
            raise ValueError("bad rate")
    except Exception:
        env = os.getenv(f"ZEC_{cur}_RATE")
        if not env:
            raise
        rate = Decimal(env)
    _cache[cur] = (time.time(), rate)
    return rate


def fiat_to_zat(amount: Decimal, rate: Decimal) -> int:
    """Convert fiat to zatoshis, rounded UP to 0.00001 ZEC so amounts look clean and never undercharge."""
    zec = (amount / rate).quantize(Decimal("0.00001"), rounding=ROUND_UP)
    return zec_to_zat(zec)


async def to_zat(amount: Decimal, cur: str, fetch=None):
    """-> (amount_zat, rate or None)"""
    if cur == "ZEC":
        return zec_to_zat(amount), None
    rate = await zec_rate(cur, fetch)
    return fiat_to_zat(amount, rate), rate
