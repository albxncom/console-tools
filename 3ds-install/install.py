# /// script
# requires-python = ">=3.10"
# dependencies = ["segno>=1.6.6"]
# ///
"""Serve one 3DS game file (.cia) on the home network and print the QR code that FBI's Remote Install scans.

    uv run install.py [options] WORD...

The folder of CIAs comes from --dir, then N3DS_LIBRARY_DIR in the environment, then the repo's .env. A file matches
when its name holds every WORD, case ignored. Exactly one match is served; with none or several the matches are
printed and nothing is served. Without a WORD every CIA of the folder is listed.

The server ends by itself after clients took every byte of the file, in one or several requests. Exit codes:
0 delivered (or listed), 1 ended without a complete delivery, 2 nothing was served.
"""
import argparse
import contextlib
import errno
import ipaddress
import itertools
import os
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import quote

import segno

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"   # the repo's .env, gitignored; .env.example lists the keys
GRACE = 10          # seconds without a request after the whole file was taken, then the server ends
STALL = 120         # seconds a connection may stand still before it is given up (a console that lost the network)
HANG_UP = 10        # seconds a client gets to hang up by itself after the last byte, then the server closes its side
SETTLE = 1          # seconds for a late reset to arrive after the client hung up
CHUNK = 256 * 1024
QUIET_ZONE = 4      # modules
PNG_SIDE = 600      # pixels, at least


def setting(name):
    """From the environment, else from the repo's .env (one KEY=value per line); a command-line flag wins over both."""
    if os.environ.get(name):
        return os.environ[name]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip().strip("\"'")
    return None


def fold(text):
    """For comparing names: case ignored, and an accent typed as one character finds one stored as two (macOS)."""
    return unicodedata.normalize("NFC", text).casefold()


def find(folder, words):
    """The CIAs directly in the folder whose names hold every word, sorted by name."""
    with os.scandir(folder) as entries:
        names = [e.name for e in entries
                 if not e.name.startswith(".") and e.name.lower().endswith(".cia") and e.is_file()]
    return [folder / n for n in sorted(names, key=fold) if all(fold(w) in fold(n) for w in words)]


def own_address():
    """The address this machine uses for its default route. Connecting a UDP socket only picks the route, it sends
    nothing; the target is an address reserved for documentation."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))
        address = s.getsockname()[0]
    if address == "0.0.0.0":   # binding it would serve on every network
        raise OSError(errno.EADDRNOTAVAIL, os.strerror(errno.EADDRNOTAVAIL))
    return address


def byte_range(header, size):
    """(start, end) with end exclusive for a single-range header, () when it cannot be satisfied, None when there is
    no usable one: a missing, malformed or multiple range is answered with the whole file."""
    match = re.fullmatch(r"bytes=([0-9]{0,18})-([0-9]{0,18})", (header or "").strip(), re.IGNORECASE)
    if not match or match.group(1) == match.group(2) == "":
        return None
    first, last = match.groups()
    if first == "":
        start, end = max(0, size - int(last)), size
    else:
        start, end = int(first), min(size, int(last) + 1) if last else size
        if last and int(last) < start:
            return None
    return (start, end) if start < end else ()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"   # ranges are HTTP/1.1; every answer still closes its connection
    timeout = STALL

    def parse_request(self):
        self.started = time.monotonic()
        self.server.request_began()
        return super().parse_request()

    def handle_one_request(self):
        self.started, self.status, self.sent, self.taken, self.note = None, 0, 0, None, ""
        self.finished = None   # when the last byte was written; the waiting after it is not part of the transfer
        try:
            super().handle_one_request()
        except OSError as error:
            self.close_connection = True
            self.note = f" ({error.strerror or 'timed out'})"
        finally:
            if self.started is not None:
                self.report()
                self.server.request_ended(self.taken)

    def report(self):
        wanted = self.headers.get("Range") if getattr(self, "headers", None) else None
        words = [self.command or "?", wanted, str(self.status), f"{self.sent} bytes",
                 f"{(self.finished or time.monotonic()) - self.started:.1f} s"]
        line = " ".join(w for w in words if w) + self.note
        print(re.sub(r"[^ -~]", "?", line), file=sys.stderr, flush=True)   # the client chose parts of it

    def log_message(self, *args):
        pass   # report() writes the one line per request

    def log_error(self, format, *args):
        self.note = f" ({format % args})"

    def log_request(self, code="-", size="-"):
        self.status = int(code)

    def answer(self, status, length=0, **headers):
        self.send_response(status)
        self.send_header("Content-Length", str(length))
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.send_header("Connection", "close")
        self.end_headers()

    def __getattr__(self, name):
        if name.startswith("do_"):   # http.server looks up do_<METHOD>; GET and HEAD are defined below
            return lambda: self.answer(405, Allow="GET, HEAD")
        raise AttributeError(name)

    def do_GET(self):
        if self.requestline.split()[1] != self.server.path:   # self.path has leading slashes collapsed
            return self.answer(404)
        try:
            with open(self.server.file, "rb") as file:
                self.serve(file)
        except OSError as error:
            if self.status:   # an answer is under way, the connection or the file broke
                raise
            self.note = f" (cannot open the file: {error.strerror})"
            self.answer(500)

    do_HEAD = do_GET

    def serve(self, file):
        size = os.fstat(file.fileno()).st_size
        # a range is defined for GET only (RFC 9110, 14.2)
        part = byte_range(self.headers.get("Range"), size) if self.command == "GET" else None
        if part == ():
            return self.answer(416, Content_Range=f"bytes */{size}")
        start, end = part or (0, size)
        headers = {"Content_Type": "application/octet-stream", "Accept_Ranges": "bytes"}
        if part:
            headers["Content_Range"] = f"bytes {start}-{end - 1}/{size}"
        self.answer(206 if part else 200, end - start, **headers)
        if self.command == "GET":
            self.send_part(file, start, end)
            self.wait_for_hang_up()
            self.taken = (start, end, size)

    def send_part(self, file, start, end):
        file.seek(start)
        while start < end:
            chunk = file.read(min(CHUNK, end - start))
            if not chunk:
                raise OSError(0, "the file became shorter")
            self.wfile.write(chunk)
            self.sent += len(chunk)
            start += len(chunk)

    def wait_for_hang_up(self):
        """Written bytes may still lie unread in the network buffers. A client that hangs up before it has read them
        resets the connection, which raises here; one that has read them all closes it in order."""
        self.finished = time.monotonic()
        try:
            self.read_to_end(HANG_UP)
        except TimeoutError:   # this client waits for the server to close first
            self.connection.shutdown(socket.SHUT_WR)
            self.read_to_end(STALL)
        # the hang-up can overtake bytes still on their way: the reset follows only when they arrive
        time.sleep(SETTLE)
        self.connection.recv(1)

    def read_to_end(self, timeout):
        self.connection.settimeout(timeout)
        while self.connection.recv(CHUNK):
            pass


class Server(socketserver.ThreadingTCPServer):
    """Serves one file under one path and knows when it is done. Not http.server's own class: that one asks the DNS for
    the name of its address."""
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, file, host, port=0):
        self.file = file
        self.path = "/" + quote(os.fsencode(file.name), safe="")
        self.changed = threading.Condition()
        self.running, self.quiet_since = 0, time.monotonic()
        self.taken = []           # the parts of the file that clients took, as [start, end], joined where they touch
        self.delivered = False    # together they are the whole file
        self.finishing = False    # they are, and no request came since
        super().__init__((host, port), Handler)
        self.address = f"http://{host}:{self.server_address[1]}{self.path}"

    def request_began(self):
        with self.changed:
            self.running += 1
            self.finishing = False
            self.changed.notify_all()

    def request_ended(self, taken):
        """taken: (start, end, size of the file) of an answer the client read to its end, else None."""
        with self.changed:
            self.running -= 1
            self.quiet_since = time.monotonic()
            if taken:
                *part, size = taken
                parts, self.taken = sorted([*self.taken, part]), []
                for start, end in parts:
                    if self.taken and start <= self.taken[-1][1]:
                        self.taken[-1][1] = max(end, self.taken[-1][1])
                    else:
                        self.taken.append([start, end])
                self.delivered = self.finishing = self.taken == [[0, size]]
            self.changed.notify_all()

    def wait_until_done(self, grace, wait):
        """Until `grace` seconds after the delivery, or `wait` seconds without any request."""
        with self.changed:
            while True:
                left = None
                if not self.running:
                    left = self.quiet_since + (grace if self.finishing else wait) - time.monotonic()
                    if left <= 0:
                        return
                self.changed.wait(left)

    @contextlib.contextmanager
    def serving(self):
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        try:
            yield self
        finally:
            self.shutdown()
            self.server_close()


@contextlib.contextmanager
def awake():
    """Keeps a Mac from going to sleep; -w ends caffeinate even when this process is killed."""
    if not shutil.which("caffeinate"):
        yield
        return
    process = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield
    finally:
        process.terminate()
        process.wait()


def qr_code(address):
    return segno.make_qr(address, error="l", boost_error=False)


def qr_text(code):
    """Two modules per character, as half blocks in fixed black on fixed white. Not segno's terminal(): it draws with
    the terminal's own two colours, so the code comes out inverted on a light terminal."""
    rows = list(code.matrix_iter(border=QUIET_ZONE))
    lines = ["".join(" ▄▀█"[2 * top + bottom] for top, bottom in zip(upper, lower))
             for upper, lower in itertools.zip_longest(rows[::2], rows[1::2], fillvalue=(0,) * len(rows[0]))]
    return "\n".join(f"\033[38;5;16;48;5;231m{line}\033[0m" for line in lines)


def write_png(code, target):
    modules = code.symbol_size(border=QUIET_ZONE)[0]
    code.save(str(target), kind="png", scale=-(-PNG_SIDE // modules), border=QUIET_ZONE, dark="black", light="white")


def show(picture):
    """Opens the picture with the system's viewer; where that fails, says where the picture is."""
    viewer = shutil.which("open" if sys.platform == "darwin" else "xdg-open")
    if not viewer or subprocess.run([viewer, str(picture)], check=False, stdout=subprocess.DEVNULL).returncode:
        print(f"no viewer opened the QR code: {picture}", file=sys.stderr, flush=True)


def host_ip(text):
    address = ipaddress.IPv4Address(text)
    if address.is_unspecified:
        raise argparse.ArgumentTypeError("give one address of this machine, not all of them")
    return str(address)


def minutes(text):
    value = float(text)
    if not 0 < value <= 7 * 24 * 60:
        raise argparse.ArgumentTypeError("between 0 and 10080 minutes (a week)")
    return value


def port_number(text):
    value = int(text)
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError("between 0 and 65535")
    return value


def main(argv=None, grace=GRACE):
    parser = argparse.ArgumentParser(description="Serve one .cia on the home network and print the QR code for FBI.")
    parser.add_argument("words", nargs="*", metavar="WORD", help="part of the file name; without one, list every CIA")
    parser.add_argument("--dir", metavar="DIR", help="the folder of CIAs (default: N3DS_LIBRARY_DIR)")
    parser.add_argument("--host", type=host_ip, metavar="IP",
                        help="address of this machine to serve on (default: the one of its default route)")
    parser.add_argument("--port", type=port_number, default=0, metavar="N", help="default: a free one")
    parser.add_argument("--wait", type=minutes, default=15, metavar="MIN",
                        help="end after this many minutes without a request (default: 15)")
    parser.add_argument("--keep", action="store_true", help="serve until Ctrl-C")
    parser.add_argument("--png", type=Path, metavar="FILE", help="also write the QR code as a PNG")
    parser.add_argument("--open", action="store_true", help="also open the QR code in the system's picture viewer")
    args = parser.parse_intermixed_args(argv)

    folder = args.dir or setting("N3DS_LIBRARY_DIR")
    if not folder:
        parser.error("no folder: give --dir or set N3DS_LIBRARY_DIR in the environment or the repo's .env")
    try:
        matches = find(Path(folder).expanduser(), args.words)
    except OSError as error:
        parser.error(f"cannot list the folder {folder}: {error.strerror}")
    if not args.words or len(matches) != 1:
        print("\n".join(m.name for m in matches) or "no match")
        if len(matches) > 1 and args.words:
            print(f"{len(matches)} files match, nothing is served: add a word", file=sys.stderr)
        return 2 if args.words else 0

    try:
        host = args.host or own_address()
    except OSError as error:
        parser.error(f"no default route, give --host: {error.strerror}")
    try:
        server = Server(matches[0], host, args.port)
    except OSError as error:
        parser.error(f"cannot serve on {host} port {args.port}: {error.strerror}")

    with contextlib.suppress(KeyboardInterrupt), tempfile.TemporaryDirectory() as temp, awake(), server.serving():
        code = qr_code(server.address)
        if args.png:
            try:
                write_png(code, args.png)
            except OSError as error:
                parser.error(f"cannot write {args.png}: {error.strerror}")
        print(qr_text(code))
        print(server.address)
        print("On the console: FBI, Remote Install, Scan QR Code. Ctrl-C ends the server.", flush=True)
        if args.open:
            picture = Path(temp) / "qr.png"
            write_png(code, picture)
            show(picture)
        if args.keep:
            threading.Event().wait()
        server.wait_until_done(grace, args.wait * 60)
    print("delivered" if server.delivered else "ended without a complete delivery", file=sys.stderr)
    return 0 if server.delivered else 1


if __name__ == "__main__":
    sys.exit(main())
