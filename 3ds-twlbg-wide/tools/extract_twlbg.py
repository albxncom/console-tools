"""Extract the stock TwlBg module from your own console's TWL_FIRM.

Input is either a GodMode9 SysNAND backup plus boot9.bin, or an already decrypted TWL_FIRM (.firm, for example
copied out of the title's ExeFS with GodMode9). Keys come from the boot9.bin you supply (pyctr); nothing secret
is stored here. Writes <out>/TwlBg.cxi (as stored in the FIRM) and <out>/TwlBg.dec.code (decompressed .code).

Run: uv run --no-project --with pyctr -- python -I tools/extract_twlbg.py --nand <sysnand.bin> --boot9 <boot9.bin> --out <data>/dumps
 or: python3 -I tools/extract_twlbg.py --firm <twl_firm.firm> --out <data>/dumps
"""
import argparse
import hashlib
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import twlbg

# TWL_FIRM: New 3DS first, then Old 3DS
TITLES = ["00040138/20000102", "00040138/00000102"]


class Fat16:
    """Minimal read-only FAT16 walker over a file-like object (CTRNAND)."""

    def __init__(self, fh):
        self.fh = fh
        fh.seek(0)
        bs = fh.read(0x200)
        (bps, spc, reserved, fats, self.root_entries, _total, _media, fat_size) = struct.unpack_from("<HBHBHHBH", bs, 0x0B)
        self.fat_off = reserved * bps
        self.root_off = self.fat_off + fats * fat_size * bps
        self.data_off = self.root_off + self.root_entries * 32
        self.cluster_size = spc * bps
        fh.seek(self.fat_off)
        self.fat = fh.read(fat_size * bps)

    def read_chain(self, cluster, size=None):
        out = bytearray()
        while 2 <= cluster < 0xFFF8 and (size is None or len(out) < size):
            self.fh.seek(self.data_off + (cluster - 2) * self.cluster_size)
            out += self.fh.read(self.cluster_size)
            cluster = struct.unpack_from("<H", self.fat, cluster * 2)[0]
        return bytes(out if size is None else out[:size])

    def list_dir(self, cluster=0):
        if cluster == 0:
            self.fh.seek(self.root_off)
            raw = self.fh.read(self.root_entries * 32)
        else:
            raw = self.read_chain(cluster)
        for i in range(0, len(raw), 32):
            e = raw[i:i + 32]
            if e[0] == 0:
                break
            if e[0] == 0xE5 or e[11] == 0x0F:
                continue
            name, ext = e[:8].decode("ascii", "replace").rstrip(), e[8:11].decode("ascii", "replace").rstrip()
            yield (f"{name}.{ext}" if ext else name), e[11], struct.unpack_from("<H", e, 26)[0], struct.unpack_from("<I", e, 28)[0]

    def walk(self, path):
        cluster = 0
        for part in path.strip("/").split("/"):
            for name, attr, start, _size in self.list_dir(cluster):
                if name.lower() == part.lower() and attr & 0x10:
                    cluster = start
                    break
            else:
                raise FileNotFoundError(path)
        return list(self.list_dir(cluster))


def firm_from_nand(nand_path, boot9, workdir):
    from pyctr.crypto import CryptoEngine
    from pyctr.type.nand import NAND
    from pyctr.type.ncch import NCCHReader

    nand = NAND(nand_path, crypto=CryptoEngine(boot9=boot9))
    fat = Fat16(nand.open_ctr_partition(0))
    for title in TITLES:
        try:
            entries = fat.walk(f"/title/{title}/content")
        except FileNotFoundError:
            continue
        content_id = None
        for name, _attr, start, size in entries:
            if name.lower().endswith(".tmd"):
                tmd = fat.read_chain(start, size)
                hdr = {0x10003: 0x240, 0x10004: 0x140, 0x10005: 0x80}[struct.unpack_from(">I", tmd, 0)[0]]
                version = struct.unpack_from(">H", tmd, hdr + 0x9C)[0]
                content_id = tmd[hdr + 0x9C4:hdr + 0x9C8].hex()
                print(f"TWL_FIRM {title.replace('/', '')} v{version}, content {content_id}")
        for name, _attr, start, size in entries:
            if name.lower().endswith(".app") and (content_id is None or name.lower().startswith(content_id)):
                app = workdir / name
                app.write_bytes(fat.read_chain(start, size))
                try:
                    with NCCHReader(app, crypto=nand._crypto) as ncch, ncch.exefs.open(".firm") as f:
                        return f.read()
                finally:
                    app.unlink()
    sys.exit("no TWL_FIRM title found in this NAND image")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nand")
    ap.add_argument("--boot9")
    ap.add_argument("--firm")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    if a.firm:
        firm = Path(a.firm).read_bytes()
    elif a.nand and a.boot9:
        firm = firm_from_nand(a.nand, a.boot9, out)
    else:
        ap.error("give --firm, or --nand and --boot9")

    modules = twlbg.firm_modules(firm)
    print("FIRM section 0 modules:", ", ".join(f"{n} ({len(c):#x})" for n, c in modules.items()))
    cxi = modules["TwlBg"]
    code = twlbg.unpack(cxi)
    lay = twlbg.layout(cxi)
    for label, (addr, pages, size) in (("text", lay["text"]), ("ro", lay["ro"]), ("data", lay["data"])):
        print(f"  {label}: {addr:#x} pages {pages:#x} size {size:#x}")
    print(f"  bss {lay['bss']:#x}, compressed {lay['compressed']}")
    for name, blob in (("TwlBg.cxi", cxi), ("TwlBg.dec.code", code)):
        (out / name).write_bytes(blob)
        print(f"{out / name}: {len(blob):#x} bytes, sha256 {hashlib.sha256(blob).hexdigest()}")


if __name__ == "__main__":
    main()
