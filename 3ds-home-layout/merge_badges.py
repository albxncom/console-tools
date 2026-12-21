#!/usr/bin/env python3
"""Merge the last badge set into the set right before it, in a mirror of the SD card, without moving a badge.

    python3 -I merge_badges.py --sd <mirror> --set <last set> --into <the set before it> [--keys <dir>]
                               [--data <state dir>] [--badge-data <dir>] [--badges-dir <round>/badges] [--write]

Why this works: the HOME Menu builds the badge case from index ranges. A set's part of the case runs from its start
index to the next set's start index (EUR 11.17 HOME code, the list builder at 0x28f67c reads each set record's start
index); the set ID a badge carries plays no part in it. So the set that append_badges.py added last joins the one
before it when its set record goes: every badge keeps its index, its images and its badge ID. The badges also take
the earlier set's ID, which is part of a badge's identity, so every placement that names one of them is rewritten:
in the live layout and in each saved layout whose copy of the collection holds the set. Only the last set can be
merged, and only into the set right before it.

It decrypts extdata 000014d1 and 0000165c of the mirror, checks the result against the input field by field, and
with --write imports both, each decrypted again and compared; when the second import fails, the first is put back.
After a write it notes the merged set in <badge-data>/merged.json (for plans/make_plans.py, which otherwise takes
the set for one that is still on the console) and, with --badges-dir, moves the set's PNGs into the other set's
folder there. Run it after the slot writes of a round and before ftp_sync.py push: the plans of that round still
name the set that goes away.
"""
import argparse
import datetime
import json
import shutil
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:   # python3 -I leaves the script's folder off the path
    sys.path.insert(0, str(HERE))

import apply  # noqa: E402
import slots  # noqa: E402
from apply import ApplyError, BADGE_EXTDATA_ID, SLOTS_EXTDATA_ID  # noqa: E402
from core import badges as bdg  # noqa: E402

# BadgeMngFile.dat (3dbrew "Home Menu"; the same offsets as core/badges.py and slots.py)
SET_COUNT, BADGE_COUNT, VIEW_SET, VIEW_COLUMN = 0x4, 0x8, 0x10, 0x14
USED_SETS = 0x3D8
BADGE_SIZE = 0x28                # badge record: u32 unknown, badge ID, set ID, u16 index, u16 sub, ...
SET_INFO, SET_SIZE, MAX_SETS = 0xA028, 0x30, 100
# set record: +0x10 set ID, +0x14 set index (its name slot), +0x1C badges, +0x20 copies, +0x24 start index
SET_ID, SET_INDEX, SET_BADGES, SET_COPIES, SET_START = 0x10, 0x14, 0x1C, 0x20, 0x24
RECORD, PLACEMENTS = 24, 360
NONE = 0xFFFFFFFF
# BadgeData.dat: names in 16 languages of 0x8A bytes each, UTF-16LE
SET_NAMES, BADGE_NAMES, NAME, LANGUAGES = 0x0, 0x35E80, 0x8A, 16


class MergeError(Exception):
    pass


def u32(buf, off):
    return struct.unpack_from("<I", buf, off)[0]


def name_at(data, base, index):
    for lang in (1, 0):   # English, then Japanese, as core/badges.py reads them
        raw = data[base + (index * LANGUAGES + lang) * NAME:base + (index * LANGUAGES + lang + 1) * NAME]
        text = raw.decode("utf-16-le", "replace").split("\0", 1)[0].strip()
        if text:
            return text
    return ""


def read_collection(data, mng):
    """-> (sets in record order, {badge index: 16-byte identity}); MergeError unless every set is one block of
    badge indices, one after the other from index 0, which is what the HOME Menu's case shows as sets."""
    if len(mng) != bdg.MNG_SIZE or len(data) != bdg.DATA_SIZE or u32(mng, 0):
        raise MergeError("the badge files have the wrong size or header")
    count = u32(mng, SET_COUNT)
    if count > MAX_SETS:
        raise MergeError(f"the header counts {count} sets")
    try:
        idents = slots.badge_idents(mng)
    except slots.SlotError as exc:
        raise MergeError(str(exc)) from None
    sets, start = [], 0
    for n in range(count):
        off = SET_INFO + n * SET_SIZE
        s = {"record": n, "id": u32(mng, off + SET_ID), "index": u32(mng, off + SET_INDEX),
             "badges": u32(mng, off + SET_BADGES), "copies": u32(mng, off + SET_COPIES),
             "start": u32(mng, off + SET_START)}
        if s["index"] >= MAX_SETS:
            raise MergeError(f"set record {n} has no name slot")
        s["name"] = name_at(data, SET_NAMES, s["index"])
        members = range(s["start"], s["start"] + s["badges"])
        if s["start"] != start or members.stop > len(idents) or any(u32(idents[i], 8) != s["id"] for i in members):
            raise MergeError(f"set {s['name']!r} (record {n}) is not one block of its own badges from index {start}")
        sets.append(s)
        start = members.stop
    if start != len(idents) or len({s["id"] for s in sets}) != len(sets):
        raise MergeError("the set records do not cover the badges exactly once")
    return sets, idents


def merge(data, mng, name, into):
    """-> (the new BadgeMngFile, facts for the report), or None when this copy holds no set called `name`."""
    sets, idents = read_collection(data, mng)
    names = [s["name"] for s in sets]
    if name not in names:
        return None
    if names.count(name) != 1 or len(sets) < 2 or names[-1] != name or names[-2] != into:
        raise MergeError(f"the sets are {names}: {name!r} must be the last one and {into!r} the one right before it")
    if len(sets) == MAX_SETS:
        raise MergeError("no free set record to copy")
    last, prev = sets[-1], sets[-2]
    moved = range(last["start"], last["start"] + last["badges"])
    kept = range(prev["start"], prev["start"] + prev["badges"])
    if {idents[i][4:8] + idents[i][14:16] for i in moved} & {idents[i][4:8] + idents[i][14:16] for i in kept}:
        raise MergeError(f"a badge ID of {name!r} is taken in {into!r}")
    twice = sorted({name_at(data, BADGE_NAMES, i) for i in moved} & {name_at(data, BADGE_NAMES, i) for i in kept})
    if twice:
        raise MergeError(f"{into!r} already holds a badge called {twice[0]!r}: plans name a badge by its set and "
                         "its name, so the two could not be told apart")
    free = mng[SET_INFO + len(sets) * SET_SIZE:SET_INFO + (len(sets) + 1) * SET_SIZE]

    new = bytearray(mng)
    allowed = set(range(SET_COUNT, SET_COUNT + 4))
    renamed = {}
    for i in moved:
        off = bdg.INFO + i * BADGE_SIZE + 8
        struct.pack_into("<I", new, off, prev["id"])
        renamed[idents[i]] = bytes(new[off - 8:off + 8])
        allowed |= set(range(off, off + 4))
    rewritten = 0
    for n in range(PLACEMENTS):
        off = bdg.LAYOUT + n * RECORD
        ident = bytes(mng[off:off + 16])
        if ident in renamed:
            new[off:off + 16] = renamed[ident]
            allowed |= set(range(off + 8, off + 12))
            rewritten += 1
    prev_off, last_off = SET_INFO + prev["record"] * SET_SIZE, SET_INFO + last["record"] * SET_SIZE
    struct.pack_into("<II", new, prev_off + SET_BADGES, prev["badges"] + last["badges"],
                     (prev["copies"] + last["copies"]) & NONE)
    new[last_off:last_off + SET_SIZE] = free
    allowed |= set(range(prev_off + SET_BADGES, prev_off + SET_BADGES + 8)) | set(range(last_off, last_off + SET_SIZE))
    struct.pack_into("<I", new, SET_COUNT, len(sets) - 1)
    bit = USED_SETS + last["record"] // 8
    new[bit] &= ~(1 << (last["record"] % 8)) & 0xFF
    allowed.add(bit)
    view = u32(mng, VIEW_SET)
    if view != NONE and view >= len(sets) - 1:   # the case stood on the set that goes away: show all, first column
        struct.pack_into("<II", new, VIEW_SET, NONE, 0)
        allowed |= set(range(VIEW_SET, VIEW_SET + 8))
    new = bytes(new)

    # what must hold afterwards, read back from the new file
    now, now_idents = read_collection(data, new)
    want = sets[:-2] + [{**prev, "badges": prev["badges"] + last["badges"],
                         "copies": (prev["copies"] + last["copies"]) & NONE}]
    if now != want:
        raise MergeError("the set records after the merge are not the intended ones")
    for i, ident in idents.items():
        expect = renamed.get(ident, ident)
        if now_idents.get(i) != expect or expect[:8] != ident[:8] or expect[12:] != ident[12:]:
            raise MergeError(f"badge {i} is not the same badge at the same index any more")
    if any(mng[i] != new[i] for i in range(len(mng)) if i not in allowed):
        raise MergeError("bytes changed outside the fields of the merge")
    known = set(now_idents.values())
    for n in range(PLACEMENTS):
        off = bdg.LAYOUT + n * RECORD
        if bytes(mng[off:off + 16]) in idents.values() and bytes(new[off:off + 16]) not in known:
            raise MergeError(f"placement {n} lost its badge")
    return new, {"set_id": last["id"], "into_set_id": prev["id"], "badges": last["badges"], "start": last["start"],
                 "into_badges": prev["badges"], "sets": len(sets), "rewritten": rewritten,
                 "view_reset": view != NONE and view >= len(sets) - 1,
                 "changed": sum(a != b for a, b in zip(mng, new))}


def merge_all(data, mng, raw, name, into):
    """-> (new BadgeMngFile, new MngFile.dat, facts of the live collection, report lines)"""
    done = merge(data, mng, name, into)
    if done is None:
        raise MergeError(f"the collection holds no set called {name!r}")
    new_mng, live = done
    lines = [f"Collection: {name!r} ({live['badges']} badge(s) from index {live['start']}) joins {into!r}: "
             f"{live['into_badges']} -> {live['into_badges'] + live['badges']} badges, {live['sets']} -> "
             f"{live['sets'] - 1} sets; no badge moves.",
             f"Live layout: {live['rewritten']} placement(s) rewritten, {live['changed']} bytes of BadgeMngFile.dat "
             f"change" + (", the case's view goes back to all sets." if live["view_reset"] else ".")]
    slots.check_file(raw)
    new_raw = bytearray(raw)
    for n in range(1, slots.SLOTS + 1):
        a, b = slots.span(n, "badges")
        if not raw[slots.OFF_FLAGS + n - 1]:
            lines.append(f"Saved layout {n}: not saved, left as it is.")
            continue
        try:
            done = merge(data, bytes(raw[a:b]), name, into)
        except MergeError as exc:
            raise MergeError(f"saved layout {n}: {exc}") from None
        if done is None:
            lines.append(f"Saved layout {n}: its copy of the collection has no {name!r}, left as it is.")
            continue
        new_raw[a:b] = done[0]
        lines.append(f"Saved layout {n}: {done[1]['rewritten']} placement(s) rewritten, {done[1]['changed']} bytes "
                     "change.")
    return new_mng, bytes(new_raw), live, lines


def png_moves(folder, name, into):
    """The PNGs of <folder>/<name> and where they go in <folder>/<into>; MergeError when a move could not be made."""
    src, dst = folder / name, folder / into
    if not src.is_dir() or not dst.is_dir():
        raise MergeError(f"--badges-dir {folder}: it must hold the folders {name!r} and {into!r}")
    moves = [(p, dst / p.name) for p in sorted(src.iterdir()) if not p.name.startswith(".")]
    if any(not p.is_file() or p.suffix.lower() != ".png" for p, _ in moves):
        raise MergeError(f"{src} holds something other than PNG files")
    if taken := [t.name for _, t in moves if t.exists()]:
        raise MergeError(f"{dst} already holds {taken[0]}")
    return moves


def note_merge(badge_data, name, into, live):
    """Append the merge to <badge-data>/merged.json, which plans/make_plans.py reads beside the badge manifest."""
    path = badge_data / "merged.json"
    note = json.loads(path.read_text("utf-8")) if path.is_file() else {"format": 1, "merged": []}
    if note.get("format") != 1 or not isinstance(note.get("merged"), list):
        raise MergeError(f"{path} is not a list of merges this tool wrote")
    note["merged"].append({"set_id": live["set_id"], "name": name, "into": into, "into_set_id": live["into_set_id"],
                           "badges": live["badges"], "date": datetime.date.today().isoformat()})
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(note, indent=1, ensure_ascii=False) + "\n", "utf-8")
    tmp.replace(path)
    return path


def tree_with(src, dst, relative, content):
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    (dst / relative).write_bytes(content)
    return dst


def run(args, save3ds):
    sd = Path(args.sd).resolve()
    keys = apply.keys_dir(args, sd)
    save3ds = save3ds or apply.slot_save3ds(keys)
    folders = apply.card_extdata(sd, keys, (SLOTS_EXTDATA_ID, BADGE_EXTDATA_ID))
    badge_data = args.badge_data.resolve()
    moves = png_moves(args.badges_dir.resolve(), args.set, args.into) if args.badges_dir else []
    if args.write and not badge_data.is_dir():
        raise MergeError(f"--badge-data {badge_data} is not a folder")

    work = args.data.resolve() / "merge-work"
    before = {BADGE_EXTDATA_ID: apply.decrypt(save3ds, BADGE_EXTDATA_ID, sd, work / "badges-before"),
              SLOTS_EXTDATA_ID: apply.decrypt(save3ds, SLOTS_EXTDATA_ID, sd, work / "slots-before")}
    data = (before[BADGE_EXTDATA_ID] / "user" / "BadgeData.dat").read_bytes()
    mng = (before[BADGE_EXTDATA_ID] / "user" / "BadgeMngFile.dat").read_bytes()
    raw = (before[SLOTS_EXTDATA_ID] / "user" / "MngFile.dat").read_bytes()
    new_mng, new_raw, live, lines = merge_all(data, mng, raw, args.set, args.into)
    print("\n".join(lines))
    after = {BADGE_EXTDATA_ID: tree_with(before[BADGE_EXTDATA_ID], work / "badges-after",
                                         "user/BadgeMngFile.dat", new_mng),
             SLOTS_EXTDATA_ID: tree_with(before[SLOTS_EXTDATA_ID], work / "slots-after", "user/MngFile.dat", new_raw)}
    if not args.write:
        print(f"Dry run: nothing was written to {apply.mask(sd)}, to {badge_data} or to a badge folder.")
        return 0

    kept = None
    for extdata in (BADGE_EXTDATA_ID, SLOTS_EXTDATA_ID):
        want = apply.file_sums(after[extdata])
        problems = apply.checked_import(
            save3ds, extdata, sd, folders[extdata], after[extdata], work / f"import-{extdata[-8:]}",
            lambda check, want=want: [] if apply.file_sums(check) == want else
            ["the mirror does not decrypt to the merged tree"])
        if problems:
            if kept:   # the collection went in, the saved layouts did not: the two only fit together
                shutil.rmtree(folders[BADGE_EXTDATA_ID])
                shutil.copytree(kept, folders[BADGE_EXTDATA_ID])
            print(f"Verify FAILED for extdata {extdata[-8:]}, and both extdata in {apply.mask(sd)} were put back "
                  f"as they were: {problems[0]}")
            return 1
        kept = work / f"import-{extdata[-8:]}" / f"encrypted-before-{extdata[-8:]}"
    print(f"Written into {apply.mask(sd)} and decrypted again: extdata 000014d1 and 0000165c hold the merged "
          "collection.")
    print(f"Noted for make_plans.py: {note_merge(badge_data, args.set, args.into, live)}")
    for src, dst in moves:
        src.rename(dst)
    if moves:
        moves[0][0].parent.rmdir()
        print(f"Moved {len(moves)} PNG(s) from {args.set!r} to {args.into!r} in {args.badges_dir}.")
    print("Next: ftp_sync.py push sends both extdata in one session.")
    return 0


def main(argv=None, save3ds=None):
    p = argparse.ArgumentParser(description="Merge the last badge set into the set right before it, in a mirror of "
                                            "the SD card (extdata 000014d1 and the saved layouts in 0000165c).")
    p.add_argument("--sd", required=True, help="the mirror made by ftp_sync.py pull (or an SD card root)")
    p.add_argument("--keys", type=Path, help="folder with boot9.bin and movable.sed (default: HOME_LAYOUT_KEYS, "
                                             "else <SD>/3DSort)")
    p.add_argument("--set", required=True, metavar="NAME", help="the last set, which goes away")
    p.add_argument("--into", required=True, metavar="NAME", help="the set right before it, which takes its badges")
    badge_data = apply.setting("BADGES_DATA")
    p.add_argument("--badge-data", type=Path, default=badge_data, required=badge_data is None, metavar="DIR",
                   help="badge_sets.py's data dir: merged.json beside its manifest.json records the merge "
                        "(default: BADGES_DATA)")
    p.add_argument("--badges-dir", type=Path, metavar="DIR",
                   help="a round's badges/ folder: after a write the PNGs of <NAME of --set>/ move into the other "
                        "set's folder, so that it is the next round's --sets")
    apply.add_data(p, "work files")
    p.add_argument("--write", action="store_true", help="import the merged collection and the saved layouts into "
                                                        "the mirror (default: dry run)")
    args = p.parse_args(argv)
    try:
        return run(args, save3ds)
    except (MergeError, ApplyError, slots.SlotError) as exc:
        print(f"error: {apply.mask(exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
