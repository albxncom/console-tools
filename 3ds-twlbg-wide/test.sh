#!/bin/sh
# Build the patched module from the dump, once per filter, and run the emulator tests against the stock code
# of the same dump. Needs uv (fetches unicorn). Usage: sh test.sh [DATA_DIR]
# DATA_DIR holds dumps/TwlBg.cxi and receives out/; it defaults to TWLBG_WIDE_DATA (environment, then ../.env).
set -eu
REPO=$(cd "$(dirname "$0")" && pwd)
DATA=${1:-${TWLBG_WIDE_DATA:-$(sed -n 's/^TWLBG_WIDE_DATA=//p' "$REPO/../.env" 2>/dev/null | tr -d "\"'")}}
[ -n "$DATA" ] || { echo "usage: sh test.sh DATA_DIR (or set TWLBG_WIDE_DATA)" >&2; exit 2; }
STOCK=$DATA/dumps/TwlBg.cxi
for FILTER in stock sharp; do
  OUT=$DATA/out/wide/TwlBg.cxi
  [ "$FILTER" = stock ] || OUT=$DATA/out/wide-$FILTER/TwlBg.cxi
  python3 -I "$REPO/twlbg-wide.py" --filter "$FILTER" "$STOCK" "$OUT"
  uv run --no-project --with unicorn -- python -I "$REPO/tests/emulate.py" "$STOCK" "$OUT" "$FILTER"
done
