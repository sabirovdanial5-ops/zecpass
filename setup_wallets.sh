#!/usr/bin/env bash
# One-time testnet setup for ZecPass (macOS / Linux).
#  1. reuses zcash-devtool (and the funded demo buyer wallet) from ../zecpay if present
#  2. creates the club wallet (spending key stays here, never used by the bot)
#  3. creates a VIEW-ONLY watch wallet from the club's UFVK  -> this is all the bot gets
#  4. writes MERCHANT_ADDRESS into .env
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -e zcash-devtool && -d ../zecpay/zcash-devtool ]]; then ln -s ../zecpay/zcash-devtool zcash-devtool; fi
if [[ ! -e buyer-wallet && -d ../zecpay/buyer-wallet ]]; then ln -s ../zecpay/buyer-wallet buyer-wallet; fi
ZDT="${DEVTOOL_PATH:-./zcash-devtool/target/release/zcash-devtool}"
[[ -x "$ZDT" ]] || { echo "❌ zcash-devtool not found at $ZDT (build it: see README)"; exit 1; }

if [[ ! -d club-wallet ]]; then
  mkdir -p club-wallet
  echo "🔑 Creating the club wallet. When asked for a mnemonic, just press Enter (= new seed)."
  "$ZDT" wallet -w ./club-wallet init --name club -i ./club-wallet/identity.txt -n test
fi

ACC="$("$ZDT" wallet -w ./club-wallet list-accounts)"
UFVK="$(grep -oE 'uviewtest1[0-9a-z]+' <<<"$ACC" | head -n1)"
BDAY="$(grep -oE 'birthday height [0-9]+' <<<"$ACC" | head -n1 | grep -oE '[0-9]+')"
FP="$(grep -oE 'Seed fingerprint: [0-9a-f]+' <<<"$ACC" | head -n1 | awk '{print $3}')"
ADDR="$("$ZDT" wallet -w ./club-wallet list-addresses | grep -oE 'utest1[0-9a-z]+' | head -n1)"
[[ -n "$UFVK" && -n "$BDAY" && -n "$ADDR" ]] || { echo "❌ couldn't read the club account"; echo "$ACC"; exit 1; }

if [[ ! -d watch-wallet ]]; then
  echo "👀 Creating the view-only watch wallet from the UFVK (no spending key)…"
  "$ZDT" wallet -w ./watch-wallet init-fvk --name club-view --fvk "$UFVK" --birthday "$BDAY" \
     ${FP:+--seed-fingerprint "$FP" --hd-account-index 0}
fi
"$ZDT" wallet -w ./watch-wallet sync >/dev/null 2>&1 || "$ZDT" wallet -w ./watch-wallet sync

[[ -f .env ]] || cp .env.example .env
if grep -q '^MERCHANT_ADDRESS=' .env; then
  sed -i.bak "s|^MERCHANT_ADDRESS=.*|MERCHANT_ADDRESS=$ADDR|" .env && rm -f .env.bak
else
  echo "MERCHANT_ADDRESS=$ADDR" >> .env
fi
echo "✅ Done. Club address (public, safe to share): ${ADDR:0:16}…"
echo "   Next: put your bot token into .env  ->  open -e .env   (line BOT_TOKEN=)"
