"""ZIP-321 payment request URIs and memo helpers."""
import base64
from decimal import Decimal, ROUND_DOWN
from urllib.parse import quote

ZAT_PER_ZEC = 100_000_000


def zec_to_zat(amount) -> int:
    """'0.5' -> 50_000_000. Raises ValueError on bad input."""
    d = Decimal(str(amount).replace(",", "."))
    if d <= 0:
        raise ValueError("amount must be positive")
    if d.as_tuple().exponent < -8:
        raise ValueError("max 8 decimal places")
    return int((d * ZAT_PER_ZEC).to_integral_value(rounding=ROUND_DOWN))


def zat_to_zec(zat: int) -> str:
    s = (Decimal(zat) / ZAT_PER_ZEC).quantize(Decimal("0.00000001"))
    return format(s.normalize(), "f")


def memo_for(order_id: int) -> str:
    return f"ZecPass #{order_id}"


def b64url(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def payment_uri(address: str, amount_zat: int, memo: str, message: str = "") -> str:
    """Build a ZIP-321 URI: zcash:<addr>?amount=..&memo=<base64url>&message=..

    The memo is only valid for shielded / unified addresses (ZIP-321)."""
    if address.startswith(("t1", "t3", "tm", "t2")):
        raise ValueError("memo requires a shielded or unified address")
    q = [f"amount={zat_to_zec(amount_zat)}", f"memo={b64url(memo)}"]
    if message:
        q.append("message=" + quote(message, safe=""))
    return f"zcash:{address}?" + "&".join(q)


def decode_memo(raw) -> str:
    """Decode a 512-byte memo field (bytes, hex string or text) to text, or ''."""
    if raw is None:
        return ""
    if isinstance(raw, str):
        try:
            raw = bytes.fromhex(raw)
        except ValueError:
            return raw.strip("\x00")
    raw = bytes(raw)
    if not raw or raw[0] > 0xF4:  # 0xF5..0xFF = not a text memo (ZIP-302)
        return ""
    return raw.rstrip(b"\x00").decode("utf-8", errors="replace")
