"""New DS games of a round, with their HOME icons and names read from the ROM banners.

    python3 -I new_games.py --data <round dir>

Reads <round dir>/new-games.in.json: {"games": {gamecode: {"title", "series", "genre_de", "local", "coop"}}}: the
plan title, the Serien group (null: a genre group by the rules of layout.py), and the library values the folder rules
of folders_add.py read. <round dir>/roms/ holds per game <gamecode>-*.hdr and <gamecode>-*.banner (the ROM header,
its first 0x200 bytes, and the icon and title banner the header points to at 0x68, at least 0x840 bytes; cut
out of the ROM read only).
Writes <round dir>/new-games.json and <round dir>/icons/<gamecode>.png (32x32, the icon HOME shows). Per game also
the banner names, the console name (English banner lines without the publisher) and the forwarder title ID
NDSForwarder derives from the gamecode (00048004 + gamecode; a guess until the console is read).
"""
import argparse
import base64
import io
import json
import struct
import sys
from pathlib import Path

from PIL import Image

LANGS = ("JP", "EN", "FR", "DE", "IT", "ES")


def icon(banner):
    """32x32 RGBA from the 4bpp tiles and the BGR555 palette; the arithmetic of 3DSort's twl_icon_png_b64."""
    bits, pal = banner[0x20:0x220], struct.unpack("<16H", banner[0x220:0x240])
    img = Image.new("RGBA", (32, 32))
    px, k = img.load(), 0
    for ty in range(0, 32, 8):
        for tx in range(0, 32, 8):
            for y in range(8):
                for x in range(0, 8, 2):
                    byte = bits[k]
                    k += 1
                    for dx, v in ((0, byte & 15), (1, byte >> 4)):
                        c = pal[v]
                        px[tx + x + dx, ty + y] = (0, 0, 0, 0) if v == 0 else (
                            (c & 31) * 255 // 31, ((c >> 5) & 31) * 255 // 31, ((c >> 10) & 31) * 255 // 31, 255)
    return img


def b64(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, required=True, metavar="DIR", help="the round's folder")
    out_dir = ap.parse_args().data
    games = json.loads((out_dir / "new-games.in.json").read_text("utf-8"))["games"]
    roms = out_dir / "roms"
    (out_dir / "icons").mkdir(parents=True, exist_ok=True)
    out = []
    for code, game in games.items():
        found = sorted(roms.glob(f"{code}-*.hdr"))
        if len(found) != 1:
            sys.exit(f"{roms}: expected one {code}-*.hdr, found {len(found)}")
        header, banner = found[0].read_bytes(), found[0].with_suffix(".banner").read_bytes()
        if header[0xC:0x10].decode("latin-1") != code:
            sys.exit(f"{found[0].name}: gamecode {header[0xC:0x10]!r}, expected {code}")
        names = {lang: banner[0x240 + i * 0x100:0x340 + i * 0x100].decode("utf-16-le").split("\0")[0]
                 for i, lang in enumerate(LANGS)}
        small = icon(banner)
        small.save(out_dir / "icons" / f"{code}.png")
        out.append(dict(game, system="DS", gamecode=code, rom_title=header[:12].rstrip(b"\0").decode("latin-1"),
                        console=" ".join(names["EN"].split("\n")[:-1]), banner_names=names,
                        tid=f"00048004{code.encode().hex()}", icon=b64(small.resize((48, 48), Image.NEAREST))))
    (out_dir / "new-games.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", "utf-8")
    for g in out:
        print(f'{g["gamecode"]} {g["tid"]} {g["title"]!r} console {g["console"]!r} -> {g["series"]}')


main()
