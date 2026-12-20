"""TwlBg container handling: find the module inside a TWL_FIRM, unpack its .code, and repack a CXI.

TwlBg is a kernel-loaded module stored unencrypted in section 0 of TWL_FIRM. Luma replaces it with
/luma/sysmodules/TwlBg.cxi when "external FIRMs and modules" is on, so the output of this repo is a whole CXI.

repack() writes the .code uncompressed and fixes the same header fields Luma fixes when it decompresses the
stock module in memory (arm9/source/firm.c, copyKip), plus the three hashes so that other tools accept the file.

Run: python3 -I twlbg.py repack STOCK.cxi OUT.cxi [PATCHED.code]
"""
import argparse
import hashlib
import struct
from pathlib import Path

NCCH_SIZE = 0x200
EXHEADER = 0x200  # offset of the extended header inside a CXI
EXEFS_HEADER = 0x200


def u32(buf, off):
    return struct.unpack_from("<I", buf, off)[0]


def firm_modules(firm):
    """{name: cxi bytes} for the modules in FIRM section 0."""
    assert firm[:4] == b"FIRM", "not a FIRM"
    off, _addr, size = struct.unpack_from("<III", firm, 0x40)
    modules, pos = {}, off
    while pos < off + size and firm[pos + 0x100:pos + 0x104] == b"NCCH":
        length = u32(firm, pos + 0x104) * 0x200
        name = firm[pos + EXHEADER:pos + EXHEADER + 8].rstrip(b"\0").decode("ascii")
        modules[name] = firm[pos:pos + length]
        pos += length
    return modules


def blz_decompress(data):
    """Reverse-LZ77 as used for 3DS .code (mirrors ctrtool and Luma's lzss_decompress)."""
    top_and_bottom, additional = struct.unpack_from("<II", data, len(data) - 8)
    out = bytearray(data) + bytearray(additional)
    index = len(data) - (top_and_bottom >> 24)
    stop = len(data) - (top_and_bottom & 0xFFFFFF)
    out_index = len(out)
    while index > stop:
        index -= 1
        control = out[index]
        for _ in range(8):
            if index <= stop or out_index <= 0:
                break
            if control & 0x80:
                index -= 2
                segment = out[index] | out[index + 1] << 8
                for _ in range((segment >> 12) + 3):
                    byte = out[out_index + (segment & 0xFFF) + 2]
                    out_index -= 1
                    out[out_index] = byte
            else:
                index -= 1
                out_index -= 1
                out[out_index] = out[index]
            control = control << 1 & 0xFF
    return bytes(out)


def layout(cxi):
    """Offsets and sizes needed to read and rewrite the single .code file of a module CXI."""
    assert cxi[0x100:0x104] == b"NCCH", "not an NCCH"
    unit = 0x200 << cxi[0x18E]
    exefs = u32(cxi, 0x1A0) * unit
    name, offset, size = struct.unpack_from("<8sII", cxi, exefs)
    assert name == b".code\0\0\0" and offset == 0 and u32(cxi, exefs + 0x1C) == 0, "unexpected ExeFS layout"
    text, ro, data = (struct.unpack_from("<III", cxi, EXHEADER + o) for o in (0x10, 0x20, 0x30))
    return {
        "unit": unit,
        "exefs": exefs,
        "code": exefs + EXEFS_HEADER,
        "code_file_size": size,
        "compressed": bool(cxi[EXHEADER + 0xD] & 1),
        "text": text,  # (address, pages, size)
        "ro": ro,
        "data": data,
        "bss": u32(cxi, EXHEADER + 0x3C),
    }


def unpack(cxi):
    """Decompressed .code of a module CXI."""
    lay = layout(cxi)
    code = cxi[lay["code"]:lay["code"] + lay["code_file_size"]]
    return blz_decompress(code) if lay["compressed"] else code


def repack(cxi, code):
    """CXI with `code` stored uncompressed. `code` must have the size of the stock decompressed .code."""
    lay = layout(cxi)
    assert len(code) == len(unpack(cxi)), "code size differs from the stock module"
    unit = lay["unit"]
    padded = -(-len(code) // unit) * unit
    out = bytearray(cxi[:lay["code"]]) + code + bytes(padded - len(code))
    exefs = lay["exefs"]
    struct.pack_into("<I", out, exefs + 0xC, len(code))  # .code file size
    out[exefs + 0x1E0:exefs + 0x200] = hashlib.sha256(code).digest()  # file 0 uses the last hash slot
    out[EXHEADER + 0xD] &= ~1  # not compressed
    out[0x160:0x180] = hashlib.sha256(out[EXHEADER:EXHEADER + u32(out, 0x180)]).digest()  # extended header
    struct.pack_into("<I", out, 0x1A4, (EXEFS_HEADER + padded) // unit)  # ExeFS size
    struct.pack_into("<I", out, 0x104, len(out) // unit)  # content size
    out[0x1C0:0x1E0] = hashlib.sha256(out[exefs:exefs + u32(out, 0x1A8) * unit]).digest()  # ExeFS superblock
    return bytes(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["repack"])
    ap.add_argument("stock", metavar="STOCK.cxi")
    ap.add_argument("out", metavar="OUT.cxi")
    ap.add_argument("code", nargs="?", metavar="PATCHED.code", help="default: the stock code, i.e. a plain repack")
    a = ap.parse_args()
    stock = Path(a.stock).read_bytes()
    code = Path(a.code).read_bytes() if a.code else unpack(stock)
    out = repack(stock, code)
    assert unpack(out) == code and layout(out)["compressed"] is False
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_bytes(out)
    print(f"{a.out}: {len(out):#x} bytes, code {len(code):#x}, sha256 {hashlib.sha256(out).hexdigest()}")


if __name__ == "__main__":
    main()
