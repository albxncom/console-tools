#!/bin/bash
# deliver_to.sh <remote folder> <local file>...: put each local file into the console's <remote folder> as a new
# file (an existing name is never replaced) and read it back by sha256. Prints no address. One pass, no retries.
# The address comes from the repo .env or from CONSOLE_FTP_TAIL in the environment (see ftpx.py).
D=$(cd "$(dirname "$0")" && pwd)
if [ $# -lt 2 ]; then echo "usage: deliver_to.sh <remote folder> <local file>..."; exit 1; fi
R=$1; shift
RB=$(mktemp -d "${TMPDIR:-/tmp}/deliver-readback.XXXXXX"); echo "read back into: $RB"
mask() { sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/<addr>/g' | cut -c1-120; }
python3 -I "$D/ftpx.py" ls "$R" > "$RB/before.txt" 2>&1
if [ $? -ne 0 ]; then echo "console not reachable over FTP: nothing sent ($(tail -1 "$RB/before.txt" | mask | cut -c1-60))"; exit 2; fi
for p in "$@"; do
  f=$(basename "$p")
  if [ ! -f "$p" ]; then echo "$f: local file missing, not sent"; continue; fi
  if awk '{print $9}' "$RB/before.txt" | grep -qxF "$f"; then echo "$f: already in $R, not replaced"; continue; fi
  python3 -I "$D/ftpx.py" put "$p" "$R/$f" 2>&1 | tail -1 | mask
  python3 -I "$D/ftpx.py" get "$R/$f" "$RB/$f" 2>&1 | tail -1 | mask
  a=$(shasum -a 256 "$p" | cut -d' ' -f1); b=$(shasum -a 256 "$RB/$f" 2>/dev/null | cut -d' ' -f1)
  if [ -n "$b" ] && [ "$a" = "$b" ]; then echo "$f: read back identical ($(stat -f %z "$RB/$f") bytes, ${a:0:12})"; else echo "$f: READ BACK DIFFERS"; fi
done
echo "--- $R now"
python3 -I "$D/ftpx.py" ls "$R" 2>&1 | mask | awk '{print $5, $9, $10, $11}'
