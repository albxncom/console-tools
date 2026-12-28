# /// script
# requires-python = ">=3.10"
# dependencies = ["segno>=1.6.6"]
# ///
"""Tests of install.py: a temporary folder of made-up files, the server on 127.0.0.1.

    uv run test_install.py
"""
import contextlib
import hashlib
import http.client
import io
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote, urlsplit

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import install

DATA = hashlib.shake_256(b"cia").digest(3 * install.CHUNK + 1234)   # several chunks and a rest
ODD_NAME = "Käse & Brot #2 100%.cia"
LOCAL = ["--host", "127.0.0.1"]


def until(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("waited too long")
        time.sleep(0.01)


def ask(address, method="GET", path=None, **headers):
    """(status, headers, body) of one request, the path sent exactly as given."""
    url = urlsplit(address)
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
    try:
        connection.request(method, path or url.path, headers=headers)
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


class Folder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "cias"
        self.root.mkdir()
        # the tests never read the repo's .env or the caller's settings
        self.env = Path(temp.name) / ".env"
        for patch in (mock.patch.object(install, "ENV_FILE", self.env),
                      mock.patch.object(install, "SETTLE", 0.1), mock.patch.dict(os.environ)):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("N3DS_LIBRARY_DIR", None)

    def add(self, *names, data=DATA):
        for name in names:
            (self.root / name).write_bytes(data)
        return self.root / names[-1]


class Choice(Folder):
    def setUp(self):
        super().setUp()
        self.add("Star Farm (Europe).cia", "Star Farm 2 (Europe).cia", "Moon Golf.CIA", ".Star hidden.cia", "Star.txt")
        (self.root / "Star folder.cia").mkdir()
        self.add("Star folder.cia/Star inside.cia")

    def run_main(self, *argv):
        """Exit code and stdout of a run that must not serve."""
        out = io.StringIO()
        with mock.patch.object(install, "Server", side_effect=AssertionError("it serves")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                code = install.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue()

    def test_no_match(self):
        self.assertEqual(self.run_main("--dir", str(self.root), "zzz"), (2, "no match\n"))

    def test_several_matches_are_listed(self):
        self.assertEqual(self.run_main("--dir", str(self.root), "star"),
                         (2, "Star Farm (Europe).cia\nStar Farm 2 (Europe).cia\n"))

    def test_without_a_word_every_cia_is_listed(self):
        self.assertEqual(self.run_main("--dir", str(self.root)),
                         (0, "Moon Golf.CIA\nStar Farm (Europe).cia\nStar Farm 2 (Europe).cia\n"))

    def test_one_match(self):
        for words, name in ((["MOON"], "Moon Golf.CIA"), (["2", "farm"], "Star Farm 2 (Europe).cia")):
            self.assertEqual([p.name for p in install.find(self.root, words)], [name])

    def test_an_accent_matches_in_both_spellings(self):
        self.add("Cafe\u0301.cia")
        self.assertEqual(len(install.find(self.root, ["CAF\u00c9"])), 1)

    def test_the_folder_comes_from_the_flag_then_the_environment_then_the_env_file(self):
        self.assertEqual(self.run_main("zzz"), (2, ""))   # no folder at all
        self.env.write_text(f"OTHER=1\nN3DS_LIBRARY_DIR={self.root}\n", "utf-8")
        self.assertEqual(self.run_main("zzz"), (2, "no match\n"))
        os.environ["N3DS_LIBRARY_DIR"] = str(self.root / "missing")
        self.assertEqual(self.run_main("zzz"), (2, ""))
        self.assertEqual(self.run_main("zzz", "--dir", str(self.root)), (2, "no match\n"))

    def test_all_addresses_at_once_are_refused(self):
        self.assertEqual(self.run_main("--dir", str(self.root), "--host", "0.0.0.0", "moon"), (2, ""))


class Requests(Folder):
    def setUp(self):
        super().setUp()
        self.add("Other.cia", data=b"other")
        self.log = io.StringIO()
        redirect = contextlib.redirect_stderr(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.serve(self.add("Game.cia"))

    def serve(self, file):
        self.server = install.Server(file, "127.0.0.1")
        serving = self.server.serving()
        serving.__enter__()
        self.addCleanup(serving.__exit__, None, None, None)

    def test_get(self):
        status, headers, body = ask(self.server.address)
        self.assertEqual((status, headers["Content-Length"], headers["Accept-Ranges"]), (200, str(len(DATA)), "bytes"))
        self.assertEqual(body, DATA)

    def test_head(self):
        status, headers, body = ask(self.server.address, "HEAD")
        self.assertEqual((status, headers["Content-Length"], headers["Accept-Ranges"], body),
                         (200, str(len(DATA)), "bytes", b""))
        until(lambda: self.log.getvalue())
        self.assertFalse(self.server.delivered)

    def test_ranges(self):
        size = len(DATA)
        for header, start, end in (("bytes=5-9", 5, 10), ("bytes=700000-", 700000, size), ("bytes=-7", size - 7, size),
                                   ("bytes=0-0", 0, 1), (f"bytes=9-{size * 2}", 9, size),
                                   (f"bytes=-{size * 2}", 0, size)):
            with self.subTest(header):
                status, headers, body = ask(self.server.address, Range=header)
                self.assertEqual((status, headers["Content-Length"], headers["Content-Range"]),
                                 (206, str(end - start), f"bytes {start}-{end - 1}/{size}"))
                self.assertEqual(body, DATA[start:end])

    def test_unsatisfiable_ranges(self):
        for header in (f"bytes={len(DATA)}-", "bytes=-0"):
            with self.subTest(header):
                status, headers, body = ask(self.server.address, Range=header)
                self.assertEqual((status, headers["Content-Range"], body), (416, f"bytes */{len(DATA)}", b""))

    def test_an_unusable_range_gets_the_whole_file(self):
        for header in ("bytes=-", "bytes=9-5", "bytes=0-1,3-4", "lines=1-2", "bytes=" + "9" * 5000 + "-"):
            with self.subTest(header[:20]):
                status, _, body = ask(self.server.address, Range=header)
                self.assertEqual((status, body == DATA), (200, True))

    def test_other_paths(self):
        for path in ("/", "//Game.cia", "/Other.cia", "/game.cia", "/Game.cia?x=1", "/Game.cia/", "/../Game.cia",
                     "/x/../Game.cia", "/%2e%2e/cias/Other.cia", "/../cias/Other.cia"):
            with self.subTest(path):
                self.assertEqual(ask(self.server.address, path=path)[0::2], (404, b""))

    def test_other_methods(self):
        for method in ("POST", "PUT", "DELETE", "OPTIONS", "BREW"):
            with self.subTest(method):
                status, headers, _ = ask(self.server.address, method)
                self.assertEqual((status, headers["Allow"]), (405, "GET, HEAD"))

    def test_an_odd_name_round_trips_through_the_address(self):
        self.serve(self.add(ODD_NAME, data=b"odd"))
        url = urlsplit(self.server.address)
        self.assertRegex(url.path, r"^/[A-Za-z0-9%._~-]+$")
        self.assertEqual((url.query, url.fragment, unquote(url.path)), ("", "", "/" + ODD_NAME))
        self.assertEqual(ask(self.server.address)[0::2], (200, b"odd"))

    def test_one_line_per_request(self):
        ask(self.server.address, "HEAD")
        until(lambda: self.log.getvalue().count("\n") == 1)
        ask(self.server.address, Range="bytes=5-9")
        until(lambda: self.log.getvalue().count("\n") == 2)
        ask(self.server.address, path="/x", Range="bytes=\x1b[2J")   # nothing of the client's reaches the terminal raw
        until(lambda: self.log.getvalue().count("\n") == 3)
        lines = self.log.getvalue().splitlines()
        self.assertRegex(lines[0], r"^HEAD 200 0 bytes \d+\.\d s$")
        self.assertRegex(lines[1], r"^GET bytes=5-9 206 5 bytes \d+\.\d s$")
        self.assertRegex(lines[2], r"^GET bytes=\?\[2J 404 0 bytes \d+\.\d s$")

    def test_a_file_that_cannot_be_read_is_an_error(self):
        (self.root / "Game.cia").unlink()
        self.assertEqual(ask(self.server.address)[0], 500)
        self.assertFalse(self.server.delivered)


class Run(Folder):
    """main() from the choice to its end, in a thread."""

    def start(self, *argv, grace=0.3):
        self.out, self.err, self.code = io.StringIO(), io.StringIO(), None
        for redirect in (contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.err)):
            redirect.__enter__()
            self.addCleanup(redirect.__exit__, None, None, None)

        def run():
            self.code = install.main(["--dir", str(self.root), *LOCAL, *argv], grace=grace)

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        until(lambda: "http://" in self.out.getvalue() and self.out.getvalue().endswith("server.\n"))
        return re.search(r"^http://\S+$", self.out.getvalue(), re.MULTILINE).group()

    def request(self, address, wanted=None):
        """The raw connection of a request that was just sent."""
        url = urlsplit(address)
        client = socket.create_connection((url.hostname, url.port), timeout=5)
        self.addCleanup(client.close)
        header = f"Range: {wanted}\r\n" if wanted else ""
        client.sendall(f"GET {url.path} HTTP/1.1\r\n{header}\r\n".encode())
        return client

    def hang_up_early(self, address, wanted=None):
        """A client that reads 1000 bytes of the body and closes the connection. Not http.client: it reads ahead."""
        client = self.request(address, wanted)
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += client.recv(1)
        self.assertEqual(len(client.recv(1000, socket.MSG_WAITALL)), 1000)
        client.close()

    def ended(self, seconds=5):
        self.thread.join(seconds)
        return not self.thread.is_alive()

    def test_it_ends_after_a_delivery_and_not_before(self):
        self.add("Game.cia")
        address = self.start("game")
        ask(address, "HEAD")
        ask(address, Range="bytes=0-99")
        self.assertFalse(self.ended(1))
        began = time.monotonic()
        self.assertEqual(ask(address)[2], DATA)
        self.assertTrue(self.ended())
        self.assertGreaterEqual(time.monotonic() - began, 0.3)
        self.assertEqual(self.code, 0)

    def test_an_aborted_download_is_no_delivery(self):
        with open(self.add("Game.cia"), "r+b") as file:
            file.truncate(64 * 1024 * 1024)   # more than the sockets hold
        address = self.start("game", "--wait", "0.02")
        self.hang_up_early(address)
        until(lambda: "GET 200" in self.err.getvalue())
        self.assertFalse(self.ended(0.7))   # longer than the grace, shorter than --wait
        self.assertTrue(self.ended())
        self.assertEqual(self.code, 1)

    def test_a_client_that_hangs_up_on_bytes_already_sent_is_no_delivery(self):
        for size in (5000, 100_000, 300_000, 700_000, 1_300_000):   # the smaller ones fit into the buffers whole
            with self.subTest(size):
                self.add("Game.cia", data=bytes(size))
                address = self.start("game", "--wait", "0.01")
                self.hang_up_early(address)
                self.assertTrue(self.ended())
                self.assertEqual(self.code, 1)

    def test_a_hang_up_that_overtakes_the_bytes_is_no_delivery(self):
        self.add("Game.cia", data=bytes(1000))
        gone = threading.Event()
        send = install.Handler.send_part

        def send_later(handler, *part):
            gone.wait(5)
            time.sleep(0.05)
            send(handler, *part)

        with mock.patch.object(install.Handler, "send_part", send_later):
            client = self.request(self.start("game", "--wait", "0.01"))
            self.assertIn(b"200", client.recv(4096))
            client.close()
            gone.set()
            self.assertTrue(self.ended())
        self.assertEqual(self.code, 1)

    def test_a_client_that_waits_for_the_server_to_close_is_served_too(self):
        self.add("Game.cia")
        with mock.patch.object(install, "HANG_UP", 0.2):
            client = self.request(self.start("game"))
            answer = b"".join(iter(lambda: client.recv(65536), b""))
            client.close()
            self.assertTrue(answer.endswith(DATA))
            self.assertTrue(self.ended())
        self.assertEqual(self.code, 0)

    def test_the_tail_alone_is_no_delivery(self):
        self.add("Game.cia")
        address = self.start("game", "--wait", "0.02")
        ask(address, Range="bytes=-1")
        self.assertFalse(self.ended(0.7))
        self.assertTrue(self.ended())
        self.assertEqual(self.code, 1)

    def test_ranges_add_up_to_a_delivery(self):
        self.add("Game.cia")
        address = self.start("game")
        for wanted in ("bytes=-1000", "bytes=0-99999", "bytes=200000-"):
            ask(address, Range=wanted)
        self.hang_up_early(address, "bytes=100000-199999")
        self.assertFalse(self.ended(0.7))   # 100000 to 199999 is still missing
        ask(address, Range="bytes=90000-199999")
        self.assertTrue(self.ended())
        self.assertEqual(self.code, 0)

    def test_a_running_request_holds_the_end_back(self):
        with open(self.add("Game.cia"), "r+b") as file:
            file.truncate(64 * 1024 * 1024)
        address = self.start("game")
        url = urlsplit(address)
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
        connection.request("GET", url.path)
        response = connection.getresponse()
        ask(address, Range="bytes=-1")
        self.assertFalse(self.ended(1))
        self.assertEqual(len(response.read()), 64 * 1024 * 1024)
        connection.close()
        self.assertTrue(self.ended())
        self.assertEqual(self.code, 0)

    def test_it_ends_when_nobody_asks(self):
        self.add("Game.cia")
        self.start("game", "--wait", "0.005")
        self.assertTrue(self.ended())
        self.assertEqual(self.code, 1)

    def test_png(self):
        self.add("Game.cia")
        picture = self.root / "code"
        self.start("game", "--wait", "0.005", "--png", str(picture))
        data = picture.read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", data[16:24])
        self.assertEqual(width, height)
        self.assertGreaterEqual(width, 600)
        self.assertTrue(self.ended())

    def test_open_hands_a_png_to_the_viewer(self):
        self.add("Game.cia")
        seen = []
        with mock.patch.object(install, "show", lambda picture: seen.append(picture.read_bytes()[:4])):
            self.start("game", "--wait", "0.005", "--open")
            self.assertTrue(self.ended())
        self.assertEqual(seen, [b"\x89PNG"])

    def test_the_printed_code_is_the_address_dark_on_light(self):
        self.add(ODD_NAME)
        address = self.start("brot", "--wait", "0.005")
        self.assertTrue(self.ended())
        rows = []
        for line in self.out.getvalue().split(address)[0].splitlines():
            blocks = re.fullmatch("\033\\[38;5;16;48;5;231m([ ▀▄█]+)\033\\[0m", line).group(1)
            rows += [[c in "▀█" for c in blocks], [c in "▄█" for c in blocks]]
        code = install.segno.make_qr(address, error="l", boost_error=False)
        self.assertEqual(code.error, "L")
        expected = [[bool(m) for m in row] for row in code.matrix_iter(border=4)]
        self.assertEqual(rows[:len(expected)], expected)
        self.assertFalse(any(map(any, rows[len(expected):])))

    def test_ctrl_c_ends_it_cleanly(self):
        self.add("Game.cia")
        # --keep outlasts both the grace and --wait
        # tests started with & inherit an ignored SIGINT, so the handler is set by hand
        start = ("import signal, sys, install; signal.signal(signal.SIGINT, signal.default_int_handler); "
                 "install.SETTLE = 0.1; sys.exit(install.main(grace=0.1))")
        for deliver, code in ((False, 1), (True, 0)):
            with self.subTest(deliver=deliver):
                process = subprocess.Popen([sys.executable, "-B", "-c", start, "--dir", str(self.root), *LOCAL,
                                            "--keep", "--wait", "0.002", "game"],
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                           cwd=Path(install.__file__).parent,
                                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
                self.addCleanup(process.kill)
                address = next(line.strip() for line in process.stdout if line.startswith("http://"))
                if deliver:
                    ask(address)
                    self.assertIn("GET 200", process.stderr.readline())
                time.sleep(0.7)
                self.assertIsNone(process.poll())
                process.send_signal(signal.SIGINT)
                _, err = process.communicate(timeout=5)
                self.assertEqual(process.returncode, code)
                self.assertNotIn("Traceback", err)

    def test_the_port_is_the_one_given(self):
        self.add("Game.cia")
        with socket.create_server(("127.0.0.1", 0)) as probe:
            port = probe.getsockname()[1]
        self.assertEqual(urlsplit(self.start("game", "--wait", "0.005", "--port", str(port))).port, port)
        self.assertTrue(self.ended())


class Defaults(Folder):
    """main() with the waiting replaced: what it serves on, how long it would wait, what it starts."""

    def run_main(self, *argv):
        self.add("Game.cia")
        self.bound = []
        with mock.patch.object(install.Server, "wait_until_done", autospec=True) as waiting, \
                mock.patch.object(install, "own_address", return_value="127.0.0.1") as own, \
                mock.patch.object(install.shutil, "which", side_effect=self.which), \
                mock.patch.object(install.subprocess, "Popen") as popen, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            waiting.side_effect = lambda server, grace, wait: self.bound.append(server.socket.getsockname()[0])
            self.assertEqual(install.main(["--dir", str(self.root), *argv, "game"]), 1)
        self.own, self.popen, (_, *self.limits) = own, popen, waiting.call_args.args

    def which(self, name):
        return "/usr/bin/" + name

    def test_ten_seconds_and_fifteen_minutes(self):
        self.run_main()
        self.assertEqual(self.limits, [10, 15 * 60])

    def test_it_listens_on_one_address(self):
        self.run_main()
        self.own.assert_called_once_with()
        self.assertEqual(self.bound, ["127.0.0.1"])
        self.run_main(*LOCAL)
        self.own.assert_not_called()
        self.assertEqual(self.bound, ["127.0.0.1"])

    def test_the_mac_is_kept_awake(self):
        self.run_main()
        self.assertEqual([c.args[0] for c in self.popen.call_args_list], [["caffeinate", "-i", "-w", str(os.getpid())]])
        self.popen.return_value.terminate.assert_called_once_with()

    def test_without_caffeinate_nothing_is_started(self):
        self.which = lambda name: None
        self.run_main()
        self.popen.assert_not_called()

    def test_own_address_is_never_all_addresses(self):
        fake = mock.MagicMock(spec=["connect", "getsockname", "__enter__", "__exit__"])   # it cannot send
        fake.__enter__.return_value = fake
        with mock.patch.object(install.socket, "socket", return_value=fake):
            fake.getsockname.return_value = ("192.168.1.20", 50000)
            self.assertEqual(install.own_address(), "192.168.1.20")
            fake.getsockname.return_value = ("0.0.0.0", 50000)
            self.assertRaises(OSError, install.own_address)


if __name__ == "__main__":
    unittest.main()
