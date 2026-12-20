import os
import tempfile
import unittest
from decimal import Decimal

from zecpass.db import DB
from zecpass.plans import human_duration, parse_duration, parse_plan
from zecpass.watcher import Received
from zecpass.zip321 import decode_memo, memo_for, payment_uri, zec_to_zat

ADDR = "utest1examplexxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"


class Plans(unittest.TestCase):
    def test_parse_plan_fiat(self):
        a, cur, secs, title = parse_plan(["2000", "KZT", "30d", "VIP", "access"])
        self.assertEqual((a, cur, secs, title), (Decimal("2000"), "KZT", 30 * 86400, "VIP access"))

    def test_parse_plan_zec_default_days(self):
        a, cur, secs, title = parse_plan(["0.01", "7", "Weekly"])
        self.assertEqual((a, cur, secs, title), (Decimal("0.01"), "ZEC", 7 * 86400, "Weekly"))

    def test_durations(self):
        self.assertEqual(parse_duration("12h"), 43200)
        self.assertEqual(parse_duration("10m"), 600)
        self.assertEqual(parse_duration("2w"), 14 * 86400)
        for bad in ("0d", "abc", "400d"):
            with self.assertRaises(ValueError):
                parse_duration(bad)
        self.assertEqual(human_duration(30 * 86400), "30 days")
        self.assertEqual(human_duration(600), "10 minutes")
        self.assertEqual(human_duration(604800), "1 week")

    def test_bad_plans(self):
        for args in (["2000", "KZT", "30d"], ["KZT", "30d", "x"], ["2000", "EUR", "30d", "x"], []):
            with self.assertRaises(ValueError):
                parse_plan(args)


class Memo(unittest.TestCase):
    def test_memo_roundtrip(self):
        uri = payment_uri(ADDR, zec_to_zat("0.01"), memo_for(2001))
        self.assertIn("amount=0.01", uri)
        r = Received("k", "tx", 1_000_000, decode_memo(memo_for(2001).encode().ljust(512, b"\x00")))
        self.assertEqual(r.order_id, 2001)
        self.assertIsNone(Received("k", "tx", 1, "ZecPay #5").order_id)   # other app's memo is ignored


class Memberships(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".sqlite")
        os.close(fd)
        self.db = DB(self.path)
        self.club = self.db.add_club(-100123, "VIP", owner_id=7)
        self.plan = self.db.add_plan(self.club, "Month", Decimal("2000"), "KZT", 30 * 86400)

    def tearDown(self):
        os.remove(self.path)

    def test_invoice_numbers_and_stats(self):
        inv = self.db.create_invoice(self.plan, 42, 1_000_000, Decimal("2000"), "KZT")
        self.assertGreater(inv, 2000)
        self.db.mark(inv, "paid", 1_000_000, "tx")
        self.db.extend(self.club, 42, 30 * 86400)
        s = self.db.club_stats(self.club)
        self.assertEqual((s["active"], s["payments"], s["revenue_zat"]), (1, 1, 1_000_000))

    def test_renew_early_adds_time(self):
        e1 = self.db.extend(self.club, 42, 100, now=1000)
        e2 = self.db.extend(self.club, 42, 100, now=1050)
        self.assertEqual((e1, e2), (1100, 1200))

    def test_expiry_flow_and_rejoin(self):
        self.db.extend(self.club, 42, 100, now=1000)
        self.db.set_link(self.club, 42, "https://t.me/+abc")
        self.assertEqual(self.db.member_by_link("https://t.me/+abc")["buyer_id"], 42)
        self.assertEqual(len(self.db.expiring(within=50, now=1060)), 1)
        self.assertEqual(len(self.db.expired(now=1100)), 1)
        self.db.set_removed(self.club, 42)
        self.assertIsNone(self.db.member_by_link("https://t.me/+abc"))     # old link is dead
        self.assertEqual(self.db.expired(now=5000), [])
        self.assertEqual(self.db.extend(self.club, 42, 100, now=5000), 5100)  # comes back: fresh period

    def test_no_personal_data_stored(self):
        cols = set()
        for t in ("clubs", "plans", "invoices", "members"):
            cols |= {r[1] for r in self.db.c.execute(f"PRAGMA table_info({t})")}
        for banned in ("username", "first_name", "phone", "address", "wallet"):
            self.assertNotIn(banned, cols)


if __name__ == "__main__":
    unittest.main()
