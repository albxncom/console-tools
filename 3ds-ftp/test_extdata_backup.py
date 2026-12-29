"""Tests of extdata_backup.sh (and the ftpx.py it calls) against a small FTP server on localhost that stands in for the
console.

    python3 -I test_extdata_backup.py

Both scripts are copied into a temporary folder with a .env of their own that names the local server, so no run can
reach the console of the repo's .env. The server keeps its card in memory, prints LIST rows in the form of ftpd's
source (FtpSession::fillDirent) and fails the requests a test names.
"""
import hashlib
import os
import shutil
import socket
import socketserver
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ID0, ID1, OTHER = "a1" * 16, "b2" * 16, "c3" * 16
ROOT = "/Nintendo 3DS"
BADGES = f"{ROOT}/{ID0}/{ID1}/extdata/00000000"
MAIN, ICON, EMPTY = f"{BADGES}/000014d1/00000000/00000002", f"{BADGES}/000014d1/icon", f"{BADGES}/000014d1/none"
SECOND = f"{BADGES}/0000165c/00000000/00000001"
CARD = {MAIN: b"badge data " * 9000, ICON: b"an icon", EMPTY: b"", SECOND: b"the other extdata" * 50,
        f"{BADGES}/00000098/icon": b"not a badge", f"{ROOT}/Private/notes.txt": b"no ID folder"}
IDENTICAL = "two reads from the card: identical"


class Console(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, files, folders=(), faults=None):
        """folders: folders beside those the files are in; faults: {(command, path): what happens at its first, second,
        ... request}, one of FAULTS or None."""
        super().__init__(("127.0.0.1", 0), Session)
        self.files, self.log = dict(files), []
        self.faults = {key: list(hows) for key, hows in (faults or {}).items()}
        self.folders = {str(p) for f in files for p in Path(f).parents} | set(folders)
        self.folders |= {str(p) for f in folders for p in Path(f).parents}

    def listing(self, folder):
        rows = [f"drwxrwxrwx 1 3DS 3DS 0 Jan  1 1970 {Path(p).name}" for p in sorted(self.folders)
                if p != "/" and str(Path(p).parent) == folder]
        rows += [f"-rw-rw-rw- 1 3DS 3DS {len(blob)} Dec 24 18:05 {Path(p).name}" for p, blob in self.files.items()
                 if str(Path(p).parent) == folder]
        return rows


FAULTS = {"refused": None,                    # answered with 550, no data
          "broken": "426 broken",             # half of it, then an error
          "short": "226 done",                # half of it, reported as complete
          "dropped": None,                    # half of it, then the connection is gone
          "changed": "226 done",              # all of it, with another first byte
          "unreadable": "226 done"}           # a listing with a row in another form


class Session(socketserver.StreamRequestHandler):
    def say(self, text):
        self.wfile.write((text + "\r\n").encode("utf-8"))

    def send(self, command, path, parts, join):
        """Send a listing (rows) or a file (bytes) as the card's faults say; returns False when the line is cut."""
        hows = self.server.faults.get((command, path), [])
        how = hows.pop(0) if hows else None
        if parts is None or how == "refused":
            self.passive.close()
            self.say(f"550 {path}: no answer from 127.0.0.1")      # an error text that names both secrets
            return True
        if how == "changed":
            parts = b"X" + parts[1:]
        elif how == "unreadable":
            parts = parts + ["total 3"]
        elif how:
            parts = parts[:len(parts) // 2]
        self.say("150 here")
        conn, _ = self.passive.accept()
        self.passive.close()
        with conn:
            conn.sendall(join(parts))
        if how == "dropped":
            return False
        self.say(FAULTS[how] if how else "226 done")
        return True

    def handle(self):
        card = self.server
        self.say("220 ready")
        for raw in self.rfile:
            command, _, path = raw.decode("utf-8").rstrip("\r\n").partition(" ")
            card.log.append((command, path))
            if command in ("USER", "PASS"):
                self.say("230 in")
            elif command == "TYPE":
                self.say("200 ok")
            elif command == "PASV":
                self.passive = socket.create_server(("127.0.0.1", 0))
                port = self.passive.getsockname()[1]
                self.say(f"227 Entering Passive Mode (127,0,0,1,{port >> 8},{port & 255})")
            elif command == "LIST":
                rows = card.listing(path) if path in card.folders else None
                if not self.send(command, path, rows, lambda r: "".join(x + "\r\n" for x in r).encode("utf-8")):
                    return
            elif command == "RETR":
                if not self.send(command, path, card.files.get(path), bytes):
                    return
            elif command == "QUIT":
                self.say("221 bye")
                return
            else:
                self.say("502 not implemented")


class BackupTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="extdata-backup-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.tool, self.path, self.runs = self.root / "3ds-ftp", os.environ["PATH"], 0
        self.tool.mkdir()
        for name in ("extdata_backup.sh", "ftpx.py"):
            shutil.copy(HERE / name, self.tool / name)

    def back_up(self, card):
        """Run the script against this card into a new folder; returns (exit code, output)."""
        threading.Thread(target=card.serve_forever, args=(0.01,), daemon=True).start()
        try:
            code, out = self.run_script(card.server_address[1])
        finally:
            card.shutdown()
            card.server_close()
        self.assertLessEqual({command for command, _ in card.log},
                             {"USER", "PASS", "TYPE", "PASV", "LIST", "RETR", "QUIT"}, "the card is only read")
        fetched = [path for command, path in card.log if command == "RETR"]
        self.assertLessEqual(max(map(fetched.count, fetched), default=0), 2, "no file is asked for a third time")
        return code, out

    def run_script(self, port):
        self.runs += 1
        self.backup = self.root / f"backup {self.runs}"
        (self.root / ".env").write_text(f"CONSOLE_FTP=127.0.0.1:{port}\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "CONSOLE_FTP_TAIL"} | {"PATH": self.path}
        run = subprocess.run(["/bin/bash", str(self.tool / "extdata_backup.sh"), str(self.backup)], cwd=self.root,
                             env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        out = (run.stdout + run.stderr).decode("utf-8", "replace")
        for secret in ("127.0.0.1", ID0, ID1, OTHER):
            self.assertNotIn(secret, out, "neither the address nor an ID is printed")
        return run.returncode, out

    def tree(self, name):
        """{path on the card: content} of one of the two reads in the backup folder."""
        top = self.backup / name
        return {f"/{p.relative_to(top)}": p.read_bytes() for p in top.rglob("*") if p.is_file()}

    def assert_proven(self, card):
        code, out = self.back_up(card)
        wanted = {p: blob for p, blob in card.files.items() if "/000014d1/" in p or "/0000165c/" in p}
        self.assertIn(f"{IDENTICAL} ({len(wanted)} files, every sha256 equal)", out)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.tree("sdroot"), wanted)
        self.assertEqual(self.tree("verify"), wanted)
        sums = (self.backup / "encrypted.sha256").read_text("utf-8")
        self.assertEqual(sorted(sums.splitlines()),
                         sorted(f"{hashlib.sha256(blob).hexdigest()}  .{p}" for p, blob in wanted.items()))

    def assert_not_proven(self, code, card, *messages):
        got, out = self.back_up(card)
        self.assertNotIn("identical", out)
        for message in messages:
            self.assertIn(message, out)
        self.assertEqual(got, code, out)
        self.assertFalse((self.backup / "encrypted.sha256").exists(), "extdata_restore.sh would take it for a backup")
        return out

    def test_complete_backup_of_both_folders_is_proven(self):
        self.assert_proven(Console(CARD))

    def test_other_folders_beside_the_card_folder_do_not_matter(self):
        self.assert_proven(Console(CARD, folders=[
            f"{ROOT}/{OTHER}/{OTHER}", f"{ROOT}/{ID0}/{OTHER}/extdata", f"{ROOT}/{ID0}/{ID1} copy/extdata",
            f"{ROOT}/{ID0} copy/{ID1}/extdata/00000000/000014d1"]))

    def test_file_named_like_a_folder_on_the_way_is_not_looked_into(self):
        for path in (f"{ROOT}/{OTHER}", f"{ROOT}/{ID0}/{OTHER}", f"{ROOT}/{ID0}/{OTHER}/extdata",
                     f"{ROOT}/{ID0}/{OTHER}/extdata/00000000/000014d1"):
            with self.subTest(path=path):
                self.assert_proven(Console(CARD | {path: b"a file"}))

    def test_one_failed_read_is_not_a_backup(self):
        for path in (MAIN, EMPTY, SECOND):
            for how in ("refused", "broken", "dropped") + (("short",) if CARD[path] else ()):
                for which, hows in (("first", [how]), ("second", [None, how])):
                    with self.subTest(path=path[len(BADGES):], how=how, which=which):
                        folder = path[len(BADGES) + 1:][:8]
                        self.assert_not_proven(4, Console(CARD, faults={("RETR", path): hows}),
                                               f"{folder}, {which} read: READ FAILED", "NOT A BACKUP: 1 of 4 reads")

    def test_both_reads_failing_the_same_way_are_not_a_backup(self):
        for path in (MAIN, EMPTY, SECOND):
            for how in ("refused", "broken", "dropped") + (("short",) if CARD[path] else ()):
                with self.subTest(path=path[len(BADGES):], how=how):
                    self.assert_not_proven(4, Console(CARD, faults={("RETR", path): [how, how]}),
                                           "NOT A BACKUP: 2 of 4 reads")
                    self.assertEqual(self.tree("sdroot"), self.tree("verify"), "the case is two equal partial reads")
                    self.assertTrue(self.tree("sdroot"), "what came through stays")

    def test_folder_whose_listing_fails_is_not_a_backup(self):
        for folder in (f"{BADGES}/000014d1", f"{BADGES}/000014d1/00000000", f"{BADGES}/0000165c"):
            for how in ("refused", "broken", "dropped"):
                for hows in ([how], [None, how], [how, how]):
                    with self.subTest(folder=folder[len(BADGES):], hows=hows):
                        self.assert_not_proven(4, Console(CARD, faults={("LIST", folder): hows}),
                                               "READ FAILED", "NOT A BACKUP")

    def test_missing_or_empty_second_folder_is_not_a_backup(self):
        files = {p: blob for p, blob in CARD.items() if p != SECOND}
        self.assert_not_proven(4, Console(files), "0000165c, first read: READ FAILED")
        self.assert_not_proven(4, Console(files, folders=[f"{BADGES}/0000165c"]),
                               "0000165c, first read: READ FAILED, the console lists no file")

    def test_reads_that_differ_are_not_a_backup(self):
        self.assert_not_proven(5, Console(CARD, faults={("RETR", SECOND): [None, "changed"]}), "NOT PROVEN")

    def test_file_without_a_sha256_is_not_a_backup(self):
        stub = self.root / "bin" / "shasum"
        stub.parent.mkdir()
        stub.write_text('#!/bin/sh\ncase "$*" in *icon) exit 1 ;; esac\nexec /usr/bin/shasum "$@"\n', encoding="utf-8")
        stub.chmod(0o755)
        self.path = f"{stub.parent}:{self.path}"
        self.assert_not_proven(5, Console(CARD), "NOT PROVEN")

    def test_no_card_folder_or_two_stop_without_a_backup(self):
        none = Console({f"{ROOT}/{ID0}/{ID1}/extdata/00000000/00000098/icon": b"x"})
        two = Console(CARD | {f"{ROOT}/{ID0}/{OTHER}/extdata/00000000/000014d1/icon": b"x"})
        for count, card in ((0, none), (2, two)):
            with self.subTest(count=count):
                self.assert_not_proven(2, card, f"card folders holding the badge extdata: {count}")
                self.assertFalse(self.backup.exists())

    def test_failed_listing_while_looking_is_not_a_missing_folder(self):
        parts = BADGES.split("/")
        for depth in range(2, len(parts) + 1):
            for how in ("refused", "broken", "dropped", "unreadable"):
                with self.subTest(depth=depth, how=how):
                    out = self.assert_not_proven(
                        3, Console(CARD, faults={("LIST", "/".join(parts[:depth])): [how]}), "LISTING FAILED")
                    self.assertNotIn("card folders holding", out)
                    self.assertFalse(self.backup.exists())

    def test_failed_listing_beside_a_good_card_folder_stops_too(self):
        card = Console(CARD, folders=[f"{ROOT}/{OTHER}"], faults={("LIST", f"{ROOT}/{OTHER}"): ["refused"]})
        self.assert_not_proven(3, card, "LISTING FAILED")

    def test_unreachable_console_is_a_failed_listing(self):
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))      # taken but not listening: every connection is refused
            code, out = self.run_script(closed.getsockname()[1])
        self.assertIn("LISTING FAILED", out)
        self.assertEqual(code, 3)

    def test_existing_folder_is_not_used(self):
        (self.root / "backup 1").mkdir()
        code, out = self.run_script(9)
        self.assertIn("usage:", out)
        self.assertEqual(code, 1)

    def test_folder_that_cannot_be_made_is_named(self):
        (self.root / "backup 1").symlink_to("absent/folder")
        card = Console(CARD)
        self.assert_not_proven(1, card, "the backup folder cannot be made")
        self.assertNotIn("RETR", [command for command, _ in card.log])


if __name__ == "__main__":
    unittest.main()
