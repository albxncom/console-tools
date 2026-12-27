#!/usr/bin/env python3
"""The eight saved HOME Menu layouts: MngFile.dat in SD extdata 0000165c (decrypted).

    python3 -I slots.py show <MngFile.dat>
    python3 -I slots.py identity <MngFile.dat> --out <new file>
    python3 -I slots.py compare <MngFile.dat> --slot N --proposal <layout.proposal.json> [--home <decrypted 00000098>]

show: what each slot holds. identity: decode every saved slot and encode it again into --out (cmp must be silent).
compare: every difference between slot N and a proposal written by apply.py, by title and cell.

Format, read from the HOME Menu code (EUR 11.17) and checked against files HOME wrote:
  0x0      u32 0 (HOME discards the file when this is not 0 or the size is not 0x4D1280; there is no checksum)
  0x4      u8[8], 1 = slot holds a layout
  0xC      8 x 0x3000: a Launcher.dat copy (0x2558 bytes, the rest of each 0x3000 is never written)
  0x18010  8 x 0x2DA0: a SaveData.dat copy
  0x2ED10  8 x 0xD4A8: a BadgeMngFile.dat copy
  0x99280  8 x 0x4B000 and 0x2F1280 8 x 0x3C000: the two screenshots of each slot
Loading a slot copies the title IDs, positions, folders, folder definitions and folder numbers of both copies into
the live files, and the placed count and the 360 placement records of the badge copy. This module rewrites exactly
those parts of one slot and nothing else in the file.

The SaveData.dat copy also holds the slot's theme, which HOME applies when it loads the slot: 8 bytes at 0x13B8 (u32
content index, u8 DLC variation, u8 type, two unused), ten such entries for theme shuffle from 0x13C0 and the shuffle
switch at 0x141B. Type 0 with every byte 0 is no theme, the white HOME Menu; type 1 is a theme of HOME's own RomFS
(Red, Blue, Yellow, Pink, Black; which index is which colour is not established here); type 2 is content `index` of
the theme DLC title 0004008C000098<variation>. write_slot sets the entry only when it is handed one, and never
touches the shuffle fields.
"""
import argparse
import json
import struct
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
for folder in (HERE, HERE / "vendor" / "3dsort"):   # python3 -I leaves the script's folder off the path
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from core import badges as bdg  # noqa: E402
from core.icons import cache_index, smdh_entry  # noqa: E402
from core import launcher as ln  # noqa: E402
from core import layout as grid  # noqa: E402
from core import savedata as sv  # noqa: E402

SIZE = 0x4D1280
SLOTS = 8
OFF_FLAGS = 0x4
# part: (offset of slot 1, distance between slots, bytes HOME reads and writes)
PARTS = {"launcher": (0xC, 0x3000, 0x2558), "save": (0x18010, 0x2DA0, 0x2DA0), "badges": (0x2ED10, 0xD4A8, 0xD4A8),
         "top screenshot": (0x99280, 0x4B000, 0x4B000), "bottom screenshot": (0x2F1280, 0x3C000, 0x3C000)}
WRITTEN = ("launcher", "save", "badges")   # the only parts write_slot may change
NO_TID = 0xFFFFFFFFFFFFFFFF
NONE = 0xFFFFFFFF
NAME_BYTES = ln.NAME_BYTES
OFF_THEME, OFF_SHUFFLE_ON = 0x13B8, 0x141B   # in the SaveData.dat copy
NO_THEME = bytes(8)
BADGE_COUNT, BADGE_PLACED, BADGE_USED, BADGE_INFO_SIZE, BADGE_PLACED_COUNT = 0x8, 0xC, 0x358, 0x28, 0x10
RECORD = 24


class SlotError(Exception):
    pass


def check_file(raw):
    if len(raw) != SIZE:
        raise SlotError(f"MngFile.dat has {len(raw):#x} bytes, expected {SIZE:#x}.")
    if struct.unpack_from("<I", raw, 0)[0]:
        raise SlotError("MngFile.dat: the header word at 0x0 is not 0.")


def saved(raw, n):
    return raw[OFF_FLAGS + n - 1] != 0


def span(n, part):
    """(start, end) of `part` of slot n (1 to 8)."""
    if not 1 <= n <= SLOTS:
        raise SlotError(f"There is no slot {n}: slots are 1 to {SLOTS}.")
    first, step, size = PARTS[part]
    return first + (n - 1) * step, first + (n - 1) * step + size


def changed_ranges(a, b):
    """[(start, end)] of every run of bytes that differs between two files of the same size."""
    if len(a) != len(b):
        raise SlotError("The two files differ in size.")
    out, step = [], 4096
    for i in range(0, len(a), step):
        if a[i:i + step] == b[i:i + step]:
            continue
        for j in range(i, min(i + step, len(a))):
            if a[j] != b[j]:
                if out and out[-1][1] == j:
                    out[-1][1] = j + 1
                else:
                    out.append([j, j + 1])
    return [tuple(r) for r in out]


def locate(offset):
    """Which part of the file an offset belongs to, for reports."""
    if offset < OFF_FLAGS:
        return "header word"
    if offset < OFF_FLAGS + SLOTS:
        return f"flag of slot {offset - OFF_FLAGS + 1}"
    for part, (first, step, size) in PARTS.items():
        if first <= offset < first + SLOTS * step:
            n, rel = divmod(offset - first, step)
            return f"slot {n + 1} {part} +{rel:#x}" + ("" if rel < size else " (behind the copy)")
    return "padding"


def outside(ranges, n):
    """The ranges that are not inside the three written parts of slot n."""
    spans = [span(n, part) for part in WRITTEN]
    return [(a, b) for a, b in ranges if not any(s <= a and b <= e for s, e in spans)]


def describe(ranges, limit=12):
    lines = [f"{a:#x}-{b - 1:#x} ({b - a} bytes): {locate(a)}" for a, b in ranges[:limit]]
    return lines + ([f"... and {len(ranges) - limit} more"] if len(ranges) > limit else [])


# ---- badge copy ----------------------------------------------------------------
def badge_idents(mng):
    """{catalogue index: 16-byte identity} of a BadgeMngFile; the collection must be one block from index 0."""
    count = struct.unpack_from("<I", mng, BADGE_COUNT)[0]
    used = [i for i in range(1000) if mng[BADGE_USED + i // 8] & (1 << (i % 8))]
    if count > 1000 or used != list(range(count)):
        raise SlotError(f"Badge catalogue: the header counts {count} badges, the used bits name {len(used)}; "
                        "not one block from index 0, which this tool does not write.")
    return {i: bytes(mng[bdg.INFO + i * BADGE_INFO_SIZE:bdg.INFO + i * BADGE_INFO_SIZE + 16]) for i in used}


def _match(ident):
    # what HOME compares when it loads a slot: badge ID, set ID and sub ID
    return ident[4:12], ident[14:16]


def build_badges(base, records):
    """`base` (a BadgeMngFile) with exactly these placements: [(catalogue index, position, folder field)].
    The records fill the table from its start, as HOME reads only the first `placed` of them."""
    idents = badge_idents(base)
    if len(records) > 360:
        raise SlotError(f"{len(records)} placed badges; the table holds 360.")
    out = bytearray(base)
    for r in range(360):
        off = bdg.LAYOUT + r * RECORD
        if r < len(records):
            index, pos, folder = records[r]
            out[off:off + RECORD] = idents[index] + struct.pack("<II", pos, folder)
        else:
            out[off:off + RECORD] = bdg.EMPTY_RECORD
    struct.pack_into("<I", out, BADGE_PLACED, len(records))
    counts = Counter(index for index, _, _ in records)
    for index in idents:
        struct.pack_into("<H", out, bdg.INFO + index * BADGE_INFO_SIZE + BADGE_PLACED_COUNT, counts[index])
    return bytes(out)


def badge_records(st):
    """The staging badge layout as file records, in key order."""
    out = []
    for key in sorted(st["badge_layout"]):
        b = st["badge_layout"][key]
        if b.get("decoration") is not None:
            out.append((b["badge"], st["folder_defs"][b["decoration"]]["pos"], bdg.DECORATION))
        else:
            out.append((b["badge"], b["pos"], NONE if b["folder"] == -1 else b["folder"]))
    return out


# ---- reading -------------------------------------------------------------------
def _titles(buf, off_tid, off_pos, off_folder):
    tids = struct.unpack_from("<360Q", buf, off_tid)
    pos = struct.unpack_from("<360h", buf, off_pos)
    folder = struct.unpack_from("<360b", buf, off_folder)
    return [(i, tids[i], folder[i], pos[i]) for i in range(360) if tids[i] not in (0, NO_TID) and pos[i] >= 0]


def _folder_name(launcher, fid):
    raw = bytes(launcher[ln.OFF_FOLDER_NAME + fid * NAME_BYTES:ln.OFF_FOLDER_NAME + (fid + 1) * NAME_BYTES])
    return raw.decode("utf-16-le", "replace").split("\0", 1)[0]


def theme_entry(theme):
    """A plan's "theme" as the 8 bytes of a slot: "none", {"type": 1, "index": i} (a theme of HOME's RomFS) or
    {"type": 2, "variation": 0 to 9, "index": i} (a content of a theme DLC title)."""
    if theme == "none":
        return NO_THEME
    ok = isinstance(theme, dict) and theme.get("type") in (1, 2) and type(theme.get("index")) is int \
        and 0 <= theme["index"] <= 0xFFFFFFFF and set(theme) <= {"type", "index", "variation"}
    variation = theme.get("variation", 0) if ok else None
    if not ok or type(variation) is not int or not 0 <= variation <= (9 if theme["type"] == 2 else 0):
        raise ValueError('theme must be "none", {"type": 1, "index": i} or {"type": 2, "variation": 0 to 9, '
                         '"index": i}.')
    return struct.pack("<IBBH", theme["index"], variation, theme["type"], 0)


def theme_text(entry):
    index, variation, kind = struct.unpack_from("<IBB", entry)
    if entry == NO_THEME:
        return "none (the white HOME Menu)"
    if kind == 1 and not variation and entry[6:] == bytes(2):
        return f"built-in theme {index}"
    if kind == 2 and entry[6:] == bytes(2):
        return f"content {index} of theme DLC variation {variation:02d}"
    return f"entry {entry.hex()}"


def read_slot(raw, n, badge_base=None):
    """Slot n as {"st": the layout in 3DSort's staging shape, "numbers": {fid: (Launcher copy, SaveData copy)},
    "next_number", "notes", "theme": the 8 bytes of its theme entry, "shuffle": its theme shuffle switch}. Badges
    are named by their index in `badge_base` (a BadgeMngFile, default the slot's own copy), matched the way HOME
    matches them when it loads the slot."""
    check_file(raw)
    if not saved(raw, n):
        raise SlotError(f"Slot {n} holds no layout (its flag is 0).")
    launcher, save, badges = (bytes(raw[a:b]) for a, b in (span(n, part) for part in WRITTEN))
    notes = []
    st = {"tids": {}, "folders": {}, "game_pos": {}, "nand_tids": {}, "nand_folder": {}, "nand_pos": {},
          "folder_defs": {}, "cart_pos": None, "badge_layout": {}, "folders_known": True}
    for i, tid, folder, pos in _titles(save, sv.OFF_TID, sv.OFF_POS, sv.OFF_FOLDER):
        st["tids"][i], st["folders"][i], st["game_pos"][i] = tid, folder, pos
    for i, tid, folder, pos in _titles(launcher, ln.OFF_TID, ln.OFF_POS, ln.OFF_FOLDER):
        st["nand_tids"][i], st["nand_folder"][i], st["nand_pos"][i] = tid, folder, pos
    tiles = struct.unpack_from("<60h", launcher, ln.OFF_FOLDER_POS)
    rows = struct.unpack_from("<60B", launcher, ln.OFF_FOLDER_ROWS)
    for fid in range(60):
        if tiles[fid] >= 0:
            st["folder_defs"][fid] = {"name": _folder_name(launcher, fid), "pos": tiles[fid], "rows": rows[fid]}
    cart = struct.unpack_from("<H", launcher, ln.OFF_CART_POS)[0]
    st["cart_pos"] = cart if cart < 360 else None
    numbers = {fid: (struct.unpack_from("<I", launcher, ln.OFF_FOLDER_NUM + fid * 4)[0],
                     struct.unpack_from("<I", save, sv.OFF_FOLDER_NUM + fid * 4)[0]) for fid in range(60)}
    for label, tids, folders in (("SD", st["tids"], st["folders"]), ("NAND", st["nand_tids"], st["nand_folder"])):
        if len(set(tids.values())) != len(tids):
            notes.append(f"{label} titles: a title ID is listed twice.")
        dead = sorted({f for f in folders.values() if f != -1 and f not in st["folder_defs"]})
        if dead:
            notes.append(f"{label} titles point at folder(s) {dead}, which the slot does not define.")

    base = badges if badge_base is None else bytes(badge_base)
    by_match = {_match(ident): index for index, ident in badge_idents(base).items()}
    by_tile = {d["pos"]: fid for fid, d in st["folder_defs"].items()}
    placed = struct.unpack_from("<I", badges, BADGE_PLACED)[0]
    if placed > 360:
        raise SlotError(f"Slot {n}: the badge copy counts {placed} placed badges.")
    for r in range(360):
        rec = badges[bdg.LAYOUT + r * RECORD:bdg.LAYOUT + (r + 1) * RECORD]
        if rec in (bdg.EMPTY_RECORD, bytes(RECORD)):
            if r < placed:
                notes.append(f"Badge record {r} is free inside the first {placed} records.")
            continue
        if r >= placed:
            notes.append(f"Badge record {r} lies behind the {placed} placed records; HOME ignores it.")
            continue
        index = by_match.get(_match(rec[:16]))
        pos, folder = struct.unpack_from("<II", rec, 16)
        if index is None:
            notes.append(f"Badge record {r} names a badge that is not in the collection; it is dropped.")
        elif folder == bdg.DECORATION:
            if pos not in by_tile:
                notes.append(f"Badge record {r} is a folder icon at HOME cell {pos + 1}, where no folder sits; "
                             "it is dropped.")
            else:
                st["badge_layout"][r] = {"badge": index, "folder": -1, "pos": 0, "decoration": by_tile[pos]}
        else:
            st["badge_layout"][r] = {"badge": index, "folder": -1 if folder == NONE else folder, "pos": pos,
                                     "decoration": None}
    return {"st": st, "numbers": numbers,
            "next_number": struct.unpack_from("<I", launcher, ln.OFF_NEXT_FOLDER_NUM)[0], "notes": notes,
            "theme": save[OFF_THEME:OFF_THEME + 8], "shuffle": bool(save[OFF_SHUFFLE_ON])}


def summary(st):
    """What a slot means, without the array indices: used to compare a written slot with the wanted layout."""
    return {"sd": sorted((st["tids"][i], st["folders"][i], st["game_pos"][i]) for i in st["tids"]),
            "nand": sorted((st["nand_tids"][i], st["nand_folder"][i], st["nand_pos"][i]) for i in st["nand_tids"]),
            "folders": {fid: (d["name"], d["pos"], d["rows"]) for fid, d in sorted(st["folder_defs"].items())},
            "cart": st["cart_pos"],
            "badges": sorted((b["badge"], b["folder"], b["pos"], -1 if b.get("decoration") is None else b["decoration"])
                             for b in st["badge_layout"].values())}


# ---- writing -------------------------------------------------------------------
def problems(st, idents):
    out = list(grid.issues(st))
    for label, tids in (("SD", st["tids"]), ("NAND", st["nand_tids"])):
        if len(tids) > 360:
            out.append(f"{len(tids)} {label} titles; a layout holds 360.")
        if len(set(tids.values())) != len(tids):
            out.append(f"A {label} title is listed twice.")
        if any(tid in (0, NO_TID) for tid in tids.values()):
            out.append(f"An {label} title has no title ID.")
    if set(st["nand_pos"]) != set(st["nand_tids"]) or set(st["nand_folder"]) != set(st["nand_tids"]):
        out.append("The NAND titles and their positions do not belong together.")
    for fid, d in st["folder_defs"].items():
        if type(fid) is not int or not 0 <= fid < 60:
            out.append(f"Folder id {fid} is outside 0 to 59.")
        if not d["name"] or len(d["name"].encode("utf-16-le")) > ln.NAME_MAX_PAYLOAD or "\0" in d["name"]:
            out.append(f'Folder name "{d["name"]}" must be 1 to 16 characters (UTF-16 units).')
        if type(d["rows"]) is not int or not 1 <= d["rows"] <= 255:
            out.append(f'Folder "{d["name"]}": rows {d["rows"]} is not valid.')
    if st["cart_pos"] is not None and not 0 <= st["cart_pos"] < 360:
        out.append("The Game Card is outside the grid.")
    icons = Counter()
    if len(st["badge_layout"]) > 360:
        out.append(f"{len(st['badge_layout'])} placed badges; the table holds 360.")
    for b in st["badge_layout"].values():
        if b["badge"] not in idents:
            out.append(f"Badge {b['badge']} is not in the collection.")
        elif b.get("decoration") is not None:
            icons[b["decoration"]] += 1
            if b["decoration"] not in st["folder_defs"]:
                out.append(f"A folder icon belongs to folder {b['decoration']}, which does not exist.")
            if struct.unpack_from("<H", idents[b["badge"]], 14)[0]:
                out.append(f"Badge {b['badge']} is one piece of a larger badge and cannot be a folder icon.")
    out += [f"Folder {fid} has {count} icons." for fid, count in icons.items() if count > 1]
    return out


def _put_titles(buf, off_tid, off_pos, off_folder, entries):
    # HOME's own order when it serializes a layout: the HOME grid by cell, then every folder by cell
    entries = sorted(entries, key=lambda e: (e[1] != -1, e[1], e[2]))
    for i in range(360):
        tid, folder, pos = entries[i] if i < len(entries) else (NO_TID, -1, -1)
        struct.pack_into("<Q", buf, off_tid + i * 8, tid)
        struct.pack_into("<h", buf, off_pos + i * 2, pos)
        struct.pack_into("<b", buf, off_folder + i, folder)


def write_slot(raw, n, st, badge_base=None, theme=None):
    """The file with slot n holding the layout `st`; every byte outside the slot's Launcher, SaveData and badge
    copies is untouched (checked before returning). `badge_base`: the BadgeMngFile whose catalogue the slot's
    badge copy takes over, default the slot's own copy. `theme`: the 8 bytes of theme_entry() for the slot's theme;
    without it the slot keeps the one it has."""
    before = read_slot(raw, n, badge_base)
    if theme is not None and theme != before["theme"] and before["shuffle"]:
        raise SlotError(f"Slot {n} was saved with theme shuffle on, which a single theme does not replace. Turn "
                        "shuffle off on the console, save the layout into the slot again and pull.")
    spans = {part: span(n, part) for part in WRITTEN}
    launcher, save, badges = (bytearray(raw[a:b]) for a, b in spans.values())
    base = bytes(badges) if badge_base is None else bytes(badge_base)
    if len(base) != bdg.MNG_SIZE or struct.unpack_from("<I", base, 0)[0]:
        raise SlotError("The badge collection file is not a valid BadgeMngFile.dat.")
    idents = badge_idents(base)
    found = problems(st, idents)
    if found:
        raise SlotError("The layout is not valid: " + "; ".join(found[:5]))

    _put_titles(save, sv.OFF_TID, sv.OFF_POS, sv.OFF_FOLDER,
                [(st["tids"][i], st["folders"][i], st["game_pos"][i]) for i in st["tids"]])
    _put_titles(launcher, ln.OFF_TID, ln.OFF_POS, ln.OFF_FOLDER,
                [(st["nand_tids"][i], st["nand_folder"][i], st["nand_pos"][i]) for i in st["nand_tids"]])
    if st["cart_pos"] is not None:
        struct.pack_into("<H", launcher, ln.OFF_CART_POS, st["cart_pos"])
    next_number = before["next_number"]
    for fid in range(60):
        name_off = ln.OFF_FOLDER_NAME + fid * NAME_BYTES
        if fid in st["folder_defs"]:
            d = st["folder_defs"][fid]
            struct.pack_into("<h", launcher, ln.OFF_FOLDER_POS + fid * 2, d["pos"])
            struct.pack_into("<B", launcher, ln.OFF_FOLDER_ROWS + fid, d["rows"])
            if _folder_name(launcher, fid) != d["name"]:
                launcher[name_off:name_off + NAME_BYTES] = d["name"].encode("utf-16-le").ljust(NAME_BYTES, b"\0")
            # HOME drops a folder's SD titles when its number differs between the two files
            a, b = before["numbers"][fid]
            number = a
            if a != b or not a or fid not in before["st"]["folder_defs"]:
                number, next_number = next_number, next_number + 1
        elif fid in before["st"]["folder_defs"]:
            struct.pack_into("<h", launcher, ln.OFF_FOLDER_POS + fid * 2, -1)
            struct.pack_into("<B", launcher, ln.OFF_FOLDER_ROWS + fid, 2)
            launcher[name_off:name_off + NAME_BYTES] = bytes(NAME_BYTES)
            number = 0
        else:
            continue
        struct.pack_into("<I", launcher, ln.OFF_FOLDER_NUM + fid * 4, number)
        struct.pack_into("<I", save, sv.OFF_FOLDER_NUM + fid * 4, number)
    if next_number != before["next_number"]:
        struct.pack_into("<I", launcher, ln.OFF_NEXT_FOLDER_NUM, next_number)
        launcher[ln.OFF_NEXT_FOLDER_NUM_MIRROR] = next_number & 0xFF
    badges = build_badges(base, badge_records(st))
    if theme is not None:
        save[OFF_THEME:OFF_THEME + 8] = theme

    out = bytearray(raw)
    for part, new in (("launcher", launcher), ("save", save), ("badges", badges)):
        a, b = spans[part]
        out[a:b] = new
    out = bytes(out)
    stray = outside(changed_ranges(raw, out), n)
    if len(out) != SIZE or stray:
        raise SlotError("Internal error: bytes outside the slot would change: " + "; ".join(describe(stray)))
    after = read_slot(out, n, badge_base)
    if summary(after["st"]) != summary(st) or after["notes"]:
        raise SlotError("Internal error: the written slot does not read back as the wanted layout. "
                        + " ".join(after["notes"][:3]))
    if after["theme"] != (before["theme"] if theme is None else theme) or after["shuffle"] != before["shuffle"]:
        raise SlotError("Internal error: the written slot does not read back with the wanted theme.")
    wrong = [fid for fid in st["folder_defs"] if after["numbers"][fid][0] != after["numbers"][fid][1]
             or not after["numbers"][fid][0]]
    if wrong:
        raise SlotError(f"Internal error: folder numbers of {wrong} are not set in both copies.")
    return out


def stale_numbers(slot):
    """Folders of a read slot whose two numbers differ or are 0; write_slot gives them a fresh one."""
    return {fid: slot["numbers"][fid] for fid in slot["st"]["folder_defs"]
            if slot["numbers"][fid][0] != slot["numbers"][fid][1] or not slot["numbers"][fid][0]}


# ---- command line --------------------------------------------------------------
def cell(pos, rows):
    return f"c{pos // rows + 1}r{pos % rows + 1}"


def cmd_show(raw):
    check_file(raw)
    print(f"{'slot':<6}{'saved':<7}{'NAND':>5}{'SD':>5}{'folders':>9}{'card':>7}{'badges':>8}{'icons':>7}"
          f"{'collection':>12}  theme")
    for n in range(1, SLOTS + 1):
        if not saved(raw, n):
            print(f"{n:<6}{'no':<7}")
            continue
        slot = read_slot(raw, n)
        st = slot["st"]
        a, _ = span(n, "badges")
        icons = sum(1 for b in st["badge_layout"].values() if b["decoration"] is not None)
        card = "-" if st["cart_pos"] is None else str(st["cart_pos"] + 1)
        print(f"{n:<6}{'yes':<7}{len(st['nand_tids']):>5}{len(st['tids']):>5}{len(st['folder_defs']):>9}{card:>7}"
              f"{len(st['badge_layout']) - icons:>8}{icons:>7}{struct.unpack_from('<I', raw, a + BADGE_COUNT)[0]:>12}"
              f"  {theme_text(slot['theme'])}{', shuffle on' if slot['shuffle'] else ''}")
        for note in slot["notes"] + [f"folder {fid}: number {x} in the Launcher copy, {y} in the SaveData copy"
                                     for fid, (x, y) in stale_numbers(slot).items()]:
            print(f"      note: {note}")
    print("card: HOME cell of the Game Card, counted from 1. collection: badges in the slot's own catalogue copy.")
    return 0


def reencode(raw):
    out = bytes(raw)
    done = []
    for n in range(1, SLOTS + 1):
        if saved(raw, n):
            out = write_slot(out, n, read_slot(out, n)["st"])
            done.append(n)
    return out, done


def cmd_identity(raw, target):
    out, done = reencode(raw)
    Path(target).write_bytes(out)
    ranges = changed_ranges(raw, out)
    print(f"decoded and encoded again: slots {', '.join(map(str, done)) or 'none'}; "
          f"copied as they are (not saved): {', '.join(str(n) for n in range(1, SLOTS + 1) if n not in done) or 'none'}")
    for line in describe(ranges):
        print(f"  differs: {line}")
    print("identical" if not ranges else f"NOT identical: {len(ranges)} range(s) differ")
    return 0 if not ranges else 1


def home_names(tree):
    """{title ID: name} from HOME's icon cache in a decrypted 00000098 tree."""
    from apply import entry_names   # apply.py imports this module, so not at the top
    user = Path(tree) / "user"
    cached = (user / "CacheD.dat").read_bytes()
    return {tid: entry_names(smdh_entry(cached, index))[3]
            for tid, index in cache_index((user / "Cache.dat").read_bytes()).items()}


def cmd_compare(raw, n, proposal, home):
    prop = json.loads(Path(proposal).read_text("utf-8"))
    rows = prop["rows"]
    st = read_slot(raw, n)["st"]
    names = {} if home is None else home_names(home)
    want = {}
    for g in prop["groups"]:
        for t in g["titles"]:
            want[int(t["tid"], 16)] = t["cell"]
            names.setdefault(int(t["tid"], 16), t["console"])
    for u in prop["unplanned"]:
        names.setdefault(int(u["tid"], 16), u["name"])
        if u["to"] != "-":
            want[int(u["tid"], 16)] = u["to"]
    fnames = {fid: d["name"] for fid, d in st["folder_defs"].items()}
    got = {}
    for tids, folders, positions in ((st["tids"], st["folders"], st["game_pos"]),
                                     (st["nand_tids"], st["nand_folder"], st["nand_pos"])):
        for i, tid in tids.items():
            f = folders[i]
            got[tid] = cell(positions[i], rows) if f == -1 else f"{fnames.get(f, f'folder {f}')} #{positions[i] + 1}"

    def name(tid):
        return f'"{names[tid]}" {tid:016x}' if names.get(tid) else f"{tid:016x}"
    lines = [f"{name(tid)}: slot {got[tid]}, proposal {want[tid]}" for tid in want if tid in got and got[tid] != want[tid]]
    lines += [f"{name(tid)}: not in the slot, proposal {want[tid]}" for tid in want if tid not in got]
    lines += [f"{name(tid)}: slot {got[tid]}, not in the proposal" for tid in got if tid not in want]
    tiles = {d["name"]: cell(d["pos"], rows) for d in st["folder_defs"].values()}
    planned = {fname: cell(pos, rows) for fname, pos in prop["folder_pos"].items()}
    for fname in sorted(set(tiles) | set(planned)):
        if tiles.get(fname) != planned.get(fname):
            lines.append(f"folder {fname}: slot {tiles.get(fname, 'none')}, proposal {planned.get(fname, 'none')}")
    card = None if st["cart_pos"] is None else cell(st["cart_pos"], rows)
    if prop.get("cart") != card:
        lines.append(f"Game Card: slot {card}, proposal {prop.get('cart')}")
    placed = {cell(b["pos"], rows): b["badge"] for b in st["badge_layout"].values()
              if b["decoration"] is None and b["folder"] == -1}
    for where in sorted(set(placed) | set(prop["badges"])):
        if placed.get(where) != prop["badges"].get(where):
            lines.append(f"badge at {where}: slot {placed.get(where)}, proposal {prop['badges'].get(where)}")
    inside = sum(1 for b in st["badge_layout"].values() if b["decoration"] is None and b["folder"] != -1)
    if inside:
        lines.append(f"{inside} badge(s) inside folders; the proposal places none there")
    icons = {fnames[b["decoration"]]: b["badge"] for b in st["badge_layout"].values() if b["decoration"] is not None}
    for fname, badge in sorted(prop.get("decorations", {}).items()):
        if icons.get(fname) != badge:
            lines.append(f"icon of folder {fname}: slot badge {icons.get(fname)}, proposal badge {badge}")
    print(f"slot {n} against {Path(proposal).name}: {len(want)} titles in the proposal, {len(got)} in the slot, "
          f"{len(prop['badges'])} banner tiles, {len(prop.get('decorations', {}))} folder icons, "
          f"{len(planned)} folders")
    for line in lines:
        print(f"  {line}")
    print("no deviation" if not lines else f"{len(lines)} deviation(s)")
    return 0 if not lines else 1


def main(argv=None):
    p = argparse.ArgumentParser(description="Read the eight saved HOME Menu layouts in a decrypted MngFile.dat "
                                            "(SD extdata 0000165c). Writing a slot is apply.py --slot N.")
    sub = p.add_subparsers(dest="command", required=True)
    for name, text in (("show", "what each slot holds"),
                       ("identity", "decode and encode every saved slot again; the result must be the same file"),
                       ("compare", "every difference between a slot and a proposal of apply.py")):
        s = sub.add_parser(name, help=text, description=text)
        s.add_argument("file", help="decrypted MngFile.dat")
    sub.choices["identity"].add_argument("--out", required=True, help="where the re-encoded file is written")
    sub.choices["compare"].add_argument("--slot", type=int, required=True, choices=range(1, SLOTS + 1))
    sub.choices["compare"].add_argument("--proposal", required=True, help="layout.proposal.json written by apply.py")
    sub.choices["compare"].add_argument("--home", help="decrypted HOME extdata (00000098) for the names of titles "
                                                       "the proposal does not know")
    args = p.parse_args(argv)
    try:
        raw = Path(args.file).read_bytes()
        if args.command == "show":
            return cmd_show(raw)
        if args.command == "identity":
            return cmd_identity(raw, args.out)
        return cmd_compare(raw, args.slot, args.proposal, args.home)
    except (SlotError, OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
