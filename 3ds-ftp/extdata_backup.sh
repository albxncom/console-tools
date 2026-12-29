#!/bin/bash
# extdata_backup.sh <new backup folder>: copies the console's badge extdata 000014d1 and 0000165c over FTP (read only)
# into <folder>/sdroot/Nintendo 3DS/<id0>/<id1>/extdata/00000000/, reads them a second time into <folder>/verify and
# compares every file's sha256. Prints no ID folder name and no address. One pass, no retries, deletes nothing.
# Exit codes: 0 only when both reads of both folders were complete and are identical; 1 usage, or the folder cannot be
# made; 2 not exactly one card folder holds the badge extdata; 3 a listing failed while looking for that folder; 4 a
# read failed; 5 the two reads differ or a file got no sha256. After 4 and 5 the folder stays, without the
# encrypted.sha256 of a proven backup.
D=$(cd "$(dirname "$0")" && pwd)
B=$1; V=$B/verify
if [ -z "$B" ] || [ -e "$B" ]; then echo "usage: extdata_backup.sh <new backup folder> (it must not exist)"; exit 1; fi
mask() { sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/<addr>/g; s/[0-9a-f]{32}/<id>/g' | cut -c1-140; }
last() { printf '%s\n' "$1" | tail -1 | mask; }
folders() { python3 -I "$D/ftpx.py" folders "$1" 2>&1; }
hex32() { printf '%s\n' "$1" | grep -xE '[0-9a-f]{32}'; }
unlisted() { echo "LISTING FAILED, $1: $(last "$2")"; echo "the card folder cannot be determined, stopping without a backup"; exit 3; }
N=0; PAIR=""
list=$(folders "/Nintendo 3DS") || unlisted "Nintendo 3DS" "$list"
for id0 in $(hex32 "$list"); do
  list=$(folders "/Nintendo 3DS/$id0") || unlisted "an ID folder" "$list"
  for id1 in $(hex32 "$list"); do
    # one level at a time, so that a folder that is not there is told from a listing that failed
    P="/Nintendo 3DS/$id0/$id1"
    for x in extdata 00000000 000014d1; do
      list=$(folders "$P") || unlisted "the folder that may hold $x" "$list"
      printf '%s\n' "$list" | grep -qix "$x" || continue 2
      P=$P/$x
    done
    N=$((N+1)); PAIR="$id0/$id1"
  done
done
echo "card folders holding the badge extdata: $N"
if [ $N -ne 1 ]; then echo "expected exactly one, stopping without a backup"; exit 2; fi
REL="Nintendo 3DS/$PAIR/extdata/00000000"
if ! mkdir -p "$B/sdroot/$REL" "$V/$REL" 2>/dev/null; then echo "the backup folder cannot be made, stopping without a backup"; exit 1; fi
failed=0; files=0
read_folder() {    # <extdata folder> <first|second> <target>; mirror itself checks every file's size against the listing
  local out rc
  out=$(python3 -I "$D/ftpx.py" mirror "/$REL/$1" "$3/$REL/$1" 2>&1); rc=$?
  echo "$1, $2 read: $(last "$out")"
  case "$rc $out" in
    "0 files: "[1-9]*) files=$((files + ${out#files: })) ;;
    "0 files: 0") failed=$((failed+1)); echo "$1, $2 read: READ FAILED, the console lists no file" ;;
    *) failed=$((failed+1)); echo "$1, $2 read: READ FAILED" ;;
  esac
}
for x in 000014d1 0000165c; do
  read_folder "$x" first "$B/sdroot"
  read_folder "$x" second "$V"
done
if [ $failed -ne 0 ]; then echo "NOT A BACKUP: $failed of 4 reads failed, the folder holds only what came through"; exit 4; fi
sums() { (cd "$1" && find . -type f | sort | while IFS= read -r f; do shasum -a 256 "$f"; done) 2>/dev/null; }
sums "$B/sdroot" > "$B/sdroot.sha256"
sums "$V" > "$V.sha256"
n=$(wc -l < "$B/sdroot.sha256" | tr -d ' ')
echo "files in the backup: $n | bytes: $(cd "$B/sdroot" && find . -type f -exec stat -f %z {} + | awk '{s+=$1} END {print s}')"
# both lists must also hold every file the two reads counted: a file that got no sha256 is missing from both
if cmp -s "$B/sdroot.sha256" "$V.sha256" && [ $((2 * n)) -eq $files ] && mv "$B/sdroot.sha256" "$B/encrypted.sha256"; then
  echo "two reads from the card: identical ($n files, every sha256 equal)"
else
  echo "NOT PROVEN, not a backup: the two reads differ or a file has no sha256 (sdroot.sha256, verify.sha256)"; exit 5
fi
