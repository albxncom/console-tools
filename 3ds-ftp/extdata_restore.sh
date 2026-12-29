#!/bin/bash
# extdata_restore.sh <backup folder>: puts every file under <folder>/sdroot back to the same path on the console's
# card (replacing the file that is there), then reads each one back and compares its sha256 with the backup's.
# Prints no ID folder name and no address. One pass, no retries, deletes nothing.
# Only on the owner's word in that sitting, and only after a fresh read-only copy of the present state was taken
# (extdata_backup.sh into a new folder). The address comes from the repo .env or CONSOLE_FTP_TAIL (see ftpx.py).
# Exit codes: 0 only when the console took every file and every read-back is identical; 5 at least one file was not
# proven. With all others nothing was written: 1 usage, no backup there, or no new folder for the read-back; 2 console
# not reachable; 3 the backup holds no file, or its list and its files differ in number; 4 they differ in content.
D=$(cd "$(dirname "$0")" && pwd)
B=$1
if [ -z "$B" ]; then echo "usage: extdata_restore.sh <backup folder made by extdata_backup.sh>"; exit 1; fi
if [ ! -d "$B/sdroot" ] || [ ! -f "$B/encrypted.sha256" ]; then echo "no backup at that path"; exit 1; fi
B=$(cd "$B" && pwd)
V=$B/restore-verify-$(date +%H%M%S)
# a folder of that name from another day holds old read-backs, which must not count for this run
if ! mkdir "$V" 2>/dev/null; then echo "no new folder can be made for the read-back: nothing written"; exit 1; fi
mask() { sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/<addr>/g; s/[0-9a-f]{32}/<id>/g' | cut -c1-140; }
if ! python3 -I "$D/ftpx.py" ls "/Nintendo 3DS" > "$V/root.txt" 2>&1 < /dev/null; then echo "console not reachable over FTP: nothing written"; exit 2; fi
by_path() { LC_ALL=C sort -k 2; }
(cd "$B/sdroot" && find . -type f | while IFS= read -r f; do shasum -a 256 "$f"; done) 2>/dev/null | by_path > "$V/files.sha256"
n=$(wc -l < "$V/files.sha256" | tr -d ' ')
if [ "$n" -eq 0 ] || [ "$n" -ne "$(wc -l < "$B/encrypted.sha256" | tr -d ' ')" ]; then echo "the backup holds no file, or its list and its files differ in number: nothing written"; exit 3; fi
# line by line, because "shasum -c" passes over a line it cannot read and a file the list leaves out
if ! by_path < "$B/encrypted.sha256" | cmp -s - "$V/files.sha256"; then echo "the backup on the Mac no longer matches its own list: nothing written"; exit 4; fi
ok=0; bad=0
while IFS= read -r line; do
  a=${line%% *}; rel=${line#*  ./}
  name=$(printf '%s' "$rel" | mask)
  python3 -I "$D/ftpx.py" put "$B/sdroot/$rel" "/$rel" < /dev/null 2>&1 | tail -1 | mask
  if [ "${PIPESTATUS[0]}" -ne 0 ]; then bad=$((bad+1)); echo "$name: PUT FAILED, the file on the card may be the old one, incomplete or gone"; continue; fi
  mkdir -p "$V/$(dirname "$rel")"
  python3 -I "$D/ftpx.py" get "/$rel" "$V/$rel" < /dev/null 2>&1 | tail -1 | mask
  if [ "${PIPESTATUS[0]}" -ne 0 ]; then bad=$((bad+1)); echo "$name: READ BACK FAILED, sent but not proven"; continue; fi
  b=$(shasum -a 256 < "$V/$rel" | cut -d' ' -f1)
  if [ "$a" = "$b" ]; then ok=$((ok+1)); echo "$name: put back, read back identical"; else bad=$((bad+1)); echo "$name: READ BACK DIFFERS"; fi
done < "$V/files.sha256"
echo "files put back and proven: $ok of $n | failed or differing: $bad"
if [ "$bad" -ne 0 ] || [ "$ok" -ne "$n" ]; then echo "NOT RESTORED: not every file is proven"; exit 5; fi
