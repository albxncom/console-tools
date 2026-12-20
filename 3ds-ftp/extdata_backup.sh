#!/bin/bash
# extdata_backup.sh <new backup folder>: copies the console's badge extdata 000014d1 and 0000165c over FTP (read only)
# into <folder>/sdroot/Nintendo 3DS/<id0>/<id1>/extdata/00000000/, reads them a second time into <folder>/verify and
# compares every file's sha256. Prints no ID folder name and no address.
D=$(cd "$(dirname "$0")" && pwd)
B=$1; V=$B/verify
if [ -z "$B" ] || [ -e "$B" ]; then echo "usage: extdata_backup.sh <new backup folder> (it must not exist)"; exit 1; fi
hex32() { grep -E '^d' | awk '{print $9}' | grep -E '^[0-9a-f]{32}$'; }
mask() { sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/<addr>/g; s/[0-9a-f]{32}/<id>/g' | cut -c1-140; }
N=0; PAIR=""
for id0 in $(python3 -I "$D/ftpx.py" ls "/Nintendo 3DS" 2>/dev/null | hex32); do
  for id1 in $(python3 -I "$D/ftpx.py" ls "/Nintendo 3DS/$id0" 2>/dev/null | hex32); do
    if python3 -I "$D/ftpx.py" ls "/Nintendo 3DS/$id0/$id1/extdata/00000000" 2>/dev/null | awk '{print $9}' | grep -qx 000014d1; then N=$((N+1)); PAIR="$id0/$id1"; fi
  done
done
echo "card folders holding the badge extdata: $N"
if [ $N -ne 1 ]; then echo "expected exactly one, stopping without a backup"; exit 2; fi
REL="Nintendo 3DS/$PAIR/extdata/00000000"
for x in 000014d1 0000165c; do
  mkdir -p "$B/sdroot/$REL" "$V/$REL"
  printf '%s, first read: ' "$x"; python3 -I "$D/ftpx.py" mirror "/$REL/$x" "$B/sdroot/$REL/$x" 2>&1 | tail -1 | mask
  printf '%s, second read: ' "$x"; python3 -I "$D/ftpx.py" mirror "/$REL/$x" "$V/$REL/$x" 2>&1 | tail -1 | mask
done
(cd "$B/sdroot" && find . -type f | sort | while read -r f; do shasum -a 256 "$f"; done) > "$B/encrypted.sha256"
(cd "$V" && find . -type f | sort | while read -r f; do shasum -a 256 "$f"; done) > "$V.sha256"
n=$(wc -l < "$B/encrypted.sha256" | tr -d ' ')
echo "files in the backup: $n | bytes: $(cd "$B/sdroot" && find . -type f -exec stat -f %z {} + | awk '{s+=$1} END {print s}')"
if [ "$n" -gt 0 ] && cmp -s "$B/encrypted.sha256" "$V.sha256"; then echo "two reads from the card: identical ($n files, every sha256 equal)"; else echo "NOT PROVEN: $n files, lists differ or empty"; fi
