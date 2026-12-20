#!/usr/bin/env python3
"""Append a badge set to the badge collection in a mirror of the SD card (extdata 000014d1).

    python3 -I append_badges.py --sd <mirror> [--keys <dir>] [--tool <badge_sets.py>] [--badge-data <dir>]
                                [--data <state dir>] <set folder> [--write]

The collection itself is edited by badge_sets.py (3dstocktheme, tools/badges), run as it is. This script decrypts
the mirror's extdata, hands the tree to `badge_sets.py append`, checks that every badge that existed is still the
same badge at the same index and that no placement moved, and with --write imports the new tree into the mirror
and decrypts it again. ftp_sync.py push then sends 000014d1 together with the saved layouts (0000165c) that use
the new badges, in one session.

Without --write nothing changes in the mirror or in --badge-data (badge_sets.py works on a copy of its manifest);
the appended tree stays in <state dir>/badge-work/appended for dry runs with apply.py --slot N --badges <tree>.
"""
import argparse
import shutil
import struct
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:   # python3 -I leaves the script's folder off the path
    sys.path.insert(0, str(HERE))

import apply  # noqa: E402
import slots  # noqa: E402
from apply import ApplyError, BADGE_EXTDATA_ID  # noqa: E402
from core import badges as bdg  # noqa: E402

DAT = ("user/BadgeData.dat", "user/BadgeMngFile.dat")
SET_COUNT = 0x4


def not_an_append(before, after):
    """Reasons why the tree `after` is not the tree `before` plus badges at the end of the collection."""
    old, new = apply.file_sums(before), apply.file_sums(after)
    if sorted(old) != sorted(new):
        return ["it holds other files than the mirror's extdata: "
                + ", ".join(sorted(set(old) ^ set(new))[:5])]
    problems = [f"{name} changed" for name in sorted(old) if name not in DAT and old[name] != new[name]]
    a, b = ((tree / DAT[1]).read_bytes() for tree in (before, after))
    try:
        was, now = slots.badge_idents(a), slots.badge_idents(b)
    except slots.SlotError as exc:
        return problems + [str(exc)]
    if len(now) <= len(was):
        problems.append(f"no badge was added ({len(was)} before, {len(now)} after)")
    moved = [i for i in was if now.get(i) != was[i]]
    if moved:
        problems.append(f"{len(moved)} badge(s) that existed are not the same badge at the same index any more "
                        f"(first: index {moved[0]})")
    placed = slice(slots.BADGE_PLACED, slots.BADGE_PLACED + 4)
    if a[bdg.LAYOUT:] != b[bdg.LAYOUT:] or a[placed] != b[placed]:
        problems.append("the placements of the live layout changed")
    return problems


def counts(tree):
    mng = (tree / DAT[1]).read_bytes()
    return struct.unpack_from("<I", mng, SET_COUNT)[0], len(slots.badge_idents(mng))


def run(args, save3ds):
    sd = Path(args.sd).resolve()
    keys = apply.keys_dir(args, sd)
    tool, set_dir, data = args.tool.resolve(), args.set_dir.resolve(), args.badge_data.resolve()
    if not tool.is_file():
        raise ApplyError(f"--tool: {tool} is not a file (badge_sets.py of 3dstocktheme, tools/badges).")
    if not set_dir.is_dir():
        raise ApplyError(f"{set_dir} is not a folder of badge PNGs.")
    save3ds = save3ds or apply.slot_save3ds(keys)
    folder = apply.card_extdata(sd, keys, (BADGE_EXTDATA_ID,))[BADGE_EXTDATA_ID]

    work = args.data.resolve() / "badge-work"
    before = apply.decrypt(save3ds, BADGE_EXTDATA_ID, sd, work / "before")
    after = work / "appended"
    if after.exists():
        shutil.rmtree(after)
    if not args.write:   # a dry run leaves the manifest and the undo records of --badge-data alone
        scratch = work / "data"
        if scratch.exists():
            shutil.rmtree(scratch)
        scratch.mkdir(parents=True)
        if (data / "manifest.json").is_file():
            shutil.copy2(data / "manifest.json", scratch / "manifest.json")
        data = scratch
    command = [sys.executable, "-I", str(tool), "append", "--data", str(data), "--in", str(before),
               "--out", str(after)] + (["--name", args.name] if args.name else []) + [str(set_dir)]
    done = subprocess.run(command, capture_output=True, text=True)
    for line in apply.mask(done.stdout).splitlines():
        print(f"  badge_sets.py: {line}")
    if done.returncode or not after.is_dir():
        raise ApplyError(apply.mask(f"badge_sets.py append stopped (exit {done.returncode}): "
                                    f"{done.stderr.strip() or 'no tree written'}. Nothing was written to {sd}."))
    problems = not_an_append(before, after)
    if problems:
        raise ApplyError(f"The tree from badge_sets.py is not the mirror's collection plus new badges: "
                         f"{'; '.join(problems)}. Nothing was written to {sd}.")
    (sets_was, badges_was), (sets_now, badges_now) = counts(before), counts(after)
    print(f"Collection: {sets_was} -> {sets_now} sets, {badges_was} -> {badges_now} badges; every badge that existed "
          "keeps its index and identity, no placement changed.")
    if not args.write:
        print(f"Dry run: nothing was written to {sd} or to {args.data}. The appended tree for apply.py --badges: "
              f"{after}")
        return 0
    problems = apply.checked_import(
        save3ds, BADGE_EXTDATA_ID, sd, folder, after, work,
        lambda check: [] if apply.file_sums(check) == apply.file_sums(after) else
        ["the mirror does not decrypt to the appended tree"])
    if problems:
        print(f"Verify FAILED, and extdata {BADGE_EXTDATA_ID[-8:]} in {sd} was put back as it was: {problems[0]}")
        return 1
    print(f"Written into {sd} and decrypted again: extdata {BADGE_EXTDATA_ID[-8:]} holds the collection with the "
          "new set.")
    print("Next: write the saved layouts that use it (apply.py --slot N --write, without --badges), then "
          "ftp_sync.py push sends both extdata in one session.")
    return 0


def main(argv=None, save3ds=None):
    p = argparse.ArgumentParser(description="Append a badge set to the badge collection in a mirror of the SD "
                                            "card (extdata 000014d1), with badge_sets.py doing the edit.")
    p.add_argument("--sd", required=True, help="the mirror made by ftp_sync.py pull (or an SD card root)")
    p.add_argument("--keys", type=Path, help="folder with boot9.bin and movable.sed (default: HOME_LAYOUT_KEYS, "
                                             "else <SD>/3DSort)")
    tool, badge_data = apply.setting("BADGE_SETS_TOOL"), apply.setting("BADGES_DATA")
    p.add_argument("--tool", type=Path, default=tool, required=tool is None,
                   help="path of badge_sets.py (3dstocktheme, tools/badges; default: BADGE_SETS_TOOL)")
    p.add_argument("--badge-data", type=Path, default=badge_data, required=badge_data is None, metavar="DIR",
                   help="badge_sets.py's data dir: its manifest.json hands out the set and badge IDs, undo/ gets "
                        "the record for remove-last (default: BADGES_DATA)")
    p.add_argument("--name", help="the set's name in HOME (default: the folder name)")
    apply.add_data(p, "work files")
    p.add_argument("--write", action="store_true", help="import the appended collection into the mirror "
                                                        "(default: dry run)")
    p.add_argument("set_dir", type=Path, metavar="SET_DIR", help="folder of badge PNGs, as for Anemone3DS")
    args = p.parse_args(argv)
    try:
        return run(args, save3ds)
    except (ApplyError, slots.SlotError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
