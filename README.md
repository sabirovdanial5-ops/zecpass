# ZecPass — private, paid access to Telegram groups and channels with Zcash

**Category:** 2 · Identity & Communication (access) · Zcash Build Weekend Astana 2026

## Team
- Danial — team lead, product, bot development (with AI assistance)
- Tamer — Zcash integration: zcash-devtool, testnet wallets, viewing-key watcher
- Ali — GitHub repository, README, submission
- Mia — testing (owner/member flows), English texts, demo video

## Problem
Paid Telegram channels and private chats are everywhere: trading signals, courses, communities, creators.
Today people pay for them by card or bank transfer, so the owner (and the bank) gets the member's real name and phone,
and every subscription leaves a public or bank record of *who* is in *which* community.
With transparent crypto it is even worse: anyone can see the owner's income and every member's wallet.

## Solution
ZecPass is a Telegram bot that sells **access** to a private group or channel for **shielded Zcash**:

1. **Owner** adds `@ZecPass` bot as an admin to a private group/channel → the bot connects it automatically.
2. Owner: `/plan 2000 KZT 30d VIP access` → the bot returns a **“💎 Join with ZEC”** card to post anywhere.
3. **Member** taps Join → gets a personal **ZIP-321 invoice + QR**; the invoice number travels in the **encrypted memo**.
4. Member pays from any Zcash wallet. The bot sees the shielded payment with a **viewing key only**, matches the memo
   and checks the amount.
5. The member gets a **personal join link**. It is a *join-request* link: the bot approves **only the Telegram account
   that paid**, so a forwarded link is useless.
6. When the pass is about to end the member gets a reminder with a renew button; at expiry the bot removes them
   (they can come back any time). Renewing early adds time on top.

## Why Zcash is essential (not decoration)
- **Private payment = private membership.** Sender, amount and memo are encrypted on-chain (shielded pool), so nobody
  can link a member's wallet to the club or see the club's income. On a transparent chain the membership list
  would be public forever.
- **No accounts, no personal data.** The encrypted memo replaces sign-up: the invoice number *is* the identity of the
  payment. ZecPass never asks for a name, phone, email or wallet address.
- **Viewing key = verify without custody.** The bot only holds the club's **UFVK** (view-only wallet). It can prove a
  payment arrived, but can never move funds. The owner keeps the spending key elsewhere.
- **Owner sees totals, not people.** `/clubs` shows active members, number of payments and revenue — not which wallet paid.

## Privacy & security
- Data stored per membership: `(club, Telegram user id, expiry)` only. A unit test checks the schema has no name/phone/
  address/wallet columns.
- Personal join links are bound to the payer (`creates_join_request` + approve only the payer's id), expire, and are
  revoked when unused or when access ends.
- Underpayments are detected (amount check) and do not grant access.
- Secrets (`.env`, wallets, identity files) are git-ignored. Everything runs on **testnet**.

## Zcash integration
- **ZIP-321** payment URIs with base64url memo (`zecpass/zip321.py`), QR codes.
- **Shielded payments to a Unified Address**, invoice id in a ZIP-302 text memo `ZecPass #<id>`.
- **Viewing-key-only watcher** (`zecpass/watcher.py`): a `zcash-devtool` view-only wallet created with `init-fvk`
  from the club's UFVK; runs `sync` + `enhance` (full transactions, so memos decrypt), reads incoming outputs and
  memos from the `zcash_client_sqlite` database. Works with the new Ironwood shielded pool on current testnet.
- Local prices in KZT/USD converted at the live CoinGecko rate (rounded up, locked per invoice).

## Architecture
```
Telegram ──► bot.py (python-telegram-bot)
               ├─ my_chat_member  → connect club (bot made admin)
               ├─ /plan, /clubs   → owner
               ├─ /start join_N   → ZIP-321 invoice + QR (memo "ZecPass #id")
               ├─ chat_join_request → approve only the payer
               ├─ job: poll()     → watcher: zcash-devtool sync+enhance on VIEW-ONLY wallet → memo → grant access
               └─ job: expiry()   → remind, then remove expired members
SQLite: clubs · plans · invoices · members (no personal data) · seen_outputs
```

## Setup and run (macOS / Linux, testnet)
Requirements: Python 3.10+, `zcash-devtool` built from `main` (Rust). If you have our ZecPay project next to this one,
the setup script reuses its devtool build and the funded demo buyer wallet.
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m unittest -v tests.test_core          # 9 tests, should be OK

./setup_wallets.sh        # club wallet + VIEW-ONLY watch wallet, writes MERCHANT_ADDRESS to .env
open -e .env              # paste BOT_TOKEN from @BotFather
python -m zecpass.bot
```
Without ZecPay next to it: build zcash-devtool (`git clone https://github.com/zcash/zcash-devtool && cd zcash-devtool && cargo build --release`)
inside this folder first.

### Try it
1. Create a private channel or group, add the bot as **admin** (rights: *Invite users via link*, *Ban users*).
   The bot DMs you: “connected”.
2. DM the bot: `/plan 0.01 10m Demo pass` (10 minutes, to see expiry quickly) or `/plan 2000 KZT 30d VIP access`.
3. Open the card's **Join with ZEC** from a member account → invoice + QR.
4. Pay it. With the demo buyer wallet: copy the `zcash:` link and run `./pay.sh`.
5. ~1–3 min later (next block + poll): “Payment received” + **Enter the club** → *Request to join* → approved.
   Try the same link from another account: declined.
6. `/status` (member), `/clubs` (owner). After the pass ends the member is reminded, then removed.

## Live testnet run (Dec 20, 2026)
- Plan `Demo pass` · 2000 KZT for 10 minutes → invoice **#2003** = 0.00648 TAZ (live CoinGecko rate),
  memo `ZecPass #2003`, paid from a separate buyer wallet into the club's Unified Address (Ironwood shielded pool),
  txid `f724fc99d4a42f51e8650513fee50463b4967891ef557f67e7ddf7a05ac374a8`.
- The view-only watcher detected it within ~40 s of broadcast, the member got a personal join-request link, was approved
  into the private channel, and the owner got a "New payment" notice. Runs with `DEMO_MODE=0` (no simulated payments).

## What we built / reused / AI use
- Built after ZecPay during the hackathon weekend (Dec 20, 2026). The payment layer (ZIP-321 URIs, memo decoding,
  viewing-key watcher, fiat pricing) is reused from our ZecPay project (same team); everything about clubs, plans,
  join-request gating, memberships, renewals and expiry is new.
- Reused libraries: `python-telegram-bot`, `qrcode`, `zcash-devtool` (Zcash, MIT/Apache), ZIP-321 spec.
- AI use: code was written with the help of Claude (Anthropic); the team designed the product, tested every flow and
  reviewed the code.
