"""ZecPass — private, paid access to Telegram groups and channels with Zcash.

Owner:  adds the bot as admin to a private group/channel  ->  /plan 2000 KZT 30d VIP Club
        -> gets a "Join with ZEC" card to post anywhere.
Member: taps Join -> ZIP-321 invoice + QR (order number in the encrypted memo) -> pays from any Zcash wallet.
Bot:    sees the shielded payment with a VIEWING KEY only -> sends a personal join link that works
        only for the payer's Telegram account -> removes the member when access expires (with a reminder first).

Nobody learns which wallet paid, how much, or who is subscribed: not the public, not the chain, not the bot's logs.
"""
import asyncio
import io
import logging
import os
import shlex
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html import escape

import qrcode
from dotenv import load_dotenv
from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus, ParseMode
from telegram.error import TelegramError
from telegram.ext import (Application, ChatJoinRequestHandler, ChatMemberHandler, CommandHandler,
                          ContextTypes)

from . import watcher
from .db import DB
from .plans import human_duration, parse_plan
from .pricing import fiat_label, to_zat
from .zip321 import memo_for, payment_uri, zat_to_zec

load_dotenv()
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
log = logging.getLogger("zecpass")
logging.getLogger("httpx").setLevel(logging.WARNING)       # don't print the bot token in request URLs
logging.getLogger("apscheduler").setLevel(logging.WARNING)

TOKEN = os.environ["BOT_TOKEN"]
ADDRESS = os.environ["MERCHANT_ADDRESS"]                 # club's unified (utest1… / u1…) address
DEVTOOL = os.getenv("DEVTOOL_PATH", "zcash-devtool")
WALLET_DIR = os.getenv("WALLET_DIR", "./watch-wallet")
WALLET_DB = os.getenv("WALLET_DB", os.path.join(WALLET_DIR, "data.sqlite"))
SYNC_ARGS = shlex.split(os.getenv("SYNC_ARGS", ""))
POLL = int(os.getenv("POLL_SECONDS", "30"))
NETWORK = os.getenv("NETWORK", "testnet")
DEMO = os.getenv("DEMO_MODE", "0") == "1"
INVOICE_TTL = int(os.getenv("INVOICE_TTL_HOURS", "24")) * 3600
LINK_TTL = int(os.getenv("JOIN_LINK_HOURS", "24")) * 3600
UNIT = "TAZ" if NETWORK == "testnet" else "ZEC"

db = DB(os.getenv("DB_PATH", "zecpass.sqlite"))


# ---------------- helpers ----------------
def qr_png(data: str) -> io.BytesIO:
    img = qrcode.make(data, box_size=8, border=3, error_correction=qrcode.constants.ERROR_CORRECT_M)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def price_text(price, cur) -> str:
    return fiat_label(Decimal(price), cur) if cur != "ZEC" else f"{Decimal(price).normalize()} {UNIT}"


def when(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%d %b %Y, %H:%M")


def join_url(bot_username: str, plan_id: int) -> str:
    return f"https://t.me/{bot_username}?start=join_{plan_id}"


def card_text(club, plan) -> str:
    return (f"🔐 <b>{escape(plan['title'])}</b>\n"
            f"{escape(price_text(plan['price'], plan['currency']))} · {human_duration(plan['seconds'])} of access\n\n"
            f"Pay privately with Zcash and get into <b>{escape(club['title'])}</b>.\n"
            f"<i>No card, no name, no phone. Nobody sees who joined or what they paid.</i>")


def card_kb(bot_username: str, plan_id: int):
    return InlineKeyboardMarkup([[InlineKeyboardButton("💎 Join with ZEC", url=join_url(bot_username, plan_id))]])


# ---------------- owner side ----------------
async def bot_added(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """The bot was added to / removed from a chat or its rights changed."""
    cm = update.my_chat_member
    chat, by = cm.chat, cm.from_user
    new = cm.new_chat_member
    if chat.type == "private":
        return
    if new.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED):
        db.remove_club(chat.id)
        log.info("removed from chat %s", chat.id)
        return
    if new.status != ChatMemberStatus.ADMINISTRATOR:
        try:
            await ctx.bot.send_message(by.id, f"⚠️ Make me an <b>admin</b> of «{escape(chat.title or '')}» "
                                              "with “Invite users” and “Ban users” rights.", parse_mode=ParseMode.HTML)
        except TelegramError:
            pass
        return
    missing = [n for n, ok in (("Invite users via link", getattr(new, "can_invite_users", False)),
                                ("Ban users", getattr(new, "can_restrict_members", False))) if not ok]
    club_id = db.add_club(chat.id, chat.title or "Private club", by.id)
    log.info("club #%s connected: chat %s by owner %s", club_id, chat.id, by.id)
    text = (f"✅ <b>{escape(chat.title or '')}</b> is connected to ZecPass.\n\n"
            f"Now create an access plan, for example:\n"
            f"<code>/plan 2000 KZT 30d VIP access</code>\n"
            f"<code>/plan 0.01 7d Weekly pass</code> (price in {UNIT})")
    if missing:
        text += "\n\n⚠️ I still need these admin rights: " + ", ".join(missing)
    try:
        await ctx.bot.send_message(by.id, text, parse_mode=ParseMode.HTML)
    except TelegramError:
        log.info("owner %s hasn't started the bot yet; can't DM", by.id)


def owner_club(update: Update):
    clubs = db.clubs_of(update.effective_user.id)
    return clubs[0] if clubs else None


async def plan_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    club = owner_club(update)
    if not club:
        await update.message.reply_text("First add me as an admin to your private group or channel, "
                                        "then come back and create a plan.")
        return
    try:
        amount, cur, secs, title = parse_plan(ctx.args)
    except ValueError:
        await update.message.reply_text("Usage: /plan <price> [KZT|USD] <duration> <title>\n"
                                        "Examples:\n/plan 2000 KZT 30d VIP access\n/plan 0.01 7d Weekly pass\n"
                                        "Duration: 30d, 12h, 2w (10m for a quick demo)")
        return
    plan_id = db.add_plan(club["id"], title, amount, cur, secs)
    plan = db.plan(plan_id)
    await update.message.reply_text(card_text(club, plan), parse_mode=ParseMode.HTML,
                                    reply_markup=card_kb(ctx.bot.username, plan_id))
    await update.message.reply_text(
        "☝️ Post or forward this card anywhere: your public channel, Instagram bio, a chat.\n"
        f"Direct link: {join_url(ctx.bot.username, plan_id)}\n\n"
        "Every member gets a personal invoice and a join link that works only for them.")


async def clubs_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    clubs = db.clubs_of(update.effective_user.id)
    if not clubs:
        await update.message.reply_text("No clubs yet. Add me as an admin to a private group or channel.")
        return
    lines = []
    for c in clubs:
        s = db.club_stats(c["id"])
        lines.append(f"🔐 <b>{escape(c['title'])}</b>\n"
                     f"   active members: <b>{s['active']}</b> · payments: {s['payments']} · "
                     f"revenue: {zat_to_zec(s['revenue_zat'])} {UNIT}")
    await update.message.reply_text(
        "\n".join(lines) + "\n\n<i>You see totals only. Which wallet paid stays private, even from you.</i>",
        parse_mode=ParseMode.HTML)


# ---------------- member side ----------------
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    arg = ctx.args[0] if ctx.args else ""
    if arg.startswith("join_") and arg[5:].isdigit():
        await join(update, ctx, int(arg[5:]))
        return
    await update.message.reply_text(
        "👋 I'm ZecPass — paid access to private Telegram groups and channels, paid privately in Zcash.\n\n"
        "For club owners:\n"
        "1. Add me as an admin to your private group/channel (rights: Invite users, Ban users).\n"
        "2. /plan 2000 KZT 30d VIP access — I'll give you a “Join with ZEC” card.\n"
        "3. /clubs — members and revenue (totals only).\n\n"
        "For members:\n"
        "• Tap “Join with ZEC” on a card, pay the invoice, get your personal join link.\n"
        "• /status — your memberships and expiry dates.\n\n"
        "/help — how privacy works")


async def help_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "How ZecPass keeps it private:\n"
        "• You pay to a shielded Zcash address. Amount, sender and memo are encrypted on-chain.\n"
        "• The order number rides in the encrypted memo, so no account or email is needed.\n"
        "• I watch payments with a VIEWING key only: I can see that the club was paid, I can never move money.\n"
        "• Your join link works only for your Telegram account. A forwarded link is useless: I approve only the payer.\n"
        "• I never store names, usernames or wallet addresses. Owners see totals, not who paid.\n"
        "• When access ends I remind you a day before, then remove you. Renew any time with the same card.")


async def join(update: Update, ctx: ContextTypes.DEFAULT_TYPE, plan_id: int):
    plan = db.plan(plan_id)
    club = db.club(plan["club_id"]) if plan else None
    if not plan or not plan["active"] or not club:
        await update.message.reply_text("This club or plan no longer exists.")
        return
    try:
        amount_zat, _ = await to_zat(Decimal(plan["price"]), plan["currency"])
    except Exception as e:
        log.warning("rate: %s", e)
        await update.message.reply_text("Couldn't get the ZEC exchange rate right now. Please try again in a minute.")
        return
    buyer = update.effective_user.id
    fiat = plan["currency"] != "ZEC"
    inv_id = db.create_invoice(plan_id, buyer, amount_zat,
                               Decimal(plan["price"]) if fiat else None, plan["currency"] if fiat else None)
    uri = payment_uri(ADDRESS, amount_zat, memo_for(inv_id), f"{club['title']}: {plan['title']} #{inv_id}")
    m = db.member(club["id"], buyer)
    renew = m and not m["removed"] and m["expires_at"] > time.time()
    price = f"<b>{zat_to_zec(amount_zat)} {UNIT}</b>"
    if fiat:
        price = f"<b>{escape(price_text(plan['price'], plan['currency']))}</b> ≈ {price}"
    await update.message.reply_photo(
        qr_png(uri),
        caption=(f"🧾 <b>{'Renewal' if renew else 'Access'} #{inv_id}</b> · {escape(club['title'])}\n"
                 f"{escape(plan['title'])} · {human_duration(plan['seconds'])} · {price}\n\n"
                 f"Scan with any Zcash wallet. The memo <code>{memo_for(inv_id)}</code> is encrypted on-chain.\n\n"
                 f"<code>{escape(uri)}</code>"),
        parse_mode=ParseMode.HTML)
    await update.message.reply_text("I'll send your personal join link here as soon as the payment arrives. 👀"
                                    if not renew else
                                    f"Your access now ends {when(m['expires_at'])}. "
                                    f"After payment I'll add {human_duration(plan['seconds'])} on top.")
    log.info("invoice #%s plan %s (%s zat)", inv_id, plan_id, amount_zat)


async def status_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    rows = db.memberships_of(update.effective_user.id)
    if not rows:
        await update.message.reply_text("You have no memberships yet.")
        return
    now = time.time()
    lines = [f"{'🟢' if r['expires_at'] > now and not r['removed'] else '⚪️'} {escape(r['title'])} — "
             f"{'until' if r['expires_at'] > now and not r['removed'] else 'ended'} {when(r['expires_at'])}" for r in rows]
    await update.message.reply_text("\n".join(lines))


async def join_request(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Approve a join request only if it comes from the account that paid for this link."""
    req = update.chat_join_request
    link = req.invite_link.invite_link if req.invite_link else None
    m = db.member_by_link(link) if link else None
    club = db.club_by_chat(req.chat.id)
    ok = (m is not None and club is not None and m["club_id"] == club["id"]
          and m["buyer_id"] == req.from_user.id and m["expires_at"] > time.time() and not m["removed"])
    if ok:
        await req.approve()
        db.set_joined(m["club_id"], m["buyer_id"])
        log.info("approved join to club %s", club["id"])
        try:
            await ctx.bot.send_message(req.from_user.id, f"🎉 You're in <b>{escape(club['title'])}</b>. "
                                                         f"Access until {when(m['expires_at'])}.",
                                       parse_mode=ParseMode.HTML)
        except TelegramError:
            pass
    else:
        await req.decline()
        log.info("declined join request to chat %s (not the payer / no valid pass)", req.chat.id)
        try:
            await ctx.bot.send_message(req.from_user.id,
                                       "🚫 This join link belongs to someone else's paid pass. "
                                       "Get your own with the club's “Join with ZEC” card.")
        except TelegramError:
            pass


# ---------------- payments ----------------
async def grant(app: Application, inv):
    plan = db.plan(inv["plan_id"])
    club = db.club(plan["club_id"])
    buyer = inv["buyer_id"]
    exp = db.extend(club["id"], buyer, plan["seconds"])
    m = db.member(club["id"], buyer)
    in_chat = False
    try:
        cm = await app.bot.get_chat_member(club["chat_id"], buyer)
        in_chat = cm.status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR,
                                ChatMemberStatus.OWNER, ChatMemberStatus.RESTRICTED)
    except TelegramError:
        pass
    if in_chat:
        db.set_joined(club["id"], buyer)
        await app.bot.send_message(buyer, f"✅ Payment received. Your access to <b>{escape(club['title'])}</b> "
                                          f"is extended until {when(exp)}.", parse_mode=ParseMode.HTML)
        return
    if m["invite_link"]:          # an unused personal link from an earlier payment: revoke it, issue a fresh one
        try:
            await app.bot.revoke_chat_invite_link(club["chat_id"], m["invite_link"])
        except TelegramError:
            pass
    link = await app.bot.create_chat_invite_link(
        club["chat_id"], name=f"ZecPass #{inv['id']}", creates_join_request=True,
        expire_date=datetime.now(timezone.utc) + timedelta(seconds=min(LINK_TTL, exp - int(time.time()))))
    db.set_link(club["id"], buyer, link.invite_link)
    await app.bot.send_message(
        buyer,
        f"✅ <b>Payment received</b> — welcome to <b>{escape(club['title'])}</b>!\n"
        f"Access until {when(exp)}.\n\n"
        f"Tap the button and press “Request to join”. I approve only you: the link is useless to anyone else.",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔓 Enter the club", url=link.invite_link)]]))


async def settle(app: Application, inv, paid_zat: int, txid: str):
    status = watcher.match(inv["amount_zat"], paid_zat)
    db.mark(inv["id"], status, paid_zat, txid)
    plan = db.plan(inv["plan_id"])
    club = db.club(plan["club_id"])
    log.info("invoice #%s -> %s (%s zat)", inv["id"], status, paid_zat)
    if status == "paid":
        await grant(app, inv)
        try:
            s = db.club_stats(club["id"])
            await app.bot.send_message(club["owner_id"],
                                       f"💎 New payment in <b>{escape(club['title'])}</b> · "
                                       f"+{zat_to_zec(paid_zat)} {UNIT}\nActive members: {s['active']}",
                                       parse_mode=ParseMode.HTML)
        except TelegramError:
            pass
    else:
        await app.bot.send_message(inv["buyer_id"],
                                   f"⚠️ Invoice #{inv['id']}: received {zat_to_zec(paid_zat)} {UNIT}, "
                                   f"less than {zat_to_zec(inv['amount_zat'])} {UNIT}. Please contact the club owner.")


async def poll(ctx: ContextTypes.DEFAULT_TYPE):
    pend = [i for i in db.pending() if time.time() - i["created_at"] < INVOICE_TTL]
    if not pend:
        return
    ok = await asyncio.to_thread(watcher.sync, DEVTOOL, WALLET_DIR, SYNC_ARGS)
    if not ok or not os.path.exists(WALLET_DB):
        return
    try:
        received = await asyncio.to_thread(watcher.read_received, WALLET_DB)
    except Exception as e:
        log.warning("read_received: %s", e)
        return
    for r in received:
        if db.seen(r.key):
            continue
        db.mark_seen(r.key)
        if r.order_id is None:
            continue
        inv = db.invoice(r.order_id)
        if not inv or inv["status"] != "pending":
            continue
        try:
            await settle(ctx.application, inv, r.value_zat, r.txid)
        except TelegramError as e:
            log.warning("settle #%s: %s", inv["id"], e)


async def expiry(ctx: ContextTypes.DEFAULT_TYPE):
    """Remind a day before (or at 20% left for short demo plans), then remove expired members."""
    bot = ctx.bot
    for m in db.expiring(within=86400):
        left = m["expires_at"] - time.time()
        club = db.club(m["club_id"])
        if not club:
            continue
        plan_len = 86400 * 7
        last = db.c.execute("SELECT p.seconds, p.id FROM invoices i JOIN plans p ON p.id=i.plan_id "
                            "WHERE i.buyer_id=? AND p.club_id=? AND i.status='paid' ORDER BY i.id DESC LIMIT 1",
                            (m["buyer_id"], m["club_id"])).fetchone()
        if last:
            plan_len = last["seconds"]
        if left > max(60, min(86400, plan_len * 0.2)):
            continue
        db.set_reminded(m["club_id"], m["buyer_id"])
        kb = card_kb(bot.username, last["id"]) if last else None
        try:
            await bot.send_message(m["buyer_id"], f"⏰ Your access to <b>{escape(club['title'])}</b> ends "
                                                  f"{when(m['expires_at'])}. Renew to stay in.",
                                   parse_mode=ParseMode.HTML, reply_markup=kb)
        except TelegramError:
            pass
    for m in db.expired():
        club = db.club(m["club_id"])
        db.set_removed(m["club_id"], m["buyer_id"])
        if not club:
            continue
        try:
            if m["invite_link"]:
                await bot.revoke_chat_invite_link(club["chat_id"], m["invite_link"])
        except TelegramError:
            pass
        try:
            await bot.ban_chat_member(club["chat_id"], m["buyer_id"])
            await bot.unban_chat_member(club["chat_id"], m["buyer_id"], only_if_banned=True)  # removed, can rejoin later
        except TelegramError as e:
            log.warning("remove member from %s: %s", club["chat_id"], e)
        log.info("access ended: club %s", club["id"])
        try:
            await bot.send_message(m["buyer_id"], f"⌛️ Your access to <b>{escape(club['title'])}</b> has ended. "
                                                  "You can come back any time with the club's “Join with ZEC” card.",
                                   parse_mode=ParseMode.HTML)
        except TelegramError:
            pass


async def simulate(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """DEMO_MODE=1 only: pretend invoice <id> was paid (UI testing without the chain)."""
    if not DEMO or not ctx.args or not ctx.args[0].isdigit():
        return
    inv = db.invoice(int(ctx.args[0]))
    if inv and inv["status"] == "pending":
        await settle(ctx.application, inv, inv["amount_zat"], "demo-simulated")


def main():
    async def post_init(app: Application):
        await app.bot.set_my_commands([
            BotCommand("plan", "Owner: create a paid access plan"),
            BotCommand("clubs", "Owner: members and revenue"),
            BotCommand("status", "My memberships"),
            BotCommand("help", "How privacy works"),
        ])

    app = Application.builder().token(TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("plan", plan_cmd))
    app.add_handler(CommandHandler("clubs", clubs_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    if DEMO:
        app.add_handler(CommandHandler("simulate", simulate))
    app.add_handler(ChatMemberHandler(bot_added, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(ChatJoinRequestHandler(join_request))
    app.job_queue.run_repeating(poll, interval=POLL, first=5)
    app.job_queue.run_repeating(expiry, interval=30, first=10)
    log.info("ZecPass bot started (network=%s, demo=%s, poll=%ss)", NETWORK, DEMO, POLL)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
