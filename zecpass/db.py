"""Clubs (private chats), access plans, invoices and memberships in SQLite.

Privacy by design: we never store names, usernames or wallet addresses.
A membership is only (club, telegram user id, expiry). The payment itself is a
shielded Zcash transaction that only the club's viewing key can see.
"""
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS clubs (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id     INTEGER NOT NULL UNIQUE,      -- the private group / channel
  title       TEXT NOT NULL,
  owner_id    INTEGER NOT NULL,             -- Telegram user who added the bot
  created_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  club_id     INTEGER NOT NULL,
  title       TEXT NOT NULL,
  price       TEXT NOT NULL,                -- decimal as text
  currency    TEXT NOT NULL,                -- ZEC | KZT | USD
  seconds     INTEGER NOT NULL,             -- access length
  active      INTEGER NOT NULL DEFAULT 1,
  created_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  plan_id     INTEGER NOT NULL,
  buyer_id    INTEGER NOT NULL,
  amount_zat  INTEGER NOT NULL,
  fiat_amount TEXT,
  fiat_cur    TEXT,
  status      TEXT NOT NULL DEFAULT 'pending',   -- pending | paid | underpaid
  paid_zat    INTEGER,
  txid        TEXT,
  created_at  INTEGER NOT NULL,
  paid_at     INTEGER
);
CREATE TABLE IF NOT EXISTS members (
  club_id     INTEGER NOT NULL,
  buyer_id    INTEGER NOT NULL,
  expires_at  INTEGER NOT NULL,
  invite_link TEXT,                         -- personal join-request link (only this user is approved)
  joined      INTEGER NOT NULL DEFAULT 0,
  reminded    INTEGER NOT NULL DEFAULT 0,
  removed     INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (club_id, buyer_id)
);
CREATE TABLE IF NOT EXISTS seen_outputs (key TEXT PRIMARY KEY);
"""


class DB:
    def __init__(self, path: str):
        self.c = sqlite3.connect(path, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)
        if self.c.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 0:
            self.c.execute("INSERT OR IGNORE INTO sqlite_sequence(name, seq) VALUES ('invoices', 2000)")
        self.c.commit()

    # ---- clubs
    def add_club(self, chat_id: int, title: str, owner_id: int) -> int:
        row = self.club_by_chat(chat_id)
        if row:
            self.c.execute("UPDATE clubs SET title=?, owner_id=? WHERE id=?", (title, owner_id, row["id"]))
            self.c.commit()
            return row["id"]
        cur = self.c.execute("INSERT INTO clubs(chat_id, title, owner_id, created_at) VALUES (?,?,?,?)",
                             (chat_id, title, owner_id, int(time.time())))
        self.c.commit()
        return cur.lastrowid

    def club(self, club_id: int):
        return self.c.execute("SELECT * FROM clubs WHERE id=?", (club_id,)).fetchone()

    def club_by_chat(self, chat_id: int):
        return self.c.execute("SELECT * FROM clubs WHERE chat_id=?", (chat_id,)).fetchone()

    def clubs_of(self, owner_id: int):
        return self.c.execute("SELECT * FROM clubs WHERE owner_id=? ORDER BY id DESC", (owner_id,)).fetchall()

    def remove_club(self, chat_id: int):
        self.c.execute("DELETE FROM clubs WHERE chat_id=?", (chat_id,))
        self.c.commit()

    # ---- plans
    def add_plan(self, club_id: int, title: str, price, currency: str, seconds: int) -> int:
        cur = self.c.execute("INSERT INTO plans(club_id, title, price, currency, seconds, created_at) VALUES (?,?,?,?,?,?)",
                             (club_id, title, str(price), currency, int(seconds), int(time.time())))
        self.c.commit()
        return cur.lastrowid

    def plan(self, plan_id: int):
        return self.c.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()

    # ---- invoices
    def create_invoice(self, plan_id: int, buyer_id: int, amount_zat: int, fiat_amount=None, fiat_cur=None) -> int:
        cur = self.c.execute(
            "INSERT INTO invoices(plan_id, buyer_id, amount_zat, fiat_amount, fiat_cur, created_at) VALUES (?,?,?,?,?,?)",
            (plan_id, buyer_id, amount_zat, None if fiat_amount is None else str(fiat_amount), fiat_cur, int(time.time())))
        self.c.commit()
        return cur.lastrowid

    def invoice(self, inv_id: int):
        return self.c.execute("SELECT * FROM invoices WHERE id=?", (inv_id,)).fetchone()

    def mark(self, inv_id: int, status: str, paid_zat: int, txid: str):
        self.c.execute("UPDATE invoices SET status=?, paid_zat=?, txid=?, paid_at=? WHERE id=?",
                       (status, paid_zat, txid, int(time.time()), inv_id))
        self.c.commit()

    def pending(self):
        return self.c.execute("SELECT * FROM invoices WHERE status='pending'").fetchall()

    def club_stats(self, club_id: int, now: int | None = None):
        now = now or int(time.time())
        active = self.c.execute("SELECT COUNT(*) FROM members WHERE club_id=? AND expires_at>? AND removed=0",
                                (club_id, now)).fetchone()[0]
        paid = self.c.execute(
            "SELECT COUNT(*), COALESCE(SUM(i.paid_zat),0) FROM invoices i JOIN plans p ON p.id=i.plan_id "
            "WHERE p.club_id=? AND i.status='paid'", (club_id,)).fetchone()
        return {"active": active, "payments": paid[0], "revenue_zat": paid[1]}

    # ---- memberships
    def member(self, club_id: int, buyer_id: int):
        return self.c.execute("SELECT * FROM members WHERE club_id=? AND buyer_id=?", (club_id, buyer_id)).fetchone()

    def extend(self, club_id: int, buyer_id: int, seconds: int, now: int | None = None) -> int:
        """Grant or extend access. Renewing early adds time on top of what is left. Returns new expiry."""
        now = now or int(time.time())
        m = self.member(club_id, buyer_id)
        base = m["expires_at"] if m and m["expires_at"] > now and not m["removed"] else now
        exp = base + int(seconds)
        if m:
            self.c.execute("UPDATE members SET expires_at=?, reminded=0, removed=0 WHERE club_id=? AND buyer_id=?",
                           (exp, club_id, buyer_id))
        else:
            self.c.execute("INSERT INTO members(club_id, buyer_id, expires_at) VALUES (?,?,?)", (club_id, buyer_id, exp))
        self.c.commit()
        return exp

    def set_link(self, club_id: int, buyer_id: int, link: str):
        self.c.execute("UPDATE members SET invite_link=? WHERE club_id=? AND buyer_id=?", (link, club_id, buyer_id))
        self.c.commit()

    def member_by_link(self, link: str):
        return self.c.execute("SELECT * FROM members WHERE invite_link=?", (link,)).fetchone()

    def set_joined(self, club_id: int, buyer_id: int):
        self.c.execute("UPDATE members SET joined=1 WHERE club_id=? AND buyer_id=?", (club_id, buyer_id))
        self.c.commit()

    def expiring(self, within: int, now: int | None = None):
        now = now or int(time.time())
        return self.c.execute("SELECT * FROM members WHERE removed=0 AND reminded=0 AND expires_at>? AND expires_at<=?",
                              (now, now + within)).fetchall()

    def set_reminded(self, club_id: int, buyer_id: int):
        self.c.execute("UPDATE members SET reminded=1 WHERE club_id=? AND buyer_id=?", (club_id, buyer_id))
        self.c.commit()

    def expired(self, now: int | None = None):
        now = now or int(time.time())
        return self.c.execute("SELECT * FROM members WHERE removed=0 AND expires_at<=?", (now,)).fetchall()

    def set_removed(self, club_id: int, buyer_id: int):
        self.c.execute("UPDATE members SET removed=1, joined=0, invite_link=NULL WHERE club_id=? AND buyer_id=?",
                       (club_id, buyer_id))
        self.c.commit()

    def memberships_of(self, buyer_id: int):
        return self.c.execute("SELECT m.*, c.title FROM members m JOIN clubs c ON c.id=m.club_id "
                              "WHERE m.buyer_id=? ORDER BY m.expires_at DESC", (buyer_id,)).fetchall()

    # ---- watcher bookkeeping
    def seen(self, key: str) -> bool:
        return self.c.execute("SELECT 1 FROM seen_outputs WHERE key=?", (key,)).fetchone() is not None

    def mark_seen(self, key: str):
        self.c.execute("INSERT OR IGNORE INTO seen_outputs(key) VALUES (?)", (key,))
        self.c.commit()
