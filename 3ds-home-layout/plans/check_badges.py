"""After a badge set append: every pre-existing badge record and image is byte-identical.

    python3 -I check_badges.py <000014d1 before> <000014d1 after>

Both are save3ds extracts of the badge extdata (user/BadgeMngFile.dat, user/BadgeData.dat). Offsets from 3dbrew as
listed in 3dstocktheme tools/badges/README.md, not from badge_sets.py. Compares, for the sets and badges of <before>:
badge records, set records, set and badge names, set icons, 64x64 and 32x32 images, the used bits, the layout table
and the header fields an append must not touch; then lists every differing byte range of both files and says which
area it lies in. Exit 1 if a pre-existing area differs.
"""
import argparse
import sys
from pathlib import Path

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("before", type=Path, help="decrypted 000014d1 before the append")
ap.add_argument("after", type=Path, help="decrypted 000014d1 after the append")
args = ap.parse_args()
before, after = args.before / "user", args.after / "user"
mb, ma = (p.joinpath("BadgeMngFile.dat").read_bytes() for p in (before, after))
db, da = (p.joinpath("BadgeData.dat").read_bytes() for p in (before, after))
u32 = lambda b, o: int.from_bytes(b[o:o + 4], "little")  # noqa: E731
sets, badges = u32(mb, 0x4), u32(mb, 0x8)
NAME = 16 * 0x8A
MNG = {"header 0x0 (zero)": (0x0, 4), "placed count 0xC": (0xC, 4), "case view 0x10": (0x10, 8),
       "NNID field 0x1C": (0x1C, 4), "area 0x20-0x358": (0x20, 0x338), "layout table": (0xB2E8, 360 * 0x18)}
MNG.update({f"badge record {i}": (0x3E8 + i * 0x28, 0x28) for i in range(badges)})
MNG.update({f"set record {s}": (0xA028 + s * 0x30, 0x30) for s in range(sets)})
DATA = {}
DATA.update({f"set name {s}": (s * NAME, NAME) for s in range(sets)})
DATA.update({f"badge name {i}": (0x35E80 + i * NAME, NAME) for i in range(badges)})
DATA.update({f"set icon {s}": (0x250F80 + s * 0x2000, 0x2000) for s in range(sets)})
DATA.update({f"image 64 {i}": (0x318F80 + i * 0x2800, 0x2800) for i in range(badges)})
DATA.update({f"image 32 {i}": (0xCDCF80 + i * 0xA00, 0xA00) for i in range(badges)})
new_sets, new_badges = u32(ma, 0x4), u32(ma, 0x8)
NEW_MNG = {"header counts 0x4-0x1B": (0x4, 0x18), "used-badge bits": (0x358, 0x80), "used-set bits": (0x3D8, 0x10)}
NEW_MNG.update({f"new badge record {i}": (0x3E8 + i * 0x28, 0x28) for i in range(badges, new_badges)})
NEW_MNG.update({f"new set record {s}": (0xA028 + s * 0x30, 0x30) for s in range(sets, new_sets)})
NEW_DATA = {f"new set name {s}": (s * NAME, NAME) for s in range(sets, new_sets)}
NEW_DATA.update({f"new set icon {s}": (0x250F80 + s * 0x2000, 0x2000) for s in range(sets, new_sets)})
for i in range(badges, new_badges):
    NEW_DATA.update({f"new badge name {i}": (0x35E80 + i * NAME, NAME), f"new image 64 {i}": (0x318F80 + i * 0x2800, 0x2800),
                     f"new image 32 {i}": (0xCDCF80 + i * 0xA00, 0xA00)})
fails = []
for label, (a, b, areas) in {"BadgeMngFile.dat": (mb, ma, MNG), "BadgeData.dat": (db, da, DATA)}.items():
    if len(a) != len(b):
        fails.append(f"{label}: size {len(a)} -> {len(b)}")
    bad = [k for k, (o, n) in areas.items() if a[o:o + n] != b[o:o + n]]
    fails += [f"{label}: {k}" for k in bad]
    print(f"{label}: {len(areas) - len(bad)} of {len(areas)} pre-existing areas byte-identical")
    diff, start = [], None
    for i in range(min(len(a), len(b)) + 1):
        d = i < min(len(a), len(b)) and a[i] != b[i]
        if d and start is None:
            start = i
        elif not d and start is not None:
            diff.append((start, i))
            start = None
    known = dict(areas, **(NEW_MNG if label.startswith("BadgeMng") else NEW_DATA))
    where = {}
    for s, e in diff:
        hit = [k for k, (o, n) in known.items() if o <= s and e <= o + n]
        where.setdefault(hit[0] if hit else f"outside every known area: 0x{s:X}-0x{e - 1:X}", []).append((s, e))
    fails += [f"{label}: {k}" for k in where if k.startswith("outside")]
    for k, ranges in where.items():
        print(f"  changed in {k}: {len(ranges)} range(s), {sum(e - s for s, e in ranges)} bytes")
for o, n, name in ((0x358, (badges + 7) // 8, "used-badge bits"), (0x3D8, (sets + 7) // 8, "used-set bits")):
    old = int.from_bytes(mb[o:o + n], "little") & ((1 << (badges if o == 0x358 else sets)) - 1)
    new = int.from_bytes(ma[o:o + n], "little") & ((1 << (badges if o == 0x358 else sets)) - 1)
    print(f"{name} of the pre-existing {'badges' if o == 0x358 else 'sets'}: {'equal' if old == new else 'DIFFER'}")
    if old != new:
        fails.append(name)
print(f"header: sets {sets} -> {u32(ma, 0x4)}, badges {badges} -> {u32(ma, 0x8)}, total 0x{u32(mb, 0x18):X} -> "
      f"0x{u32(ma, 0x18):X}")
print("pre-existing records and images:", "DIFFER: " + ", ".join(fails[:10]) if fails else "byte-identical")
sys.exit(1 if fails else 0)
