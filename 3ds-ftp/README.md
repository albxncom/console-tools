# 3ds-ftp

Small FTP helpers for a hacked 3DS running an FTP server (ftpd): list, fetch and send files, back up and restore the badge extdata, deliver files as new ones, and find the console on a phone hotspot. None of them prints the console's address or its ID folder names (the 32-hex-digit folders under `Nintendo 3DS/`); addresses and IDs in their output are masked.

## Address

The tools read `CONSOLE_FTP=HOST:PORT` from the `.env` at the repo root (see [`.env.example`](../.env.example)). If `CONSOLE_FTP_TAIL=A.B:PORT` is set in the environment, it wins: the last two numbers of the console's address, from which `ftpx.py` builds the full host out of the one network of this Mac that can hold it. The address is never printed or written to a file.

## Rules the tools keep

- Back up first, as its own command: before anything is written to the console, take a fresh read-only copy with `extdata_backup.sh` into a new folder and read its result line before sending anything.
- Every file is read back by hash: a backup is read twice and compared, a restored or delivered file is fetched again and its sha256 compared with the local one.
- No retry loops: each script makes one pass and reports what failed; run it again only on purpose.
- Deletions by exact name, with a listing before and after: `ftpx.py ls`, then `ftpx.py rm` with the exact path, then `ftpx.py ls` again. Nothing here deletes by pattern.
- `deliver_to.sh` never replaces an existing file: it sends a file only when the console clearly says that the name is free, and sends nothing when the listing cannot be read as names with certainty; `extdata_restore.sh` does replace files, so it runs only after a fresh backup.

## Usage

```sh
python3 -I ftpx.py ls "/3ds"                    # also: names PATH, folders PATH, exists REMOTE, get REMOTE LOCAL, mirror REMOTE_DIR LOCAL_DIR, put LOCAL REMOTE, rm REMOTE, mkdir REMOTE, rmdir REMOTE, size REMOTE
bash extdata_backup.sh ~/backups/extdata-new    # badge extdata 000014d1 and 0000165c, read twice, sha256 compared
bash extdata_restore.sh ~/backups/extdata-new   # put every file back, read each back, compare with the backup's sha256
bash deliver_to.sh /cias app.cia                # put files into a remote folder as new files, read each back by sha256
export CONSOLE_FTP_TAIL=$(python3 -I find_tail.py stored)   # or: find_tail.py PORT
```

- `ftpx.py` never overwrites a local file (`get` and `mirror` refuse an existing name); `mirror` checks every file's size against the listing.
- `extdata_backup.sh` needs a folder that does not exist yet. It writes `sdroot/` (the card's paths), `encrypted.sha256`, and the second read in `verify/` with `verify.sha256`. It stops without a backup unless exactly one card folder holds the badge extdata.
    - Only the line "two reads from the card: identical" together with exit code 0 means a backup: every file the console lists in both folders was read twice, completely, and both reads match.
    - Other exit codes: 1 usage, or the folder cannot be made; 2 not exactly one card folder; 3 a listing failed while looking for the card folder; 4 a read failed; 5 the two reads differ or a file got no sha256.
    - After 4 and 5 the folder stays, but it is not a backup and has no `encrypted.sha256`, so `extdata_restore.sh` refuses it.
    - Limit: the files are counted against the console's own listing. ftpd ends a folder it can no longer read like a complete one, so a listing it cuts short is not noticed in two cases: cut the same way in both reads, files are missing from the backup (compare the number of files with an earlier backup); cut once while looking for the card folder, a second card folder can stay hidden, and the script backs up the one it sees instead of stopping with code 2.
- `extdata_restore.sh` first checks that the console answers and that the backup still matches its own `encrypted.sha256`; the read-back goes into `restore-verify-HHMMSS/` inside the backup folder. It deletes nothing: a file on the card that the backup does not hold stays.
    - Only exit code 0 means restored: the console took every file, and every read-back has the sha256 of the backup's list. After code 5 at least one file is not proven; each one is named with PUT FAILED, READ BACK FAILED or READ BACK DIFFERS.
    - With the other codes nothing was written: 1 usage, no backup there, or no new folder for the read-back; 2 console not reachable; 3 the backup holds no file, or its list and its files differ in number; 4 they differ in content.
- `ftpx.py names` prints the size and the whole name of each entry of a folder and ends with code 3 when a row is not in the form ftpd prints; `ftpx.py folders` does the same for the folders only, without a size; `ftpx.py exists` answers `yes` or `no` from that listing and from the console's own lookup of the name (`SIZE`).
- `deliver_to.sh` reads back into a new temporary folder and prints its path. A send or a read-back that ends with an error is reported as failed, never as identical. Names that differ only in capitals, or in how an accent is encoded, count as the same name, because the card's FAT file system ignores capitals.
- Tests of the three shell scripts, without a console: `python3 -I test_deliver_to.py`, `python3 -I test_extdata_backup.py`, `python3 -I test_extdata_restore.py`.
- `find_tail.py` only scans a phone hotspot network (at most 14 hosts), only reads the FTP greeting, and prints the tail on stdout for the shell to capture; stderr gets only a count. Give it `stored` for the port in `.env`, or a port number when the FTP server listens on another one.

Backups and read-backs hold the console's ID folder names: keep them outside this repo. Stdlib only, Python 3.8+, bash; the shell scripts use macOS `stat -f` and `shasum`.
