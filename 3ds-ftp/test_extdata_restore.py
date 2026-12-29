"""Tests of extdata_restore.sh (and the ftpx.py it calls) against a small FTP server on localhost that stands in for the
console.

    python3 -I test_extdata_restore.py

Both scripts are copied into a temporary folder with a .env of their own that names the local server, so no run can
reach the console of the repo's .env. The server keeps its card in memory and fails the requests a test names.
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
ID0, ID1 = "a1" * 16, "b2" * 16
ROOT = "/Nintendo 3DS"
BADGES = f"{ROOT}/{ID0}/{ID1}/extdata/00000000"
MAIN, EMPTY = f"{BADGES}/000014d1/00000000/00000002", f"{BADGES}/000014d1/none"
BACKUP = {MAIN: b"badge data " * 9000, EMPTY: b"", f"{BADGES}/000014d1/two  spaces ": b"an icon",
          f"{BADGES}/0000165c/00000000/00000001": b"the other extdata" * 50}
OTHERS = {f"{BADGES}/000014d1/not in the backup": b"stays", f"{BADGES}/00000098/icon": b"stays too"}


class Console(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, files, faults=None, on_store=lambda: None):
        """faults: {(command, path): how}: "refused" (550, no data), "broken" (half of it, then an error), "dropped"
        (half of it, then the connection is gone), "short" (half of it, reported as complete), "lost" (a STOR reported
        as complete that changes nothing)."""
        super().__init__(("127.0.0.1", 0), Session)
        self.files, self.faults, self.on_store, self.log = dict(files), faults or {}, on_store, []

    def stored(self):
        return [path for command, path in self.log if command == "STOR"]


class Session(socketserver.StreamRequestHandler):
    def say(self, text):
        self.wfile.write((text + "\r\n").encode("utf-8"))

    def data(self):
        conn, _ = self.passive.accept()
        self.passive.close()
        return conn

    def transfer(self, command, path):
        """Answer a STOR or a RETR; returns False when the line is cut."""
        card = self.server
        how = card.faults.get((command, path))
        if how == "refused" or command == "RETR" and path not in card.files:
            self.passive.close()
            self.say(f"550 {path}: no answer from 127.0.0.1")      # an error text that names both secrets
            return True
        self.say("150 here")
        with self.data() as conn:
            if command == "STOR":
                blob = b"".join(iter(lambda: conn.recv(65536), b""))
                if how != "lost":
                    card.files[path] = blob[:len(blob) // 2] if how else blob
                card.on_store()
            else:
                blob = card.files[path]
                conn.sendall(blob[:len(blob) // 2] if how else blob)
        if how == "dropped":
            return False
        self.say("426 broken" if how == "broken" else "226 done")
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
                self.say("150 here")
                with self.data() as conn:
                    conn.sendall(f"drwxrwxrwx 1 3DS 3DS 0 Jan  1 1970 {ID0}\r\n".encode("utf-8"))
                self.say("226 done")
            elif command in ("STOR", "RETR"):
                if not self.transfer(command, path):
                    return
            elif command == "QUIT":
                self.say("221 bye")
                return
            else:
                self.say("502 not implemented")


class RestoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="extdata-restore-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.tool, self.path, self.runs = self.root / "3ds-ftp", os.environ["PATH"], 0
        self.tool.mkdir()
        for name in ("extdata_restore.sh", "ftpx.py"):
            shutil.copy(HERE / name, self.tool / name)

    def new_backup(self, files=BACKUP):
        """A backup folder as extdata_backup.sh leaves it: sdroot/ and encrypted.sha256."""
        self.runs += 1
        self.backup = self.root / f"backup {self.runs}"
        (self.backup / "sdroot").mkdir(parents=True)
        for path, blob in files.items():
            local = self.local(path)
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(blob)
        self.write_list(f"{hashlib.sha256(blob).hexdigest()}  .{path}" for path, blob in sorted(files.items()))

    def local(self, path):
        return self.backup / "sdroot" / path.lstrip("/")

    def write_list(self, lines):
        (self.backup / "encrypted.sha256").write_text("".join(line + "\n" for line in lines), encoding="utf-8")

    def read_list(self):
        return (self.backup / "encrypted.sha256").read_text("utf-8").splitlines()

    def restore(self, card):
        """Run the script with self.backup against this card; returns (exit code, output)."""
        threading.Thread(target=card.serve_forever, args=(0.01,), daemon=True).start()
        try:
            code, out = self.run_script(card.server_address[1])
        finally:
            card.shutdown()
            card.server_close()
        self.assertLessEqual({command for command, _ in card.log},
                             {"USER", "PASS", "TYPE", "PASV", "LIST", "RETR", "STOR", "QUIT"}, "nothing is deleted")
        self.assertEqual({p: blob for p, blob in card.files.items() if p in OTHERS}, OTHERS, "other files stay")
        self.assertLessEqual(set(card.files), set(BACKUP) | set(OTHERS), "no other name is written")
        self.assertEqual(len(card.stored()), len(set(card.stored())), "no file is sent twice")
        return code, out

    def run_script(self, port):
        (self.root / ".env").write_text(f"CONSOLE_FTP=127.0.0.1:{port}\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "CONSOLE_FTP_TAIL"} | {"PATH": self.path}
        run = subprocess.run(["/bin/bash", str(self.tool / "extdata_restore.sh"), str(self.backup)], cwd=self.root,
                             env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        out = (run.stdout + run.stderr).decode("utf-8", "replace")
        for secret in ("127.0.0.1", ID0, ID1):
            self.assertNotIn(secret, out, "neither the address nor an ID is printed")
        return run.returncode, out

    def assert_nothing_written(self, code, message, card=None):
        card = card or Console(OTHERS)
        got, out = self.restore(card)
        self.assertEqual(card.stored(), [], out)
        self.assertNotIn("identical", out)
        self.assertIn(message, out)
        self.assertIn("nothing written", out)
        self.assertEqual(got, code, out)

    def test_full_restore_is_proven(self):
        for before in ({}, dict.fromkeys(BACKUP, b"changed since"), BACKUP):
            with self.subTest(before=len(before), same=before is BACKUP):
                self.new_backup()
                card = Console(OTHERS | before)
                code, out = self.restore(card)
                self.assertEqual(card.files, OTHERS | BACKUP)
                self.assertEqual(out.count("put back, read back identical"), len(BACKUP))
                self.assertIn(f"files put back and proven: {len(BACKUP)} of {len(BACKUP)}", out)
                self.assertEqual(code, 0, out)

    def test_order_of_the_list_does_not_matter(self):
        self.new_backup()
        self.write_list(reversed(self.read_list()))
        code, out = self.restore(Console(OTHERS))
        self.assertEqual(code, 0, out)

    def test_failed_transfer_is_never_called_identical(self):
        """One file fails, the others are restored; the card held nothing, another file or the same one before."""
        cases = [({"STOR": how}, "PUT FAILED") for how in ("refused", "broken", "dropped")]
        cases += [({"RETR": how}, "READ BACK FAILED") for how in ("refused", "broken", "dropped")]
        cases += [({"STOR": "refused", "RETR": "refused"}, "PUT FAILED")]
        for path in (EMPTY, MAIN):
            for before in ({}, {path: b"changed since"}, {path: BACKUP[path]}):
                for faults, message in cases:
                    with self.subTest(size=len(BACKUP[path]), before=[len(b) for b in before.values()], faults=faults):
                        self.assert_one_failed(path, before, faults, message)

    def test_transfer_wrongly_reported_as_complete_differs(self):
        for faults in ({"STOR": "short"}, {"STOR": "lost"}, {"RETR": "short"}):
            with self.subTest(faults=faults):
                self.assert_one_failed(MAIN, {MAIN: b"changed since"}, faults, "READ BACK DIFFERS")

    def assert_one_failed(self, path, before, faults, message):
        self.new_backup()
        card = Console(OTHERS | before, {(command, path): how for command, how in faults.items()})
        code, out = self.restore(card)
        name = path.replace(ID0, "<id>").replace(ID1, "<id>").lstrip("/")
        self.assertNotIn(f"{name}: put back", out)
        self.assertIn(f"{name}: {message}", out)
        self.assertEqual(out.count("read back identical"), len(BACKUP) - 1)
        self.assertIn("NOT RESTORED", out)
        self.assertEqual(code, 5, out)

    def test_all_transfers_refused_is_not_a_restore(self):
        for files in (BACKUP, {EMPTY: b""}):
            with self.subTest(files=len(files)):
                self.new_backup(files)
                code, out = self.restore(Console(OTHERS, {(c, p): "refused" for c in ("STOR", "RETR") for p in files}))
                self.assertNotIn("identical", out)
                self.assertEqual(code, 5, out)

    def test_read_back_of_another_day_does_not_count(self):
        self.new_backup()
        stub = self.root / "bin" / "date"
        stub.parent.mkdir()
        stub.write_text("#!/bin/sh\necho 120000\n", encoding="utf-8")
        stub.chmod(0o755)
        self.path = f"{stub.parent}:{self.path}"
        shutil.copytree(self.backup / "sdroot", self.backup / "restore-verify-120000")
        self.assert_nothing_written(1, "no new folder", Console(OTHERS, {("STOR", MAIN): "lost"}))

    def test_backup_that_does_not_match_its_list_is_not_written(self):
        def edit(change):
            def run():
                self.write_list(change(self.read_list()))
            return run
        cases = {
            "changed file": (4, lambda: self.local(MAIN).write_bytes(b"x")),
            "unreadable line": (4, edit(lambda lines: ["not a sha256 line"] + lines[1:])),
            "one file twice, another left out": (4, edit(lambda lines: [lines[1]] + lines[1:])),
            "file too many": (3, lambda: self.local(f"{BADGES}/more").write_bytes(b"x")),
            "file missing": (3, lambda: self.local(EMPTY).unlink()),
        }
        for case, (code, damage) in cases.items():
            with self.subTest(case=case):
                self.new_backup()
                damage()
                self.assert_nothing_written(code, "its")

    def test_backup_without_files_is_not_a_restore(self):
        self.new_backup({})
        self.assert_nothing_written(3, "holds no file")

    def test_file_that_changes_on_the_mac_during_the_run_differs(self):
        self.new_backup()
        code, out = self.restore(Console(OTHERS, on_store=lambda: self.local(EMPTY).write_bytes(b"changed")))
        self.assertIn("none: READ BACK DIFFERS", out)
        self.assertEqual(code, 5, out)

    def test_unreachable_console(self):
        self.new_backup()
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))      # taken but not listening: every connection is refused
            code, out = self.run_script(closed.getsockname()[1])
        self.assertIn("console not reachable over FTP: nothing written", out)
        self.assertEqual(code, 2)

    def test_folder_that_is_no_backup(self):
        self.new_backup()
        (self.backup / "encrypted.sha256").unlink()
        code, out = self.run_script(9)
        self.assertIn("no backup at that path", out)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
