#!/bin/bash
# deliver_to.sh <remote folder> <local file>...: put each local file into the console's <remote folder> as a new
# file (an existing name is never replaced) and read it back by sha256. Prints no address. One pass, no retries.
# A file is sent only when the console clearly says that its name is free; any other answer sends nothing.
# The address comes from the repo .env or from CONSOLE_FTP_TAIL in the environment (see ftpx.py).
D=$(cd "$(dirname "$0")" && pwd)
if [ $# -lt 2 ]; then echo "usage: deliver_to.sh <remote folder> <local file>..."; exit 1; fi
R=$1; shift
RB=$(mktemp -d "${TMPDIR:-/tmp}/deliver-readback.XXXXXX"); echo "read back into: $RB"
mask() { sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/<addr>/g' | cut -c1-120; }
err=$(python3 -I "$D/ftpx.py" names "$R" 2>&1 >/dev/null); rc=$?
if [ $rc -eq 3 ]; then echo "the listing of $R cannot be read as names with certainty: nothing sent"; exit 3; fi
if [ $rc -ne 0 ]; then echo "console not reachable over FTP: nothing sent ($(printf '%s\n' "$err" | tail -1 | mask | cut -c1-60))"; exit 2; fi
for p in "$@"; do
  f=$(basename -- "$p")
  if [ ! -f "$p" ]; then echo "$f: local file missing, not sent"; continue; fi
  case $(python3 -I "$D/ftpx.py" exists "$R/$f" 2>/dev/null) in
    no) ;;
    yes) echo "$f: already in $R, not replaced"; continue ;;
    *) echo "$f: no clear answer whether it is already in $R, not sent"; continue ;;
  esac
  python3 -I "$D/ftpx.py" put "$p" "$R/$f" 2>&1 | tail -1 | mask
  if [ "${PIPESTATUS[0]}" -ne 0 ]; then echo "$f: SEND FAILED, the listing below shows whether a part of it is in $R"; continue; fi
  python3 -I "$D/ftpx.py" get "$R/$f" "$RB/$f" 2>&1 | tail -1 | mask
  if [ "${PIPESTATUS[0]}" -ne 0 ]; then echo "$f: READ BACK FAILED, sent but not proven"; continue; fi
  a=$(shasum -a 256 < "$p" | cut -d' ' -f1); b=$(shasum -a 256 < "$RB/$f" | cut -d' ' -f1)
  if [ -n "$b" ] && [ "$a" = "$b" ]; then echo "$f: read back identical ($(stat -f %z "$RB/$f") bytes, ${a:0:12})"; else echo "$f: READ BACK DIFFERS"; fi
done
echo "--- $R now"
python3 -I "$D/ftpx.py" names "$R" 2>/dev/null || echo "the folder could not be listed"
