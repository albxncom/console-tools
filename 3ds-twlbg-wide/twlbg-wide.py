"""Build a TwlBg.cxi with the "wide 1:1" display mode from your own stock TwlBg.

Held at launch: nothing = scaled (stock), START = 1:1 (stock), SELECT alone = rows 1:1 with the top screen
320 x 192. The target is chosen by the hash of the decompressed .code; an unknown TwlBg is refused.
Why and how: docs/findings.md. The added routines: cave/wide.S.

--filter picks how the 256 columns become 320:
  stock  Nintendo's own 4-to-5 kernel, smooth, slightly soft (default)
  sharp  nearest neighbour: every pixel stays a hard block, every third column of four is two pixels wide

Run: python3 -I twlbg-wide.py [--data DIR] [--filter stock|sharp] [STOCK.cxi] [OUT.cxi]
     (defaults: DIR/dumps/TwlBg.cxi, DIR/out/wide/TwlBg.cxi or DIR/out/wide-sharp/TwlBg.cxi;
      DIR defaults to TWLBG_WIDE_DATA from the environment or the repo's .env)
"""
import argparse
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python -I does not add the script directory
import twlbg

# TWL_FIRM v10962, New 3DS (title 0004013820000102)
CODE_SHA256 = "5ae86470a4f00ca102c829928493a94bfae3119bd53c7e1679747ba69dbb958c"
# The text holds two programs. File 0..0x1f040 runs in place at INIT (start-up only); the rest is copied to
# 0x100000 and runs there (address = file offset + LOW_DELTA).
INIT, LOW_DELTA = 0x300000, 0xE0FC0
# Unreferenced capture-driver helpers in the init part (file 0x1946..0x1b30); the cave starts 4-aligned.
CAVE, CAVE_END = 0x301948, 0x301B30
NOP = bytes.fromhex("c046")  # mov r8, r8

# Horizontal kernels: 6 rows (source pixels in[-3]..in[2]) of 5 phases, 0x4000 = 1.0. With the pattern 0xf the
# five output pixels of a group sit at source positions 0, 0.8, 1.6, 2.4, 3.2; in[0] is the pixel at or after
# that position, in[-1] the one before. "sharp" takes the nearer of the two.
ONE = 0x4000
KERNELS = {
    "stock": None,  # the table in TwlBg's read-only data
    "sharp": [
        [0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0],
        [0, 0, 0, ONE, ONE],
        [ONE, ONE, ONE, 0, 0],
        [0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0],
    ],
}


def setting(name):
    """From the environment, else from the repo's .env (one KEY=value per line, gitignored)."""
    if name in os.environ:
        return os.environ[name]
    env = HERE.parent / ".env"
    for line in env.read_text(encoding="utf-8").splitlines() if env.is_file() else []:
        key, sep, value = line.partition("=")
        if sep and key.strip() == name:
            return value.strip().strip("\"'")
    return None


def offset(address):
    return address - INIT if address >= INIT else address - LOW_DELTA


def bl(src, dst):
    """Thumb `bl` from src to dst."""
    d = dst - (src + 4)
    assert -0x400000 <= d < 0x400000 and d % 2 == 0, f"bl {src:#x} -> {dst:#x} out of range"
    return (0xF000 | d >> 12 & 0x7FF).to_bytes(2, "little") + (0xF800 | d >> 1 & 0x7FF).to_bytes(2, "little")


def records(kernel):
    """(address, stock bytes, new bytes). The cave record carries no stock bytes: the range is unused code."""
    blob = bytearray((HERE / "cave/wide.bin").read_bytes())
    off = json.loads((HERE / "cave/wide.syms").read_text())
    sym = {name: CAVE + o for name, o in off.items()}
    if kernel:  # append the table and point the routine's kernel word at it
        blob += bytes(-len(blob) % 4)
        struct.pack_into("<I", blob, off["kernel"], CAVE + len(blob))
        blob += struct.pack("<30h", *(entry for row in kernel for entry in row))
    assert CAVE + len(blob) <= CAVE_END, "cave does not fit"
    return [
        # main, after the button read: beq +0; movs r0, #1; strb r0, [r4]
        (0x1000B0, bytes.fromhex("00d001202070"), bl(0x1000B0, sym["buttons"]) + NOP),
        # main: bl 0x300c8a, the capture setup
        (0x1000FE, bytes.fromhex("00f2c4fd"), bl(0x1000FE, sym["capture"])),
        # main, 1:1 block: bl 0x1137d8, the LCD window of the top screen
        (0x100178, bytes.fromhex("13f02efb"), bl(0x100178, sym["top_window"])),
        # GL size setup, common tail: bl 0x103c4c
        (0x102914, bytes.fromhex("01f09af9"), bl(0x102914, sym["gl_sizes"])),
        (CAVE, None, bytes(blob)),
    ]


def patch(code, kernel=None):
    if hashlib.sha256(code).hexdigest() != CODE_SHA256:
        sys.exit(f"no target for this TwlBg (.code sha256 {hashlib.sha256(code).hexdigest()})")
    out, done = bytearray(code), []
    for address, old, new in records(kernel):
        start, end = offset(address), offset(address) + len(new)
        assert old is None or (len(old) == len(new) and code[start:end] == old), f"{address:#x}: stock bytes differ"
        assert all(end <= s or e <= start for s, e in done), f"{address:#x}: overlaps another record"
        out[start:end] = new
        done.append((start, end))
    return bytes(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=setting("TWLBG_WIDE_DATA"), metavar="DIR", help="data dir with dumps/ and out/ (default: TWLBG_WIDE_DATA)")
    ap.add_argument("--filter", choices=sorted(KERNELS), default="stock")
    ap.add_argument("stock", nargs="?")
    ap.add_argument("out", nargs="?")
    a = ap.parse_args()
    if not (a.stock and a.out or a.data):
        ap.error("give --data (or set TWLBG_WIDE_DATA), or both STOCK.cxi and OUT.cxi")
    data = Path(a.data).expanduser() if a.data else None
    dest = Path(a.out or data / ("out/wide/TwlBg.cxi" if a.filter == "stock" else f"out/wide-{a.filter}/TwlBg.cxi"))
    cxi = Path(a.stock or data / "dumps/TwlBg.cxi").read_bytes()
    out = twlbg.repack(cxi, patch(twlbg.unpack(cxi), KERNELS[a.filter]))
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(out)
    print(f"{dest}: filter {a.filter}, {len(out):#x} bytes, sha256 {hashlib.sha256(out).hexdigest()}")


if __name__ == "__main__":
    main()
