"""Tests of deliver_to.sh (and the ftpx.py it calls) against a small FTP server on localhost that stands in for the
console.

    python3 -I test_deliver_to.py

Both scripts are copied into a temporary folder with a .env of their own that names the local server, so no run can
reach the console of the repo's .env. The server keeps its card in memory, prints LIST rows in the form of ftpd's
source (FtpSession::fillDirent) and finds files as FAT does, capitals ignored: a STOR replaces what it finds.
"""
import os
import shutil
import socket
import socketserver
import subprocess
import tempfile
import threading
import unicodedata
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD, NEW = b"the clean copy on the card", b"another dump under the same name"


class Console(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, files, rows=(), unlisted=(), size_answer=None, fail=None, folders=("a folder",)):
        """rows: extra raw LIST rows; unlisted: names LIST leaves out; size_answer: a fixed answer to SIZE;
        fail: (command, "refused" or "broken"), a transfer refused at once or reported as failed at its end."""
        super().__init__(("127.0.0.1", 0), Session)
        self.files, self.rows, self.unlisted = dict(files), rows, unlisted
        self.size_answer, self.fail, self.folders, self.log = size_answer, fail, folders, []

    def find(self, path):
        """The name on the card that a path under /games means, or None."""
        name = path.removeprefix("/games/")
        return next((n for n in self.files if n.upper() == name.upper()), None)

    def listing(self):
        for i, (name, blob) in enumerate(self.files.items()):
            if name not in self.unlisted:
                date = "Jan  1 1970" if i % 2 else "Dec 24 18:05"
                yield f"-rw-rw-rw- 1 3DS 3DS {len(blob)} {date} {name}"
        for name in self.folders:
            yield f"drwxrwxrwx 1 3DS 3DS 0 Jan  1 1970 {name}"
        yield from self.rows


class Session(socketserver.StreamRequestHandler):
    def say(self, text):
        self.wfile.write((text + "\r\n").encode("utf-8"))

    def data(self):
        conn, _ = self.passive.accept()
        self.passive.close()
        return conn

    def handle(self):
        card = self.server
        self.say("220 ready")
        for raw in self.rfile:
            command, _, arg = raw.decode("utf-8").rstrip("\r\n").partition(" ")
            arg = arg.replace("//", "/")      # as ftpd does (buildPath)
            card.log.append(command)
            if command in ("USER", "PASS"):
                self.say("230 in")
            elif command == "TYPE":
                self.say("200 ok")
            elif command == "PASV":
                self.passive = socket.create_server(("127.0.0.1", 0))
                port = self.passive.getsockname()[1]
                self.say(f"227 Entering Passive Mode (127,0,0,1,{port >> 8},{port & 255})")
            elif card.fail == (command, "refused"):
                self.passive.close()
                self.say("450 refused")
            elif command == "LIST" and arg.rstrip("/") == "/games":
                self.say("150 here")
                with self.data() as conn:
                    conn.sendall("".join(row + "\r\n" for row in card.listing()).encode("utf-8"))
                self.say("226 done")
            elif command == "SIZE":
                name = card.find(arg)
                self.say(card.size_answer or ("550 No such file" if name is None else f"213 {len(card.files[name])}"))
            elif command == "STOR":
                self.say("150 send")
                with self.data() as conn:
                    blob = b"".join(iter(lambda: conn.recv(65536), b""))
                card.files[card.find(arg) or arg.removeprefix("/games/")] = blob
                self.say("426 broken" if card.fail == (command, "broken") else "226 stored")
            elif command == "RETR" and card.find(arg) is not None:
                self.say("150 here")
                with self.data() as conn:
                    conn.sendall(card.files[card.find(arg)])
                self.say("426 broken" if card.fail == (command, "broken") else "226 done")
            elif command == "QUIT":
                self.say("221 bye")
                return
            else:
                if command == "LIST":
                    self.passive.close()
                self.say("550 not here")


class DeliverTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="deliver-to-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.tool, self.local = self.root / "3ds-ftp", self.root / "local"
        self.tool.mkdir()
        self.local.mkdir()
        for name in ("deliver_to.sh", "ftpx.py"):
            shutil.copy(HERE / name, self.tool / name)

    def deliver(self, card, *names, **options):
        """Run the script against this card; returns (exit code, output)."""
        threading.Thread(target=card.serve_forever, args=(0.01,), daemon=True).start()
        try:
            return self.run_script(card.server_address[1], *names, **options)
        finally:
            card.shutdown()
            card.server_close()

    def run_script(self, port, *names, folder="/games", blob=NEW):
        for name in names:
            (self.local / name).parent.mkdir(exist_ok=True)
            (self.local / name).write_bytes(blob)
        (self.root / ".env").write_text(f"CONSOLE_FTP=127.0.0.1:{port}\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "CONSOLE_FTP_TAIL"}
        env["TMPDIR"] = str(self.root)
        run = subprocess.run(["/bin/bash", str(self.tool / "deliver_to.sh"), folder, *names], cwd=self.local, env=env,
                             stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        out = (run.stdout + run.stderr).decode("utf-8", "replace")
        self.assertNotIn("127.0.0.1", out, "the address is never printed")
        return run.returncode, out

    def assert_refused(self, existing, sent, **options):
        """`existing` is on the card; delivering `sent` must leave the card byte for byte as it is."""
        card = Console({"first.nds": b"1", existing: OLD}, **options)
        before = dict(card.files)
        _, out = self.deliver(card, sent)
        self.assertEqual(card.files, before, "the card changed")
        self.assertNotIn("STOR", card.log)
        return out

    def test_new_file_is_sent_and_read_back(self):
        for name in ("plain.nds", "Moss & Fern's Día (Europe) [b].nds", "-dash.nds", "before.txt"):
            for folder in ("/games", "/games/"):
                with self.subTest(name=name, folder=folder):
                    card = Console({"other.nds": OLD})
                    code, out = self.deliver(card, name, folder=folder)
                    self.assertEqual(card.files, {"other.nds": OLD, name: NEW})
                    self.assertIn(f"{name}: read back identical ({len(NEW)} bytes", out)
                    self.assertEqual(code, 0)

    def test_existing_name_is_not_replaced(self):
        for name in ("plain.nds", "Moss Garden Story.nds", "Moss Garden (Europe) [b].nds", "Moss & Fern.nds",
                     "Fern's Garden.nds", "Jardín Añil.nds", " leading.nds", "two  spaces.nds", "trailing ",
                     "*.nds", "back\\slash.nds"):
            with self.subTest(name=name):
                self.assertIn(f"{name}: already in /games, not replaced", self.assert_refused(name, name))

    def test_name_that_differs_only_in_capitals_is_the_same_file(self):
        for existing, sent in (("Moss Garden.nds", "MOSS garden.NDS"), ("Jardín.nds", "JARDÍN.nds")):
            with self.subTest(sent=sent):
                self.assertIn("already in /games", self.assert_refused(existing, sent))

    def test_accent_spelled_as_two_characters_is_the_same_name(self):
        composed = unicodedata.normalize("NFC", "Jardín.nds")
        self.assertIn("already in /games", self.assert_refused(composed, unicodedata.normalize("NFD", composed)))

    def test_folder_of_that_name_is_not_written_to(self):
        self.assertIn("already in /games", self.assert_refused("x.nds", "a folder"))

    def test_part_of_a_longer_name_is_another_file(self):
        for name in ("Moss", "Garden.nds", "Moss Garden"):
            with self.subTest(name=name):
                card = Console({"Moss Garden.nds": OLD})
                _, out = self.deliver(card, name)
                self.assertEqual(card.files, {"Moss Garden.nds": OLD, name: NEW})
                self.assertIn(f"{name}: read back identical", out)

    def test_same_name_twice_in_one_call_is_sent_once(self):
        card = Console({})
        _, out = self.deliver(card, "Moss Garden.nds", "b/Moss Garden.nds")
        self.assertEqual(card.log.count("STOR"), 1)
        self.assertIn("already in /games", out)

    def test_unreadable_listing_sends_nothing(self):
        for row in ("12-24-26  06:05PM  26 Moss Garden.nds", "Moss Garden.nds", "total 3", "",
                    "-rw-rw-rw- 1 3DS 26 Dec 24 18:05 Moss Garden.nds", "-rw-rw-rw- 1 3DS 3DS 26 Dec 24 18:05 "):
            with self.subTest(row=row):
                card = Console({"plain.nds": OLD}, rows=[row])
                code, out = self.deliver(card, "new.nds", "plain.nds")
                self.assertEqual(card.files, {"plain.nds": OLD})
                self.assertNotIn("STOR", card.log)
                self.assertIn("nothing sent", out)
                self.assertEqual(code, 3)

    def test_file_the_listing_leaves_out_is_not_replaced(self):
        out = self.assert_refused("Moss Garden.nds", "Moss Garden.nds", unlisted=["Moss Garden.nds"])
        self.assertIn("already in /games", out)

    def test_no_clear_answer_sends_nothing(self):
        for answer in ("502 not implemented", "450 busy"):
            with self.subTest(answer=answer):
                self.assertIn("no clear answer", self.assert_refused("x.nds", "new.nds", size_answer=answer))

    def test_failed_transfer_is_never_called_identical(self):
        for command, message in (("STOR", "SEND FAILED"), ("RETR", "READ BACK FAILED")):
            for how in ("refused", "broken"):
                for blob in (b"", NEW):
                    with self.subTest(command=command, how=how, size=len(blob)):
                        _, out = self.deliver(Console({}, fail=(command, how)), "new.nds", blob=blob)
                        self.assertNotIn("identical", out)
                        self.assertIn(f"new.nds: {message}", out)

    def test_file_of_zero_bytes_is_sent_and_read_back(self):
        card = Console({})
        _, out = self.deliver(card, "empty.nds", blob=b"")
        self.assertEqual(card.files, {"empty.nds": b""})
        self.assertIn("empty.nds: read back identical (0 bytes", out)

    def test_empty_folder_takes_a_file(self):
        card = Console({}, folders=())
        code, out = self.deliver(card, "new.nds")
        self.assertEqual(card.files, {"new.nds": NEW})
        self.assertIn("new.nds: read back identical", out)
        self.assertEqual(code, 0)

    def test_missing_folder_sends_nothing(self):
        card = Console({"plain.nds": OLD})
        code, out = self.deliver(card, "new.nds", folder="/absent")
        self.assertEqual(card.files, {"plain.nds": OLD})
        self.assertNotIn("STOR", card.log)
        self.assertIn("nothing sent", out)
        self.assertEqual(code, 2)

    def test_unreachable_console_sends_nothing(self):
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))      # taken but not listening: every connection is refused
            code, out = self.run_script(closed.getsockname()[1], "new.nds")
        self.assertIn("console not reachable over FTP: nothing sent", out)
        self.assertEqual(code, 2)

    def test_final_listing_shows_whole_names(self):
        name = "Moss Garden and the Very Long Way Home " + "x" * 120 + ".nds"
        _, out = self.deliver(Console({name: OLD}), "new.nds")
        self.assertIn(f"\n{len(OLD)} {name}\n", out)


if __name__ == "__main__":
    unittest.main()
