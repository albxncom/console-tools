"""Tests of ftp_sync.py against a small FTP server on localhost that stands in for the console.

    python3 -I test_ftp_sync.py

The server keeps its files in a folder and speaks only what ftp_sync.py uses (LIST, RETR, STOR, RNFR, RNTO, DELE).
It can refuse a rename onto an existing file or every rename, damage an upload, or drop the connection after a
rename.
"""
import collections
import contextlib
import hashlib
import io
import os
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ftp_sync  # noqa: E402

ID0, ID1 = "a" * 32, "b" * 32
BASE = f"Nintendo 3DS/{ID0}/{ID1}/extdata/00000000"
FILES = {f"{x}/00000000/0000000{n}": hashlib.shake_256(f"{x}{n}".encode()).digest(3000 + 700 * n)
         for x in ftp_sync.EXTDATA for n in (1, 2, 3)}


class Console(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, root, rename_over=True, damage=None, drop=None, no_rename=False):
        """drop=("DELE", 1): the connection dies right after the first DELE was carried out."""
        super().__init__(("127.0.0.1", 0), Session)
        self.root, self.rename_over, self.damage, self.drop, self.no_rename = root, rename_over, damage, drop, no_rename
        self.log, self.sessions, self.done = [], 0, collections.Counter()


class Session(socketserver.StreamRequestHandler):
    def say(self, text):
        self.wfile.write((text + "\r\n").encode("utf-8"))

    def path(self, arg):
        return self.server.root / arg.lstrip("/")

    def dropped(self, command):
        self.server.done[command] += 1
        return self.server.drop == (command, self.server.done[command])

    def data(self):
        conn, _ = self.passive.accept()
        self.passive.close()
        return conn

    def handle(self):
        self.server.sessions += 1
        self.say("220 ready")
        source = None
        for raw in self.rfile:
            command, _, arg = raw.decode("utf-8").rstrip("\r\n").partition(" ")
            self.server.log.append(f"{command} {arg}".strip())
            if command in ("USER", "PASS"):
                self.say("230 in")
            elif command == "TYPE":
                self.say("200 ok")
            elif command == "PASV":
                self.passive = socket.create_server(("127.0.0.1", 0))
                port = self.passive.getsockname()[1]
                self.say(f"227 Entering Passive Mode (127,0,0,1,{port >> 8},{port & 255})")
            elif command == "LIST":
                target = self.path(arg)
                if not target.is_dir():
                    self.say("550 no such folder")
                    continue
                self.say("150 here")
                with self.data() as conn:
                    for p in sorted(target.iterdir()):
                        kind = "drwxr-xr-x" if p.is_dir() else "-rw-r--r--"
                        size = 0 if p.is_dir() else p.stat().st_size
                        conn.sendall(f"{kind} 1 3ds 3ds {size} Jan 01 2000 {p.name}\r\n".encode("utf-8"))
                self.say("226 done")
            elif command == "RETR":
                if not self.path(arg).is_file():
                    self.say("550 no such file")
                    continue
                self.say("150 here")
                with self.data() as conn:
                    conn.sendall(self.path(arg).read_bytes())
                self.say("226 done")
            elif command == "STOR":
                self.say("150 send")
                with self.data() as conn:
                    blob = b"".join(iter(lambda: conn.recv(65536), b""))
                if self.server.damage and self.server.damage in arg:
                    blob = blob[:-1] + bytes([blob[-1] ^ 1])
                self.path(arg).write_bytes(blob)
                if self.dropped("STOR"):
                    return
                self.say("226 stored")
            elif command == "RNFR":
                source = self.path(arg)
                self.say("350 to where" if source.is_file() else "550 no such file")
            elif command == "RNTO":
                if self.server.no_rename or (self.path(arg).exists() and not self.server.rename_over):
                    self.say("550 refused")
                    continue
                source.replace(self.path(arg))
                if self.dropped("RNTO"):
                    return
                self.say("250 renamed")
            elif command == "DELE":
                self.path(arg).unlink()
                if self.dropped("DELE"):
                    return
                self.say("250 deleted")
            elif command == "QUIT":
                self.say("221 bye")
                return
            else:
                self.say("502 not here")


class SyncTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="ftp-sync-test-")
        self.root = Path(self._tmp.name)
        self.card, self.mirror = self.root / "card", self.root / "mirror"
        for rel, blob in FILES.items():
            (self.card / BASE / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.card / BASE / rel).write_bytes(blob)
        (self.card / BASE / "000002ce" / "00000000").mkdir(parents=True)      # another extdata: never read
        (self.card / BASE / "000002ce" / "00000000" / "00000001").write_bytes(b"theme")
        (self.card / "Nintendo 3DS" / ("c" * 32) / ("d" * 32) / "extdata" / "00000000" / "00000098").mkdir(parents=True)
        self.server = None

    def tearDown(self):
        self.stop()
        os.environ.pop("CONSOLE_FTP", None)
        self._tmp.cleanup()

    def start(self, **options):
        self.stop()
        self.server = Console(self.card, **options)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        os.environ["CONSOLE_FTP"] = f"127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def run_sync(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = ftp_sync.main([args[0], "--mirror", str(self.mirror), "--env", str(self.root / "none.env"),
                                  *args[1:]])
        text = out.getvalue()
        self.assertNotIn("127.0.0.1", text, "the address is never printed")
        self.assertNotIn(ID0, text, "the ID folders are never printed")
        self.assertNotIn(ID1, text)
        return code, text

    def card_files(self):
        return {p.relative_to(self.card / BASE).as_posix(): p.read_bytes()
                for p in sorted((self.card / BASE).rglob("*")) if p.is_file()}

    def pulled(self, **options):
        self.start(**options)
        code, out = self.run_sync("pull")
        self.assertEqual(code, 0, out)
        # what save3ds --import does to one extdata: every file of it changes, and sizes change places
        self.new = {"0000165c/00000000/00000001": b"new index", "0000165c/00000000/00000002": FILES[
            "0000165c/00000000/00000003"][::-1], "0000165c/00000000/00000003": b"new small file"}
        for rel, blob in self.new.items():
            (self.mirror / BASE / rel).write_bytes(blob)

    def test_pull_reads_the_three_extdata_twice(self):
        self.start()
        code, out = self.run_sync("pull")
        self.assertEqual(code, 0, out)
        self.assertEqual({p.relative_to(self.mirror / BASE).as_posix(): p.read_bytes()
                          for p in (self.mirror / BASE).rglob("*") if p.is_file()}, FILES)
        self.assertIn("0000165c/00000000/00000002: 4400 bytes, two reads identical", out)
        self.assertEqual(sum(1 for line in self.server.log if line.startswith("RETR")), 2 * len(FILES))
        self.assertFalse([line for line in self.server.log if line.split()[0] in ("STOR", "DELE", "RNFR", "RNTO")])
        code, out = self.run_sync("status")
        self.assertEqual(code, 0, out)
        self.assertIn("9 files, 0 changed", out)
        self.assertIn("backup: 6 files of 000014d1 and 0000165c as pulled", out)
        code, out = self.run_sync("pull")
        self.assertEqual(code, 2, out)
        self.assertIn("pull needs a new folder", out)

    def test_pull_keeps_a_backup_with_a_sha256_list(self):
        self.start()
        code, out = self.run_sync("pull")
        self.assertEqual(code, 0, out)
        backup = self.mirror / "backup" / "sdroot"
        kept = [p for p in sorted(backup.rglob("*")) if p.is_file()]
        replaced = {rel: blob for rel, blob in FILES.items() if not rel.startswith("00000098")}
        self.assertEqual(len(replaced), 6)
        self.assertEqual({p.relative_to(backup / BASE).as_posix(): p.read_bytes() for p in kept}, replaced,
                         "the two extdata this tool replaces, not the one that holds the active layout")
        self.assertFalse([p for p in kept if p.stat().st_mode & 0o222], "the backup's files are read-only")
        lines = (self.mirror / "backup" / "encrypted.sha256").read_text("utf-8").splitlines()
        self.assertEqual(lines, [f"{hashlib.sha256(blob).hexdigest()}  ./{BASE}/{rel}"
                                 for rel, blob in sorted(replaced.items())], "the list shasum -c reads")
        check = subprocess.run(["shasum", "-a", "256", "-c", str(self.mirror / "backup" / "encrypted.sha256")],
                               cwd=backup, capture_output=True, text=True)
        self.assertEqual((check.returncode, check.stdout.count(": OK")), (0, 6), check.stdout + check.stderr)

    def spoil_backup(self, rel, blob):
        path = self.mirror / "backup" / "sdroot" / BASE / rel
        path.chmod(0o644)
        path.unlink() if blob is None else path.write_bytes(blob)

    def test_push_needs_the_backup_of_exactly_what_was_pulled(self):
        for blob, message in ((b"not the pulled file", "0000165c/00000000/00000002: the backup copy is not the file "
                               "that was pulled"), (None, "0000165c/00000000/00000002: missing in the backup")):
            self.tearDown()
            self.setUp()
            self.pulled()
            self.spoil_backup("0000165c/00000000/00000002", blob)
            before, sessions = self.card_files(), self.server.sessions
            for command in (("push", "--write"), ("restore", "--write")):
                code, out = self.run_sync(*command)
                self.assertEqual(code, 2, out)
                self.assertIn(message, out)
                self.assertIn("nothing was sent", out)
            self.assertEqual(self.server.sessions, sessions, "refused before any connection")
            self.assertEqual(self.card_files(), before)
            code, out = self.run_sync("status")
            self.assertEqual(code, 1, out)

    def test_push_without_write_stays_offline(self):
        self.pulled()
        before, sessions = self.card_files(), self.server.sessions
        code, out = self.run_sync("push")
        self.assertEqual(code, 0, out)
        self.assertIn("changed: 0000165c/00000000/00000002 (4400 -> 5100 bytes)", out)
        self.assertIn("Dry run: 3 file(s) would replace the console's; the console was not contacted.", out)
        self.assertEqual(self.server.sessions, sessions)
        self.assertEqual(self.card_files(), before)

    def check_pushed(self, out):
        self.assertIn("Pushed and proven: 3 file(s).", out)
        self.assertEqual(self.card_files(), FILES | self.new | {"000002ce/00000000/00000001": b"theme"})
        code, out = self.run_sync("status")
        self.assertEqual(code, 0, out)
        self.assertIn("0 changed", out)

    def test_push_uploads_all_then_renames_then_reads_back(self):
        self.pulled()
        del self.server.log[:]
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 0, out)
        self.check_pushed(out)
        writes = [line.split()[0] for line in self.server.log if line.split()[0] in ("STOR", "RNTO", "DELE")]
        self.assertEqual(writes, ["STOR"] * 3 + ["RNTO"] * 3, "every upload is proven before the first rename")
        stored = [line for line in self.server.log if line.startswith("STOR")]
        self.assertTrue(all(line.endswith(".new") for line in stored), stored)

    def test_push_when_the_server_does_not_rename_onto_a_file(self):
        self.pulled(rename_over=False)
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 0, out)
        self.check_pushed(out)

    def test_a_damaged_upload_stops_before_anything_is_replaced(self):
        self.pulled(damage="00000002.new")
        before = self.card_files()
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 2, out)
        self.assertIn("0000165c/00000000/00000002: the upload reads back differently.", out)
        self.assertEqual(self.card_files(), before, "originals untouched, no temporary file left")

    def test_a_file_changed_on_the_console_since_the_pull_is_not_replaced(self):
        self.pulled()
        (self.card / BASE / "0000165c/00000000/00000003").write_bytes(b"HOME saved a layout in between")
        before = self.card_files()
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 2, out)
        self.assertIn("0000165c/00000000/00000003: the console's file is not the one that was pulled.", out)
        self.assertEqual(self.card_files(), before)

    def test_nothing_is_pushed_onto_a_console_that_moved_on_since_the_pull(self):
        self.start()
        code, out = self.run_sync("pull")
        self.assertEqual(code, 0, out)
        (self.mirror / BASE / "000014d1/00000000/00000002").write_bytes(b"one new file")
        for rel, blob, message in (("000014d1/00000000/00000003", b"HOME wrote this one", "000014d1/00000000/00000003: "
                                    "the console's file is not the one that was pulled."),
                                   ("000014d1/00000000/00000004", b"a new file", "000014d1/00000000/00000004: new on "
                                    "the console since the pull."),
                                   ("00000098/00000000/00000002", b"HOME ran since the pull", "00000098/00000000/"
                                    "00000002: the console's file is not the one that was pulled.")):
            old = (self.card / BASE / rel).read_bytes() if (self.card / BASE / rel).exists() else None
            (self.card / BASE / rel).write_bytes(blob)
            before = self.card_files()
            code, out = self.run_sync("push", "--write")
            self.assertEqual(code, 2, out)
            self.assertIn(message, out)
            self.assertEqual(self.card_files(), before)
            (self.card / BASE / rel).write_bytes(old) if old is not None else (self.card / BASE / rel).unlink()
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("Pushed and proven: 1 file(s).", out)

    def test_a_server_without_rename_keeps_the_old_files(self):
        self.pulled(no_rename=True)
        before = self.card_files()
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 2, out)
        self.assertIn("The push stopped while renaming", out)
        after = self.card_files()
        self.assertEqual({rel: blob for rel, blob in after.items() if ".new" not in rel}, before, "no old file deleted")

    def interrupted(self, message, **options):
        self.pulled(**options)
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 2, out)
        self.assertIn(message, out)
        state = self.card_files()
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 0, out)
        self.check_pushed(out)
        return state, out

    def test_an_interrupted_push_is_finished_by_running_it_again(self):
        state, out = self.interrupted("0 of 3 file(s) were confirmed in place, so the extdata on the console may be "
                                      "INCOMPLETE", drop=("RNTO", 1))
        self.assertEqual(state["0000165c/00000000/00000001"], b"new index", "one rename did happen")
        self.assertIn("0000165c/00000000/00000001: already in place", out)
        self.assertEqual(out.count("removed a temporary file left by an earlier push"), 2)

    def test_a_push_interrupted_after_the_old_file_was_deleted_is_finished_too(self):
        state, out = self.interrupted("may be INCOMPLETE", rename_over=False, drop=("DELE", 1))
        self.assertNotIn("0000165c/00000000/00000001", state, "the worst moment: old file gone, new one not renamed")
        self.assertIn("0000165c/00000000/00000001.new2", state)
        self.assertEqual(out.count("removed a temporary file left by an earlier push"), 3)

    def test_a_push_interrupted_while_uploading_replaced_nothing(self):
        state, out = self.interrupted("The push stopped while uploading", drop=("STOR", 2))
        self.assertEqual({rel: blob for rel, blob in state.items() if ".new" not in rel},
                         FILES | {"000002ce/00000000/00000001": b"theme"})

    def test_a_mirror_is_pushed_once(self):
        self.pulled()
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 0, out)
        self.check_pushed(out)
        (self.mirror / BASE / "0000165c/00000000/00000003").write_bytes(b"a second change")
        before, sessions = self.card_files(), self.server.sessions
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 2, out)
        self.assertIn("This mirror was already pushed", out)
        self.assertIn("1 changed since the push", out)
        self.assertEqual(self.server.sessions, sessions)
        self.assertEqual(self.card_files(), before)

    def test_restore_puts_the_pulled_files_back(self):
        self.pulled(rename_over=False)
        original = self.card_files()
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 0, out)
        sessions = self.server.sessions
        code, out = self.run_sync("restore")
        self.assertEqual(code, 0, out)
        self.assertIn("the console was not contacted", out)
        self.assertEqual(self.server.sessions, sessions)
        self.assertNotEqual(self.card_files(), original)

        code, out = self.run_sync("restore", "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("3 file(s) on the console are as pulled", out)
        self.assertIn("Restored and proven: 3 file(s) put back", out)
        self.assertEqual(self.card_files(), original)
        code, out = self.run_sync("restore", "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("Restored and proven: 0 file(s) put back", out)
        code, out = self.run_sync("push", "--write")     # the change is still in the mirror and can go out again
        self.assertEqual(code, 0, out)
        self.check_pushed(out)

    def test_the_extdata_with_the_active_layout_is_never_written(self):
        self.pulled()
        live = "00000098/00000000/00000002"
        (self.mirror / BASE / live).write_bytes(b"an active layout made on the Mac")
        before, sessions = self.card_files(), self.server.sessions
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 2, out)
        self.assertIn(f"{live}: changed in the mirror, but 00000098 holds the active layout and is never sent", out)
        self.assertEqual(self.server.sessions, sessions)
        self.assertEqual(self.card_files(), before)
        self.assertEqual(self.run_sync("status")[0], 1)

        (self.mirror / BASE / live).write_bytes(FILES[live])
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 0, out)
        (self.card / BASE / live).write_bytes(b"HOME loaded a layout and wrote its SD half")
        del self.server.log[:]
        code, out = self.run_sync("restore", "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("Restored and proven: 3 file(s) put back", out)
        self.assertEqual(self.card_files(), before | {live: b"HOME loaded a layout and wrote its SD half"})
        self.assertFalse([line for line in self.server.log if "00000098" in line], "restore does not even read it")

    def test_restore_after_a_push_that_stopped_at_the_worst_moment(self):
        self.pulled(rename_over=False, drop=("DELE", 1))
        original = self.card_files()
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 2, out)
        self.assertIn("restore --mirror", out)
        self.assertNotIn("0000165c/00000000/00000001", self.card_files())
        code, out = self.run_sync("restore", "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("Restored and proven: 1 file(s) put back", out)
        self.assertEqual(self.card_files(), original, "the old file is back and no temporary file is left")

    def test_the_address_comes_from_the_env_file_when_the_environment_has_none(self):
        self.start()
        (self.root / "none.env").write_text(f"OTHER=1\nCONSOLE_FTP={os.environ.pop('CONSOLE_FTP')}\n", "utf-8")
        code, out = self.run_sync("pull")
        self.assertEqual(code, 0, out)
        (self.root / "none.env").unlink()
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 0, out)       # nothing changed: no connection needed
        (self.mirror / BASE / "0000165c/00000000/00000001").write_bytes(b"x")
        code, out = self.run_sync("push", "--write")
        self.assertEqual(code, 2, out)
        self.assertIn("CONSOLE_FTP is not set to HOST:PORT", out)


if __name__ == "__main__":
    unittest.main()
