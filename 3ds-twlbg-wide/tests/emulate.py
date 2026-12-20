"""Emulator tests: run the patched call sites and routines against the stock code of the same dump.

The stock capture setup, GL size branch and LCD window function run unmodified under unicorn; IO is plain memory.
Each test compares the patched module with what stock does in its own two modes, so the expected values come
from Nintendo's code, not from this repo. Not covered: the hardware itself, and everything outside these sites.

Run: uv run --no-project --with unicorn -- python -I tests/emulate.py STOCK.cxi PATCHED.cxi [stock|sharp]
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R7,
    UC_ARM_REG_SP,
)

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import twlbg

spec = importlib.util.spec_from_file_location("twlbg_wide", REPO / "twlbg-wide.py")
twlbg_wide = importlib.util.module_from_spec(spec)
spec.loader.exec_module(twlbg_wide)
KERNELS = twlbg_wide.KERNELS

SPLIT, TEXT_END = 0x1F040, 0x4720C
STATE = 0x127190  # +0 unscaled, +1 wide
GL = 0x12A540  # GL object: +0x84 texture width, +0x88 top width, +0x8c bottom width, +0x90 height
TOP, BOTTOM = 0x1EC11000, 0x1EC10000  # capture devices
HID, LCD_TOP = 0x1EC46000, 0x1ED02200
DRIVER, STACK, STOP = 0x08001000, 0x080F0000, 0x08000100
REGS = {
    "r0": UC_ARM_REG_R0, "r1": UC_ARM_REG_R1, "r2": UC_ARM_REG_R2, "r3": UC_ARM_REG_R3, "r4": UC_ARM_REG_R4,
    "r5": UC_ARM_REG_R5, "r6": UC_ARM_REG_R6, "r7": UC_ARM_REG_R7, "lr": UC_ARM_REG_LR, "pc": UC_ARM_REG_PC,
}
CAVE = 0x301948
SYM = {k: CAVE + v for k, v in json.loads((REPO / "cave/wide.syms").read_text()).items()}


class Machine:
    def __init__(self, code):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc.mem_map(0x100000, 0x100000)  # persistent program and its zero area
        uc.mem_write(0x100000, code[SPLIT:TEXT_END])
        uc.mem_map(0x300000, 0x200000)  # text, read-only data and data as the exheader maps them
        uc.mem_write(0x300000, code)
        uc.mem_map(0x1EC00000, 0x200000)  # IO
        uc.mem_map(0x08000000, 0x100000)  # stack, fake driver object
        uc.mem_write(STOP, b"\xfe\xe7")
        # what the driver init leaves behind: scaling on for both axes, 3 bytes per pixel, 2 devices
        for dev in (TOP, BOTTOM):
            self.w32(dev, 0x8106)
        self.w32(DRIVER + 0x10, 2)

    def w32(self, addr, value):
        self.uc.mem_write(addr, struct.pack("<I", value))

    def r32(self, addr):
        return struct.unpack("<I", self.uc.mem_read(addr, 4))[0]

    def r16(self, addr):
        return struct.unpack("<H", self.uc.mem_read(addr, 2))[0]

    def run(self, start, until=STOP, **regs):
        self.uc.reg_write(UC_ARM_REG_SP, STACK)
        self.uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        for name, value in regs.items():
            self.uc.reg_write(REGS[name], value)
        self.uc.emu_start(start | 1, until, count=1_000_000)
        assert self.uc.reg_read(UC_ARM_REG_PC) == until, f"stopped at {self.uc.reg_read(UC_ARM_REG_PC):#x}, not {until:#x}"

    def reg(self, name):
        return self.uc.reg_read(REGS[name])

    def capture_state(self):
        io = {dev: bytes(self.uc.mem_read(dev, 0x400)) for dev in (TOP, BOTTOM)}
        return io, bytes(self.uc.mem_read(DRIVER, 0x80))


def test_buttons(stock, patched):
    for held, name in ((0, "nothing"), (0b0100, "SELECT"), (0b1000, "START"), (0b1100, "START+SELECT"), (0b0011, "A+B")):
        flags = []
        for code in (stock, patched):
            m = Machine(code)
            m.uc.mem_write(HID, struct.pack("<H", ~held & 0xFFFF))
            m.run(0x1000A6, until=0x1000B6, r4=STATE)
            flags.append(tuple(m.uc.mem_read(STATE, 2)))
        unscaled = 1 if held & 0b1100 else 0
        assert flags[0] == (unscaled, 0), (name, flags)
        assert flags[1] == (unscaled, 1 if held & 0b1100 == 0b0100 else 0), (name, flags)
    print("ok  buttons: flag as stock for every combination, wide only for SELECT alone")


def capture(code, mode, wide=0, through_cave=False):
    m = Machine(code)
    m.uc.mem_write(STATE, bytes([1 if mode == 0 else 0, wide]))
    m.run(SYM["capture"] if through_cave else 0x300C8A, r0=DRIVER, r1=mode, r4=STATE)
    return m.capture_state()


def test_capture(stock, patched, kernel):
    unscaled, scaled = capture(stock, 0), capture(stock, 1)
    for mode, want in ((0, unscaled), (1, scaled)):
        assert capture(patched, mode, through_cave=True) == want, f"mode {mode} without wide differs from stock"
    io, driver = capture(patched, 0, wide=1, through_cave=True)

    def diff(a, b):
        return sorted({i & ~3 for i in range(len(a)) if a[i] != b[i]})

    # top device: horizontal scaler as stock scaled (or the chosen kernel), everything else as stock 1:1 except the size register
    want = bytearray(scaled[0][TOP][0x300:0x400])
    if kernel:  # same length and pattern, other matrix: entry + 8 at row * 0x20 + column * 4, as the stock driver writes it
        for row in range(6):
            for column in range(5):
                struct.pack_into("<i", want, 0x40 + row * 0x20 + column * 4, kernel[row][column] + 8)
    assert io[TOP][0x300:0x400] == want, "top horizontal scaler differs from the expected kernel"
    assert io[TOP][0x300:0x400] != unscaled[0][TOP][0x300:0x400]
    assert all(0x300 <= o < 0x400 or o == 4 for o in diff(io[TOP], unscaled[0][TOP]))
    assert diff(io[BOTTOM], unscaled[0][BOTTOM]) == [4]
    size = (200 - 1) << 16 | (320 - 1)
    assert struct.unpack_from("<I", io[TOP], 4)[0] == struct.unpack_from("<I", io[BOTTOM], 4)[0] == size

    def field(blob, off):
        return struct.unpack_from("<I", blob, off)[0]

    # driver object: stride and per-8-lines sizes as stock scaled, total for 200 lines
    assert diff(driver, unscaled[1]) == [0x14, 0x20, 0x24, 0x58], [hex(o) for o in diff(driver, unscaled[1])]
    assert field(driver, 0x14) == field(scaled[1], 0x14) == 512
    assert field(driver, 0x20) == field(scaled[1], 0x20) == 320 * 8 * 3
    assert field(driver, 0x24) == field(scaled[1], 0x24) == 512 * 8 * 3
    assert field(driver, 0x58) == 320 * 200 * 3 and field(scaled[1], 0x58) == 320 * 240 * 3
    which = "the chosen kernel with the length and pattern of stock scaled" if kernel else "as stock scaled"
    print(f"ok  capture: top horizontal scaler {which}; stride and line sizes as stock scaled; the rest as stock 1:1; 320 x 200")


def gl_sizes(code, disable_scaling, wide):
    m = Machine(code)
    m.uc.mem_write(STATE, bytes([disable_scaling, wide]))
    m.uc.mem_write(GL + 0x84, struct.pack("<HHIII", 512, 0, 320, 320, 240))  # constructor defaults
    # enter the DS branch of the GL size setup after its GPU check, stop at the call the routine replaces
    m.run(0x1028D2, until=0x103C4C, r0=0xF0, r1=0x100, r2=disable_scaling, r3=0xC0, r4=GL + 0x80, r5=GL, r6=GL + 0xC0, r7=0)
    assert (m.reg("r0"), m.reg("r1"), m.reg("lr")) == (GL, 0xFF, 0x102919), "arguments or return address of the replaced call"
    return m.r16(GL + 0x84), m.r32(GL + 0x88), m.r32(GL + 0x8C), m.r32(GL + 0x90)


def test_gl_sizes(stock, patched):
    for disable in (0, 1):
        assert gl_sizes(patched, disable, 0) == gl_sizes(stock, disable, 0)
    assert gl_sizes(stock, 0, 0) == (512, 320, 320, 240) and gl_sizes(stock, 1, 0) == (256, 256, 256, 192)
    assert gl_sizes(patched, 1, 1) == (512, 320, 256, 192)
    print("ok  gl sizes: texture 512, top 320, bottom 256, height 192 in wide mode; stock values otherwise")


def top_window(code, wide):
    m = Machine(code)
    m.uc.mem_write(STATE, bytes([1, wide]))
    m.run(0x10016C, until=0x10017C, r5=0x100)  # the top-screen window call of the 1:1 block, through the real function
    return tuple(m.r32(LCD_TOP + o) for o in (0x10, 0x14, 0x18, 0x1C))  # y start, y end, x start, x end


def test_top_window(stock, patched):
    assert top_window(patched, 0) == top_window(stock, 0) == (0, 191, 72, 327)
    assert top_window(patched, 1) == (0, 191, 40, 359)
    print("ok  top window: x 40..359 in wide mode, stock 72..327 otherwise, y 0..191")


def main():
    stock, patched = (twlbg.unpack(Path(p).read_bytes()) for p in sys.argv[1:3])
    kernel = KERNELS[sys.argv[3] if len(sys.argv) > 3 else "stock"]
    test_buttons(stock, patched)
    test_capture(stock, patched, kernel)
    test_gl_sizes(stock, patched)
    test_top_window(stock, patched)
    print("all tests OK")


if __name__ == "__main__":
    main()
