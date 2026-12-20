#!/bin/bash
# extdata_restore.sh <backup folder>: puts every file under <folder>/sdroot back to the same path on the console's
# card (replacing the file that is there), then reads each one back and compares its sha256 with the backup's.
# Prints no ID folder name and no address. One pass, no retries.
# Only on the owner's word in that sitting, and only after a fresh read-only copy of the present state was taken
# (extdata_backup.sh into a new folder). The address comes from the repo .env or CONSOLE_FTP_TAIL (see ftpx.py).
D=$(cd "$(dirname "$0")" && pwd)
B=$1
if [ -z "$B" ]; then echo "usage: extdata_restore.sh <backup folder made by extdata_backup.sh>"; exit 1; fi
if [ ! -d "$B/sdroot" ] || [ ! -f "$B/encrypted.sha256" ]; then echo "no backup at that path"; exit 1; fi
B=$(cd "$B" && pwd)
V=$B/restore-verify-$(date +%H%M%S); mkdir -p "$V"
mask() { sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/<addr>/g; s/[0-9a-f]{32}/<id>/g' | cut -c1-140; }
if ! python3 -I "$D/ftpx.py" ls "/Nintendo 3DS" > "$V/root.txt" 2>&1 < /dev/null; then echo "console not reachable over FTP: nothing written"; exit 2; fi
(cd "$B/sdroot" && find . -type f | sort) > "$V/files.txt"
n=$(wc -l < "$V/files.txt" | tr -d ' ')
if [ "$n" -ne "$(wc -l < "$B/encrypted.sha256" | tr -d ' ')" ]; then echo "the backup's list and its files differ in number: nothing written"; exit 3; fi
(cd "$B/sdroot" && shasum -a 256 -c "$B/encrypted.sha256" > "$V/local-check.txt" 2>&1 < /dev/null)
if [ $? -ne 0 ]; then echo "the backup on the Mac no longer matches its own list: nothing written"; exit 4; fi
ok=0; bad=0
while IFS= read -r f; do
  rel=${f#./}
  name=$(printf '%s' "$rel" | mask)
  python3 -I "$D/ftpx.py" put "$B/sdroot/$rel" "/$rel" < /dev/null 2>&1 | tail -1 | mask
  mkdir -p "$V/$(dirname "$rel")"
  python3 -I "$D/ftpx.py" get "/$rel" "$V/$rel" < /dev/null 2>&1 | tail -1 | mask
  a=$(shasum -a 256 "$B/sdroot/$rel" | cut -d' ' -f1); b=$(shasum -a 256 "$V/$rel" 2>/dev/null | cut -d' ' -f1)
  if [ -n "$b" ] && [ "$a" = "$b" ]; then ok=$((ok+1)); echo "$name: put back, read back identical"; else bad=$((bad+1)); echo "$name: READ BACK DIFFERS"; fi
done < "$V/files.txt"
echo "files put back and proven: $ok of $n | differing: $bad"
[ "$bad" -eq 0 ] && [ "$ok" -eq "$n" ]
