#!/usr/bin/env bash
# Testnet "buyer wallet" helper for the demo (pays a ZecPass invoice).
# Copy the zcash:… link from the bot's invoice, then run:  ./pay.sh
# (or pass the link as an argument:  ./pay.sh "zcash:…")
# It syncs the buyer wallet and pays the ZIP-321 request with zcash-devtool.
set -euo pipefail
cd "$(dirname "$0")"
ZDT="${DEVTOOL_PATH:-./zcash-devtool/target/release/zcash-devtool}"
WALLET="${BUYER_WALLET:-./buyer-wallet}"

URI="${1:-$(pbpaste 2>/dev/null || true)}"
# tidy up what was copied from Telegram: spaces, newlines, a trailing dot
# accept the whole invoice text too: pick the zcash:… link out of it
# (takes the last full "zcash:<address>?…" link, drops trailing dots/ellipsis)
URI="$(printf '%s' "$URI" | tr -d '\r' | grep -oE 'zcash:[0-9a-z]+[?][^[:space:]"]*' | tail -n1 | sed -E 's/(\.|…)+$//' || true)"
if [[ "$URI" != zcash:* ]]; then
  echo "❌ No zcash: link found. Copy the payment link from the bot's invoice and run ./pay.sh again."
  exit 1
fi

echo "💳 Buyer wallet: paying $(printf '%s' "$URI" | sed -n 's/.*[?&]amount=\([^&]*\).*/\1/p') ZEC (testnet)…"
"$ZDT" wallet -w "$WALLET" sync >/dev/null 2>&1 || "$ZDT" wallet -w "$WALLET" sync
"$ZDT" wallet -w "$WALLET" pay -i "$WALLET/identity.txt" --disable-confirmation --payment-uri "$URI"
echo "✅ Sent. The bot will confirm the payment in Telegram after the next block (~1–3 min)."
