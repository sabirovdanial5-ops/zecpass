"""Watches the merchant's shielded address with a VIEWING KEY only.

It runs `zcash-devtool` (a view-only wallet created from the UFVK with `init-fvk`)
to sync with a lightwalletd server, then reads received outputs + memos from the
wallet's SQLite database. No spending key ever touches this server.
"""
import logging
import re
import sqlite3
import subprocess
from dataclasses import dataclass

from .zip321 import decode_memo

log = logging.getLogger("zecpass.watcher")
ORDER_RE = re.compile(r"ZecPass\s*#(\d+)", re.I)


@dataclass
class Received:
    key: str        # unique id of this output (txid:pool:index)
    txid: str
    value_zat: int
    memo: str

    @property
    def order_id(self):
        m = ORDER_RE.search(self.memo or "")
        return int(m.group(1)) if m else None


# views of zcash_client_sqlite that list outputs with value + memo, in order of preference
CANDIDATE_VIEWS = ["v_tx_outputs", "v_received_outputs", "v_received_notes"]


def _columns(conn, name):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({name})")]


def read_received(db_path: str):
    """Return incoming, non-change outputs that carry a memo."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        for view in CANDIDATE_VIEWS:
            cols = _columns(conn, view)
            if not cols or "value" not in cols or "memo" not in cols:
                continue
            idx_col = next((c for c in ("output_index", "output_idx", "action_index") if c in cols), None)
            pool_col = next((c for c in ("output_pool", "pool") if c in cols), None)
            txcol = "txid" if "txid" in cols else None
            sel = [f"hex({txcol})" if txcol else "''", "value", "memo",
                   idx_col or "0", pool_col or "0"]
            where = []
            if "is_change" in cols:
                where.append("is_change = 0")
            if "to_account_uuid" in cols:
                where.append("to_account_uuid IS NOT NULL")
            elif "to_account_id" in cols:
                where.append("to_account_id IS NOT NULL")
            sql = f"SELECT {', '.join(sel)} FROM {view}" + (" WHERE " + " AND ".join(where) if where else "")
            out = []
            for txid, value, memo, idx, pool in conn.execute(sql):
                text = decode_memo(memo)
                if not text:
                    continue
                # zcash_client_sqlite stores txids in internal byte order; explorers show them reversed
                txid = bytes.fromhex(txid)[::-1].hex() if txid else ""
                out.append(Received(key=f"{txid}:{pool}:{idx}", txid=txid,
                                    value_zat=int(value), memo=text))
            return out
        raise RuntimeError(f"no usable view with value+memo in {db_path}")
    finally:
        conn.close()


def sync(devtool: str, wallet_dir: str, extra_args: list[str], timeout: int = 240) -> bool:
    cmd = [devtool, "wallet", "-w", wallet_dir, "sync", *extra_args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("sync failed: %s", e)
        return False
    if r.returncode != 0:
        log.warning("sync exit %s: %s", r.returncode, (r.stderr or r.stdout)[-400:])
        return False
    # `sync` scans compact blocks, which carry no memos. `enhance` downloads the full
    # transactions the wallet is waiting on, so memos ("ZecPass #id") become readable.
    enh = [devtool, "wallet", "-w", wallet_dir, "enhance", *extra_args]
    try:
        e = subprocess.run(enh, capture_output=True, text=True, timeout=timeout)
        if e.returncode != 0:
            log.warning("enhance exit %s: %s", e.returncode, (e.stderr or e.stdout)[-400:])
    except (OSError, subprocess.TimeoutExpired) as ex:
        log.warning("enhance failed: %s", ex)
    return True


def match(invoice_amount_zat: int, paid_zat: int) -> str:
    return "paid" if paid_zat >= invoice_amount_zat else "underpaid"
