"""End-to-end test of apply.py over a synthetic EUR card, through 3DSort's FakeSave3ds.

    python3 -I test_apply.py

Everything 3DSort does runs for real (staging, backups, journal, the NAND payload
and the GM9 inject script) except the crypto: FakeSave3ds copies plain extdata
trees instead of decrypting them. Needs Pillow, like apply.py.
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import apply  # noqa: E402
import slots  # noqa: E402
from app import FakeSave3ds  # noqa: E402
from core import badges as bdg  # noqa: E402
from core import launcher as ln  # noqa: E402
from core.badges import Badges  # noqa: E402
from core.icons import SMDH_ENTRY  # noqa: E402
from core.launcher import Launcher  # noqa: E402
from core.savedata import OFF_FOLDER, OFF_POS, OFF_STATUS, OFF_TID, SIZE, SaveData  # noqa: E402
from core.savedata import OFF_FOLDER_NUM as SD_FOLDER_NUM  # noqa: E402
from core.sdcard import id0_from_movable  # noqa: E402

# the tests never read the repo's .env or the caller's settings; the one test of them sets its own
apply.ENV_FILE = Path(tempfile.gettempdir()) / "home-layout-test-no.env"
SETTINGS = ("HOME_LAYOUT_DATA", "HOME_LAYOUT_KEYS", "BADGE_SETS_TOOL", "BADGES_DATA")
for key in SETTINGS:
    os.environ.pop(key, None)

ROWS = 3
SD_GAMES = {  # tid: (name, folder, pos)
    0x0004000000100000: ("Alpha Quest", 0, 0),
    0x0004000000100100: ("Beta Racer", -1, 9),
    0x0004000000030700: ("Gamma Kart", 0, 1),       # in 3DSort's date table: an unplanned game
    0x000400000f800100: ("FBI", 3, 0),              # homebrew: no release date
}
NAND = {  # tid: (kind, names or banner text, folder, pos)
    0x0004001000022000: ("smdh", "System Settings", -1, 0),
    0x0004001000022700: ("smdh", "Mii Maker", 5, 0),
    0x0004800444534145: ("twl", "Delta Saga\nNintendo", -1, 3),          # gamecode DSAE
    0x0004800444534144: ("twl", "Delta Sage\nNintendo", 0, 2),           # DSAD: same game, German
    0x0004800445505345: ("twl", "Epsilon\nNintendo", -1, 4),
    0x0004800445503245: ("twl", "Epsilon\nPart Two\nNintendo", -1, 5),   # first line alone also says Epsilon
    0x000480045a5a5a5a: ("twl", "Loader++\nSomeone", 5, 1),             # gamecode ZZZZ: no date, an app
}
FOLDERS = [(0, 1, "Games"), (3, 2, "apps"), (5, 6, "Old")]   # (fid, tile pos, name)
CART = 7
BANNERS = {"Alpha": [0, 1, 2], "Beta": [2, 0, 1]}   # install order of the top/middle/bottom tiles
COLORS = {"Alpha": [0xF800, 0x07E0, 0x001F], "Beta": [0xFFE0, 0x07FF, 0xF81F]}
FOLDER_PLAN = {  # folder: plan games, in cell order (layout 2)
    "Rennen und Party": [("Beta Racer", "3DS")],
    "Koop-Abenteuer": [("Alpha Quest", "3DS"), ("Delta Saga", "DS")],
    "Action-Duelle": [("Epsilon", "DS")],
    "Knobeln": [], "Pokémon": [], "Taktik und Brett": [], "Auch zu zweit": [], "Allein A bis M": [],
    "Allein N bis Z": [("Epsilon: Part Two", "DS"), ("Zeta Unreleased", "DS")],
    "System": [], "Apps": [],
}
# folder icons as Anemone3DS installs /Badges/Ordner/*.png; "Pokemon" lost its accent on FAT
ORDNER = [n.replace("é", "e") for n in FOLDER_PLAN]


def utf16(text, size):
    raw = text.encode("utf-16-le")[:size]
    return raw + bytes(size - len(raw))


def smdh(name):
    e = bytearray(SMDH_ENTRY)
    e[0:4] = b"SMDH"
    for lang in range(16):
        e[0x8 + lang * 0x200:0x8 + lang * 0x200 + 0x80] = utf16(name, 0x80)
        e[0x88 + lang * 0x200:0x88 + lang * 0x200 + 0x100] = utf16(name, 0x100)
    return bytes(e)


def twl(tid, text):
    e = bytearray(SMDH_ENTRY)
    e[0:12] = text.split("\n")[0].upper().encode("ascii")[:12].ljust(12, b"\0")
    e[0xC:0x10] = (tid & 0xFFFFFFFF).to_bytes(4, "big")
    struct.pack_into("<H", e, 0x378, 1)
    for lang in range(6):
        off = 0x378 + 0x240 + lang * 0x100
        e[off:off + 0x100] = utf16(text, 0x100)
    return bytes(e)


def rgb(c):
    return ((c >> 11) * 255 // 31, (c >> 5 & 63) * 255 // 63, (c & 31) * 255 // 31, 255)


def build_card(root, ordner=(), serien2=()):
    """plain HOME tree, plain badge tree, SD skeleton, banner PNGs and a plan.
    `ordner`: names of single badges in a second set "Ordner" (folder icons).
    `serien2`: what lives in a third set "Serien 2": a banner of BANNERS (its tiles) or a single folder icon."""
    from PIL import Image
    plain, badge_plain, sd = root / "plain", root / "badge_plain", root / "sd"
    for tree in (plain, badge_plain):
        (tree / "user").mkdir(parents=True)
        (tree / "boss").mkdir()
        (tree / "icon").write_bytes(b"icon")
    save = bytearray(SIZE)
    save[0] = 4
    for i in range(360):
        struct.pack_into("<h", save, OFF_POS + i * 2, -1)
        struct.pack_into("<b", save, OFF_FOLDER + i, -1)
    cache, cached = bytearray(8), bytearray()
    cache[0] = 1
    for slot, (tid, (name, folder, pos)) in enumerate(SD_GAMES.items()):
        struct.pack_into("<Q", save, OFF_TID + slot * 8, tid)
        struct.pack_into("<b", save, OFF_STATUS + slot, 1)
        struct.pack_into("<h", save, OFF_POS + slot * 2, pos)
        struct.pack_into("<b", save, OFF_FOLDER + slot, folder)
        cache += struct.pack("<QII", tid, 0, 0)
        cached += smdh(name)
    for tid, (kind, text, _, _) in NAND.items():
        cache += struct.pack("<QII", tid, 0, 0)
        cached += smdh(text) if kind == "smdh" else twl(tid, text)
    (plain / "user" / "SaveData.dat").write_bytes(save)
    (plain / "user" / "Cache.dat").write_bytes(cache)
    (plain / "user" / "CacheD.dat").write_bytes(cached)

    launch = bytearray(ln.SIZE)
    struct.pack_into("<H", launch, ln.OFF_CART_POS, CART)
    for i in range(ln.SLOTS):
        struct.pack_into("<h", launch, ln.OFF_POS + i * 2, -1)
        struct.pack_into("<b", launch, ln.OFF_FOLDER + i, -1)
    for i in range(ln.FOLDERS):
        struct.pack_into("<h", launch, ln.OFF_FOLDER_POS + i * 2, -1)
    struct.pack_into("<I", launch, ln.OFF_NEXT_FOLDER_NUM, 6)
    launch[ln.OFF_NEXT_FOLDER_NUM_MIRROR] = 6
    for slot, (tid, (_, _, folder, pos)) in enumerate(NAND.items()):
        struct.pack_into("<Q", launch, ln.OFF_TID + slot * 8, tid)
        struct.pack_into("<h", launch, ln.OFF_POS + slot * 2, pos)
        struct.pack_into("<b", launch, ln.OFF_FOLDER + slot, folder)
    for fid, pos, name in FOLDERS:
        struct.pack_into("<h", launch, ln.OFF_FOLDER_POS + fid * 2, pos)
        struct.pack_into("<B", launch, ln.OFF_FOLDER_ROWS + fid, 2)
        off = ln.OFF_FOLDER_NAME + fid * 0x22
        launch[off:off + 0x22] = utf16(name, 0x22)

    # Badge extdata as Anemone3DS leaves it: every 64x64 tile of a banner PNG is its
    # own single badge named after the file. "Kiwi" stands for an unrelated badge.
    data, mng = bytearray(bdg.DATA_SIZE), bytearray(bdg.MNG_SIZE)
    data[0x8A:0x8A + 14] = "Serien".encode("utf-16-le") + b"\0\0"
    struct.pack_into("<II", mng, 0xA028 + 0x10, 1, 0)
    if ordner:
        data[16 * 0x8A + 0x8A:16 * 0x8A + 0x8A + 14] = "Ordner".encode("utf-16-le") + b"\0\0"
        struct.pack_into("<II", mng, 0xA028 + 0x30 + 0x10, 2, 1)
    if serien2:
        data[2 * 16 * 0x8A + 0x8A:2 * 16 * 0x8A + 0x8A + 18] = "Serien 2".encode("utf-16-le") + b"\0\0"
        struct.pack_into("<II", mng, 0xA028 + 2 * 0x30 + 0x10, 3, 2)
    tiles = [(name, row) for name, order in BANNERS.items() for row in order] + [("Kiwi", None)]
    tiles += [(name, "icon") for name in ordner] + [(name, "icon") for name in serien2 if name not in BANNERS]
    for n, (name, row) in enumerate(tiles):
        set_id = 3 if name in serien2 else 2 if row == "icon" else 1
        struct.pack_into("<IIIHHHH", mng, bdg.INFO + n * 0x28, 0, n + 1, set_id, n, 0, 0, 0xFFFF)
        mng[0x358 + n // 8] |= 1 << (n % 8)
        off = 0x35E80 + n * 16 * 0x8A + 0x8A
        data[off:off + 0x8A] = utf16(name, 0x8A)
        color = 0x8410 if row is None else 0x4208 + n if row == "icon" else COLORS[name][row]
        off = 0x318F80 + n * 0x2800
        data[off:off + 0x2000] = struct.pack("<H", color) * 4096
        data[off + 0x2000:off + 0x2800] = b"\xff" * 0x800
    for n in range(360):
        mng[bdg.LAYOUT + n * 24:bdg.LAYOUT + (n + 1) * 24] = bdg.EMPTY_RECORD
    kiwi = tiles.index(("Kiwi", None))
    placements = [(kiwi, 10, 0xFFFFFFFF), (kiwi, 3, 0), (kiwi, FOLDERS[1][1], bdg.DECORATION)]
    for slot, (n, pos, folder) in enumerate(placements):   # on HOME, inside "Games", icon of "apps"
        rec = bdg.LAYOUT + slot * 24
        mng[rec:rec + 16] = mng[bdg.INFO + n * 0x28:bdg.INFO + n * 0x28 + 16]
        struct.pack_into("<II", mng, rec + 16, pos, folder)
    struct.pack_into("<III", mng, 4, 1 + bool(ordner) + bool(serien2), len(tiles), len(placements))
    struct.pack_into("<H", mng, bdg.INFO + kiwi * 0x28 + 0x10, len(placements))
    (badge_plain / "user" / "BadgeData.dat").write_bytes(data)
    (badge_plain / "user" / "BadgeMngFile.dat").write_bytes(mng)
    Badges(bytes(data), bytes(mng))

    movable = bytearray(0x140)
    movable[0x110:0x120] = hashlib.sha256(b"test console").digest()[:16]
    id0 = id0_from_movable(bytes(movable))
    ext = sd / "Nintendo 3DS" / id0 / ("1" * 32) / "extdata" / "00000000"
    for eid in ("00000098", "0000008f", "000014d1"):   # 8f: a region-changed leftover
        (ext / eid).mkdir(parents=True)
    (sd / "Nintendo 3DS" / ("f" * 32) / ("2" * 32) / "extdata" / "00000000" / "00000098").mkdir(parents=True)
    sd3 = sd / "3DSort"
    sd3.mkdir()
    (sd3 / "movable.sed").write_bytes(movable)
    (sd3 / "homemenu_save_00020098.bin").write_bytes(launch)   # FakeSave3ds: container bytes = Launcher.dat
    (sd3 / "homemenu_save_00020098.bin.sha").write_bytes(hashlib.sha256(launch).digest())

    groups = []
    for col, (name, games) in ((2, ("Alpha", [("Alpha Quest", "3DS"), ("Delta Saga", "DS"), ("Epsilon", "DS")])),
                               (4, ("Beta", [("Beta Racer", "3DS"), ("Epsilon: Part Two", "DS"),
                                             ("Zeta Unreleased", "DS")]))):
        png = Image.new("RGBA", (64, 64 * ROWS))
        for row in range(ROWS):
            png.paste(rgb(COLORS[name][row]), (0, 64 * row, 64, 64 * (row + 1)))
        png.save(root / f"{name}.png")
        groups.append({"name": name, "kind": "series", "first_col": col, "cols": 2, "banner": name,
                       "banner_variants": [name], "banner_file": f"{name}.png",
                       "games": [{"title": t, "system": s} for t, s in games]})
    plan = {"rows": ROWS, "columns": 6, "cells": 18, "game_card_column": 6, "groups": groups,
            "first_column": [{"type": "folder", "name": "System"}, {"type": "folder", "name": "Apps"},
                             {"type": "empty"}]}
    (root / "layout.json").write_text(json.dumps(plan), "utf-8")
    return id0


def files(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="home-layout-test-")
        self.root = Path(self._tmp.name)
        self.id0 = build_card(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def run_apply(self, *extra, layout="layout.json"):
        out = io.StringIO()
        args = ["--sd", str(self.root / "sd"), "--layout", str(self.root / layout),
                "--data", str(self.root / "state"), *extra]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = apply.main(args, save3ds=FakeSave3ds(self.root / "plain"))
        return code, out.getvalue()

    def card(self):
        return files(self.root / "plain") | files(self.root / "badge_plain")

    def test_unresolved_plan_blocks_the_write(self):
        before = self.card()
        code, out = self.run_apply("--write")
        self.assertEqual(code, 1, out)
        self.assertIn('Plan title not found: "Zeta Unreleased"', out)
        self.assertIn("--write is refused", out)
        self.assertEqual(self.card(), before)
        proposal = json.loads((self.root / "layout.proposal.json").read_text("utf-8"))
        self.assertEqual([n["title"] for n in proposal["not_found"]], ["Zeta Unreleased"])

    def test_dry_run_then_write_then_inject_receipt(self):
        (self.root / "overrides.json").write_text(json.dumps({
            "titles": {"Zeta Unreleased": []},
            "destinations": {"Gamma Kart": "Unplanned"}}), "utf-8")
        before = self.card()
        code, out = self.run_apply("--overrides", str(self.root / "overrides.json"))
        self.assertEqual(code, 0, out)
        self.assertIn("staged in memory", out)
        self.assertEqual(self.card(), before, "the dry run must not write extdata")
        # matching: full names first, the German second forwarder by its gamecode
        self.assertRegex(out, r'c3r2\s+Delta Saga  <-  "Delta Saga" 0004800444534145')
        self.assertRegex(out, r'c3r3\s+Delta Saga  <-  "Delta Sage" 0004800444534144')
        self.assertRegex(out, r'c4r1\s+Epsilon  <-  "Epsilon" 0004800445505345')
        self.assertRegex(out, r'c6r2\s+Epsilon: Part Two  <-  "Epsilon Part Two" 0004800445503245')
        self.assertIn('"Old" (fid 5, tile c3r1, 2 titles): renamed to System', out)   # holds a system app
        self.assertIn('"Games" (fid 0, tile c1r2, 3 titles): emptied and deleted', out)
        self.assertIn('"apps" (fid 3, tile c1r3, 1 titles, icon badge "Kiwi"): renamed to Apps', out)

        code, out = self.run_apply("--overrides", str(self.root / "overrides.json"), "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("Verify: every position matches the plan", out)

        save = {e.tid: (e.folder, e.pos) for e in SaveData(
            (self.root / "plain" / "user" / "SaveData.dat").read_bytes()).entries}
        sd3 = self.root / "sd" / "3DSort"
        launcher = Launcher((sd3 / "homemenu_save_new.bin").read_bytes())
        nand = {e.tid: (e.folder, e.pos) for e in launcher.entries}
        folders = {f.name: (f.id, f.pos) for f in launcher.folders}
        self.assertEqual(folders, {"System": (5, 0), "Apps": (3, 1)})
        self.assertEqual(save[0x0004000000100000], (-1, 6))     # c3r1
        self.assertEqual(nand[0x0004800444534145], (-1, 7))     # DS forwarders on the NAND
        self.assertEqual(nand[0x0004800444534144], (-1, 8))
        self.assertEqual(nand[0x0004800445505345], (-1, 9))
        self.assertEqual(save[0x0004000000100100], (-1, 15))    # Beta group from column 5: Alpha needed 3 columns
        self.assertEqual(nand[0x0004800445503245], (-1, 16))
        self.assertEqual(save[0x0004000000030700], (-1, 18))    # unplanned, after the last group
        self.assertEqual(launcher.cart_pos, 21)                 # then the Game Card
        self.assertEqual(nand[0x0004001000022000], (5, 1))      # System folder, by name
        self.assertEqual(nand[0x0004001000022700], (5, 0))
        self.assertEqual(save[0x000400000f800100], (3, 0))      # Apps folder
        self.assertEqual(nand[0x000480045a5a5a5a], (3, 1))

        b = Badges((self.root / "badge_plain" / "user" / "BadgeData.dat").read_bytes(),
                   (self.root / "badge_plain" / "user" / "BadgeMngFile.dat").read_bytes())
        home = {p["pos"]: b.catalog[p["badge"]]["index"] for p in b.layout.values()
                if p["folder"] == -1 and p["decoration"] is None}
        # 1x3 banners: one column, top tile first. Beta was installed bottom, top, middle.
        self.assertEqual(home, {3: 0, 4: 1, 5: 2, 12: 4, 13: 5, 14: 3})
        decorations = [p for p in b.layout.values() if p["decoration"] is not None]
        self.assertEqual([d["decoration"] for d in decorations], [1], "the Apps icon follows its tile")

        script = (self.root / "sd" / "gm9" / "scripts" / "3DSort_inject.gm9").read_text("ascii")
        self.assertIn(f"1:/data/{self.id0}/sysdata/00020098/00000000", script)
        self.assertEqual((sd3 / "homemenu_save_new.bin.sha").read_bytes(),
                         hashlib.sha256((sd3 / "homemenu_save_new.bin").read_bytes()).digest())
        self.assertTrue((self.root / "state" / "work" / "pending_inject.json").is_file())
        self.assertEqual(len(list((self.root / "state" / "backups").glob("*.3dsl"))), 1)

        code, out = self.run_apply("--overrides", str(self.root / "overrides.json"), "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("already matches the plan", out)
        self.assertIn("still waits for 3DSort_inject", out)

        # what 3DSort_inject leaves behind on success
        (sd3 / "inject_done.sha").write_bytes((sd3 / "homemenu_save_new.bin.sha").read_bytes())
        code, out = self.run_apply("--overrides", str(self.root / "overrides.json"))
        self.assertEqual(code, 0, out)
        self.assertIn("already matches the plan", out)
        self.assertFalse((self.root / "sd" / "gm9" / "scripts" / "3DSort_inject.gm9").exists())
        self.assertFalse((self.root / "state" / "work" / "pending_inject.json").exists())
        self.assertIn("GodMode9 anchor MISSING", out)

    def write_folder_plan(self, destinations=True):
        plan = {"rows": ROWS, "shape": "folders", "decoration_set": "Ordner",
                "folders": [{"name": name, "decoration": name, "games": [{"title": t, "system": s} for t, s in games]}
                            for name, games in FOLDER_PLAN.items()]}
        if destinations:
            plan["destinations"] = {"Gamma Kart": "Auch zu zweit"}   # dated but unplanned: the plan picks its folder
        (self.root / "folders.json").write_text(json.dumps(plan), "utf-8")
        (self.root / "overrides.json").write_text(json.dumps({"titles": {"Zeta Unreleased": []}}), "utf-8")

    def state(self):
        save = {e.tid: (e.folder, e.pos) for e in SaveData(
            (self.root / "plain" / "user" / "SaveData.dat").read_bytes()).entries}
        launcher = Launcher((self.root / "sd" / "3DSort" / "homemenu_save_new.bin").read_bytes())
        where = save | {e.tid: (e.folder, e.pos) for e in launcher.entries}
        folders = {f.name: (f.id, f.pos) for f in launcher.folders}
        b = Badges((self.root / "badge_plain" / "user" / "BadgeData.dat").read_bytes(),
                   (self.root / "badge_plain" / "user" / "BadgeMngFile.dat").read_bytes())
        by_pos = {pos: name for name, (_, pos) in folders.items()}
        icons = {by_pos[p["decoration"]]: b.catalog[p["badge"]]["name"] for p in b.layout.values()
                 if p["decoration"] is not None}
        placed = [p for p in b.layout.values() if p["decoration"] is None]
        return where, folders, launcher.cart_pos, icons, placed

    def test_folder_plan_folders_with_icons(self):
        self.root = Path(self._tmp.name) / "folders"
        self.id0 = build_card(self.root, ORDNER)
        self.write_folder_plan()
        ov = ("--overrides", str(self.root / "overrides.json"))
        code, out = self.run_apply(*ov, layout="folders.json")
        self.assertEqual(code, 0, out)
        self.assertIn('folder Pokémon: c2r2, icon "Pokémon" -> badge', out)   # badge "Pokemon", matched by norm()
        self.assertIn('"apps" (fid 3, tile c1r3, 1 titles, icon badge "Kiwi"): renamed to Apps', out)
        self.assertIn("Game Card (1)\n  c3r2 -> c4r3", out)
        code, out = self.run_apply(*ov, "--write", layout="folders.json")
        self.assertEqual(code, 0, out)
        self.assertIn("Verify: every position matches the plan", out)
        self.assertIn("11 folder icons", out)

        where, folders, cart, icons, placed = self.state()
        self.assertEqual({n: pos for n, (_, pos) in folders.items()}, {n: i for i, n in enumerate(FOLDER_PLAN)})
        self.assertEqual(cart, 11, "Game Card in cell 12")
        self.assertEqual(icons, dict(zip(FOLDER_PLAN, ORDNER)), "every folder carries its Ordner badge, Kiwi is gone")
        self.assertEqual(placed, [], "nothing else on the grid: placed badges went back to the box")
        fid = {n: f for n, (f, _) in folders.items()}
        self.assertEqual(where[0x0004000000100100], (fid["Rennen und Party"], 0))
        self.assertEqual(where[0x0004000000100000], (fid["Koop-Abenteuer"], 0))   # plan order
        self.assertEqual(where[0x0004800444534145], (fid["Koop-Abenteuer"], 1))   # NAND forwarders in a folder
        self.assertEqual(where[0x0004800444534144], (fid["Koop-Abenteuer"], 2))
        self.assertEqual(where[0x0004800445505345], (fid["Action-Duelle"], 0))
        self.assertEqual(where[0x0004800445503245], (fid["Allein N bis Z"], 0))
        self.assertEqual(where[0x0004000000030700], (fid["Auch zu zweit"], 0))   # outside the plan, by destination
        self.assertEqual(where[0x0004001000022700], (fid["System"], 0))
        self.assertEqual(where[0x0004001000022000], (fid["System"], 1))
        self.assertEqual(where[0x000400000f800100], (fid["Apps"], 0))
        self.assertEqual(where[0x000480045a5a5a5a], (fid["Apps"], 1))
        self.assertTrue(all(folder != -1 for folder, _ in where.values()), "every title sits in a folder")
        self.assertEqual(self.folder_numbers(), self.folder_numbers(sd=True), "NAND and SD folder numbers agree")
        self.assertTrue(any(self.folder_numbers().values()), "the new folders have numbers")

    def test_stale_folder_numbers_are_repaired(self):
        """A NAND whose folder numbers differ from the SD's (3DSort v1.3.0 left them 0): HOME drops the SD members."""
        self.root = Path(self._tmp.name) / "stale"
        self.id0 = build_card(self.root, ORDNER)
        self.write_folder_plan()
        ov = ("--overrides", str(self.root / "overrides.json"))
        code, out = self.run_apply(*ov, "--write", layout="folders.json")
        self.assertEqual(code, 0, out)
        sd3 = self.root / "sd" / "3DSort"
        nand = bytearray((sd3 / "homemenu_save_new.bin").read_bytes())   # the console after the inject ...
        for fid in self.folder_numbers():
            struct.pack_into("<I", nand, ln.OFF_FOLDER_NUM + fid * 4, 0)   # ... with the numbers 3DSort forgot
        (sd3 / "inject_done.sha").write_bytes((sd3 / "homemenu_save_new.bin.sha").read_bytes())
        dump = sd3 / "homemenu_save_00020098.bin"
        dump.write_bytes(nand)
        (sd3 / "homemenu_save_00020098.bin.sha").write_bytes(hashlib.sha256(nand).digest())   # a fresh 3DSort_dump

        code, out = self.run_apply(*ov, layout="folders.json")
        self.assertEqual(code, 0, out)
        self.assertIn("number 0 on the NAND", out)
        self.assertNotIn("already matches the plan", out)
        code, out = self.run_apply(*ov, "--write", layout="folders.json")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folder_numbers(), self.folder_numbers(sd=True))
        self.assertTrue(any(self.folder_numbers().values()))

        # what HOME then saves: the SD titles on the grid and both numbers at 0
        before = Launcher((sd3 / "homemenu_save_new.bin").read_bytes()).next_folder_number
        nand = bytearray((sd3 / "homemenu_save_new.bin").read_bytes())
        save = self.root / "plain" / "user" / "SaveData.dat"
        sd = bytearray(save.read_bytes())
        for fid in self.folder_numbers():
            struct.pack_into("<I", nand, ln.OFF_FOLDER_NUM + fid * 4, 0)
            struct.pack_into("<I", sd, SD_FOLDER_NUM + fid * 4, 0)
        save.write_bytes(sd)
        nand[0x2480] ^= 1   # HOME rewrites its save on boot; without a change 3DSort takes the dump for its own payload
        (sd3 / "inject_done.sha").write_bytes((sd3 / "homemenu_save_new.bin.sha").read_bytes())
        dump.write_bytes(nand)
        (sd3 / "homemenu_save_00020098.bin.sha").write_bytes(hashlib.sha256(nand).digest())
        code, out = self.run_apply(*ov, "--write", layout="folders.json")
        self.assertEqual(code, 0, out)
        self.assertIn("number 0 on the NAND, 0 on the SD, writes", out)
        nums = self.folder_numbers()
        self.assertEqual(nums, self.folder_numbers(sd=True))
        self.assertEqual(sorted(nums.values()), list(range(before, before + len(nums))), "fresh numbers from the counter")
        self.assertEqual(Launcher((sd3 / "homemenu_save_new.bin").read_bytes()).next_folder_number, before + len(nums))

    def folder_numbers(self, sd=False):
        launcher = Launcher((self.root / "sd" / "3DSort" / "homemenu_save_new.bin").read_bytes())
        if not sd:
            return {f.id: launcher.folder_number(f.id) for f in launcher.folders}
        raw = (self.root / "plain" / "user" / "SaveData.dat").read_bytes()
        return {f.id: struct.unpack_from("<I", raw, SD_FOLDER_NUM + f.id * 4)[0] for f in launcher.folders}

    def test_folder_plan_blocks_without_icon_or_destination(self):
        self.root = Path(self._tmp.name) / "folders"
        self.id0 = build_card(self.root, [n for n in ORDNER if n != "Knobeln"])
        self.write_folder_plan(destinations=False)
        ov = ("--overrides", str(self.root / "overrides.json"))
        before = self.card()
        code, out = self.run_apply(*ov, "--write", layout="folders.json")
        self.assertEqual(code, 1, out)
        self.assertIn('Folder icon "Knobeln" for Knobeln: 0 badge(s)', out)
        self.assertIn('Console title outside the plan with a release date: "Gamma Kart"', out)
        self.assertEqual(self.card(), before)
        self.write_folder_plan()
        code, out = self.run_apply(*ov, "--no-decorations", layout="folders.json")
        self.assertEqual(code, 0, out)
        self.assertIn("--no-decorations: the icons of 11 planned folder(s) stay as they are.", out)

    def test_alle_after_serien(self):
        """Layout 3 on top of a written layout 1: plain series order, Game Card, then System and Apps."""
        (self.root / "overrides.json").write_text(json.dumps({"titles": {"Zeta Unreleased": []}}), "utf-8")
        ov = ("--overrides", str(self.root / "overrides.json"))
        code, out = self.run_apply(*ov, "--write")
        self.assertEqual(code, 0, out)
        plan = json.loads((self.root / "layout.json").read_text("utf-8"))
        alle = {"rows": ROWS, "shape": "plain",
                "groups": [{"name": g["name"], "games": g["games"]} for g in plan["groups"]],
                "folders": [{"name": "System"}, {"name": "Apps"}]}
        (self.root / "alle.json").write_text(json.dumps(alle), "utf-8")
        code, out = self.run_apply(*ov, "--write", layout="alle.json")
        self.assertEqual(code, 0, out)
        self.assertIn("Verify: every position matches the plan", out)
        where, folders, cart, icons, placed = self.state()
        home = sorted((pos, tid) for tid, (folder, pos) in where.items() if folder == -1)
        self.assertEqual(home, [(0, 0x0004000000100000), (1, 0x0004800444534145), (2, 0x0004800444534144),
                                (3, 0x0004800445505345), (4, 0x0004000000100100), (5, 0x0004800445503245),
                                (6, 0x0004000000030700)], "contiguous from cell 1, the dated extra last")
        self.assertEqual(cart, 7)
        self.assertEqual({n: pos for n, (_, pos) in folders.items()}, {"System": 8, "Apps": 9})
        self.assertEqual(placed, [], "the banners went back to the box")
        self.assertEqual(icons, {"Apps": "Kiwi"}, "a kept folder keeps its icon when the plan names none")

    def test_lead_folders_take_column_1_with_the_game_card(self):
        """lead_folders in a plain and in a folders plan: System, Apps and the Game Card first, the rest after."""
        (self.root / "overrides.json").write_text(json.dumps({"titles": {"Zeta Unreleased": []}}), "utf-8")
        ov = ("--overrides", str(self.root / "overrides.json"))
        plan = json.loads((self.root / "layout.json").read_text("utf-8"))
        alle = {"rows": ROWS, "shape": "plain", "lead_folders": ["System", "Apps"],
                "groups": [{"name": g["name"], "games": g["games"]} for g in plan["groups"]],
                "folders": [{"name": "System"}, {"name": "Apps"}]}
        (self.root / "alle.json").write_text(json.dumps(alle), "utf-8")
        code, out = self.run_apply(*ov, "--write", layout="alle.json")
        self.assertEqual(code, 0, out)
        self.assertIn("Verify: every position matches the plan", out)
        where, folders, cart, icons, placed = self.state()
        self.assertEqual({n: pos for n, (_, pos) in folders.items()}, {"System": 0, "Apps": 1})
        self.assertEqual(cart, 2)
        home = sorted(pos for folder, pos in where.values() if folder == -1)
        self.assertEqual(home, list(range(3, 10)), "the titles follow from column 2 without a gap")

        alle["lead_folders"] = ["System", "Games"]
        (self.root / "alle.json").write_text(json.dumps(alle), "utf-8")
        code, out = self.run_apply(*ov, layout="alle.json")
        self.assertEqual(code, 1, out)
        self.assertIn("lead_folders must list folders of the plan, each once.", out)

        self.root = Path(self._tmp.name) / "folders"
        self.id0 = build_card(self.root, ORDNER)
        self.write_folder_plan()
        path = self.root / "folders.json"
        plan = json.loads(path.read_text("utf-8"))
        plan["lead_folders"] = ["System", "Apps"]
        path.write_text(json.dumps(plan), "utf-8")
        ov = ("--overrides", str(self.root / "overrides.json"))
        code, out = self.run_apply(*ov, "--write", layout="folders.json")
        self.assertEqual(code, 0, out)
        where, folders, cart, icons, placed = self.state()
        rest = [n for n in FOLDER_PLAN if n not in ("System", "Apps")]
        self.assertEqual({n: pos for n, (_, pos) in folders.items()},
                         {"System": 0, "Apps": 1} | {n: 3 + i for i, n in enumerate(rest)})
        self.assertEqual(cart, 2)

    def test_normalized_names(self):
        self.assertEqual(apply.compact("POKéMON™ Black Version 2"), apply.compact("Pokémon Black Version 2"))
        self.assertEqual(apply.compact("MEGAMAN ZX ADVENT"), apply.compact("Mega Man ZX Advent"))
        self.assertEqual(apply.compact("Luigi’s Mansion"), apply.compact("Luigis Mansion"))
        self.assertNotEqual(apply.compact("Epsilon"), apply.compact("Epsilon: Part Two"))


SAVED = (1, 2, 3, 4, 8)


def build_slots(root, id0):
    """slots_plain/user/MngFile.dat: the saved slots hold the card's live layout, everything else is noise that a
    write must leave alone. -> the file's path"""
    launcher = (root / "sd" / "3DSort" / "homemenu_save_00020098.bin").read_bytes().ljust(0x2558, b"\0")
    save = (root / "plain" / "user" / "SaveData.dat").read_bytes()
    mng = (root / "badge_plain" / "user" / "BadgeMngFile.dat").read_bytes()
    raw = bytearray(hashlib.shake_256(b"saved layouts").digest(slots.SIZE))
    raw[0:12] = bytes(4) + bytes(n in SAVED for n in range(1, 9))
    for n in SAVED:
        for part, blob in (("launcher", launcher), ("save", save), ("badges", mng)):
            a, b = slots.span(n, part)
            raw[a:b] = blob
    tree = root / "slots_plain"
    (tree / "user").mkdir(parents=True)
    (tree / "boss").mkdir()
    (tree / "icon").write_bytes(b"icon")
    (tree / "user" / "MngFile.dat").write_bytes(raw)
    (root / "sd" / "Nintendo 3DS" / id0 / ("1" * 32) / "extdata" / "00000000" / "0000165c").mkdir()
    return tree / "user" / "MngFile.dat"


class SlotFake(FakeSave3ds):
    """FakeSave3ds knows the HOME and the badge extdata; this adds the saved layouts."""

    def tree(self, extdata_id):
        return self.plain.parent / {"00000000000014d1": "badge_plain",
                                    "000000000000165c": "slots_plain"}.get(extdata_id, "plain")

    def extract(self, extdata_id, sd_root, out_dir):
        shutil.copytree(self.tree(extdata_id), out_dir, dirs_exist_ok=True)

    def import_(self, extdata_id, sd_root, src_dir):
        shutil.rmtree(self.tree(extdata_id))
        shutil.copytree(src_dir, self.tree(extdata_id))


def folder_plan(root, icon_sets=None):
    """folders.json: the folders of FOLDER_PLAN, each with the icon of its name from set "Ordner" or from icon_sets[name];
    and the overrides that go with it."""
    folders = [{"name": name, "decoration": name, "games": [{"title": t, "system": s} for t, s in games]}
               | ({"decoration_set": icon_sets[name]} if name in (icon_sets or {}) else {})
               for name, games in FOLDER_PLAN.items()]
    plan = {"rows": ROWS, "shape": "folders", "decoration_set": "Ordner", "folders": folders,
            "destinations": {"Gamma Kart": "Auch zu zweit"}}
    (root / "folders.json").write_text(json.dumps(plan), "utf-8")
    (root / "overrides.json").write_text(json.dumps({"titles": {"Zeta Unreleased": []}}), "utf-8")


def where_in(raw, n):
    st = slots.read_slot(raw, n)["st"]
    where = {st["tids"][i]: (st["folders"][i], st["game_pos"][i]) for i in st["tids"]}
    where |= {st["nand_tids"][i]: (st["nand_folder"][i], st["nand_pos"][i]) for i in st["nand_tids"]}
    folders = {d["name"]: (fid, d["pos"]) for fid, d in st["folder_defs"].items()}
    banners = {b["pos"]: b["badge"] for b in st["badge_layout"].values() if b["decoration"] is None}
    icons = {st["folder_defs"][b["decoration"]]["name"]: b["badge"] for b in st["badge_layout"].values()
             if b["decoration"] is not None}
    return where, folders, st["cart_pos"], banners, icons


class SlotTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="home-layout-slot-test-")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def make(self, **card):
        self.file = build_slots(self.root, build_card(self.root, **card))
        (self.root / "overrides.json").write_text(json.dumps({
            "titles": {"Zeta Unreleased": []}, "destinations": {"Gamma Kart": "Unplanned"}}), "utf-8")

    def run_slot(self, n, *extra, layout="layout.json", overrides=True):
        out = io.StringIO()
        args = ["--sd", str(self.root / "sd"), "--layout", str(self.root / layout), "--slot", str(n),
                "--data", str(self.root / "state"), *extra]
        if overrides:
            args += ["--overrides", str(self.root / "overrides.json")]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = apply.main(args, save3ds=SlotFake(self.root / "plain"))
        return code, out.getvalue()

    def edit_plan(self, change, name="layout.json", to="edited.json"):
        plan = json.loads((self.root / name).read_text("utf-8"))
        change(plan)
        (self.root / to).write_text(json.dumps(plan), "utf-8")
        return to

    def test_the_state_dir_and_the_keys_come_from_the_environment(self):
        self.make()
        keys = self.root / "sd" / "3DSort"
        foreign = self.root / "other-console"
        foreign.mkdir()
        (foreign / "movable.sed").write_bytes(bytes(b ^ 0xFF for b in (keys / "movable.sed").read_bytes()))
        args = ["--sd", str(self.root / "sd"), "--layout", str(self.root / "layout.json"), "--slot", "8",
                "--overrides", str(self.root / "overrides.json")]

        def run(keys_dir):
            os.environ.update(HOME_LAYOUT_DATA=str(self.root / "env-state"), HOME_LAYOUT_KEYS=str(keys_dir))
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    return apply.main(args, save3ds=SlotFake(self.root / "plain")), out.getvalue()
            finally:
                for key in SETTINGS:
                    os.environ.pop(key, None)

        code, out = run(foreign)
        self.assertEqual(code, 2, out)
        self.assertIn("0 folders on this card hold the EUR HOME extdata for these keys", out)
        code, out = run(keys)
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "env-state" / "slot-work").is_dir(), "the state dir comes from HOME_LAYOUT_DATA")

    def test_a_plan_written_into_slot_8_changes_only_slot_8(self):
        self.make()
        before, live = self.file.read_bytes(), files(self.root / "plain") | files(self.root / "badge_plain")
        code, out = self.run_slot(8)
        self.assertEqual(code, 0, out)
        self.assertIn("Dry run: the new slot was built in memory and read back; nothing was written.", out)
        self.assertRegex(out, r'c3r2\s+Delta Saga  <-  "Delta Saga" 0004800444534145')
        self.assertEqual(self.file.read_bytes(), before, "the dry run must not write")

        code, out = self.run_slot(8, "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("Verify: decrypted again, slot 8 matches the plan", out)
        after = self.file.read_bytes()
        ranges = slots.changed_ranges(before, after)
        listing = "; ".join(slots.describe(ranges, 99))
        self.assertEqual(slots.outside(ranges, 8), [], f"bytes outside slot 8 changed: {listing}")
        self.assertEqual({slots.locate(a).split(" +")[0] for a, _ in ranges},
                         {"slot 8 launcher", "slot 8 save", "slot 8 badges"}, listing)
        self.assertEqual(files(self.root / "plain") | files(self.root / "badge_plain"), live,
                         "the live layout and the badge extdata are never written")
        self.assertFalse((self.root / "sd" / "3DSort" / "homemenu_save_new.bin").exists(), "no NAND payload")
        self.assertFalse((self.root / "sd" / "gm9").exists(), "no GodMode9 script")

        where, folders, cart, banners, icons = where_in(after, 8)
        self.assertEqual(folders, {"System": (5, 0), "Apps": (3, 1)})
        self.assertEqual(where[0x0004000000100000], (-1, 6))     # SD title, c3r1
        self.assertEqual(where[0x0004800444534145], (-1, 7))     # NAND titles on the grid
        self.assertEqual(where[0x0004800444534144], (-1, 8))
        self.assertEqual(where[0x0004800445505345], (-1, 9))
        self.assertEqual(where[0x0004000000100100], (-1, 15))
        self.assertEqual(where[0x0004800445503245], (-1, 16))
        self.assertEqual(where[0x0004000000030700], (-1, 18))    # unplanned, after the last group
        self.assertEqual(cart, 21)
        self.assertEqual(where[0x0004001000022000], (5, 1))      # System folder
        self.assertEqual(where[0x0004001000022700], (5, 0))
        self.assertEqual(where[0x000400000f800100], (3, 0))      # Apps folder: an SD and a NAND title
        self.assertEqual(where[0x000480045a5a5a5a], (3, 1))
        self.assertEqual(len(where), len(SD_GAMES) + len(NAND))
        self.assertEqual(banners, {3: 0, 4: 1, 5: 2, 12: 4, 13: 5, 14: 3})   # as the live route places them
        self.assertEqual(icons, {"Apps": 6}, "the kept folder keeps its icon (Kiwi), on its new tile")
        numbers = slots.read_slot(after, 8)["numbers"]
        self.assertEqual({fid: numbers[fid] for fid in (3, 5)}, {3: (6, 6), 5: (7, 7)},
                         "both copies carry the same fresh folder number")
        self.assertEqual(slots.read_slot(after, 8)["next_number"], 8)
        for n in (1, 2, 3, 4):
            self.assertEqual(slots.summary(slots.read_slot(after, n)["st"]),
                             slots.summary(slots.read_slot(before, n)["st"]))
        self.assertEqual(slots.write_slot(after, 8, slots.read_slot(after, 8)["st"]), after, "decode, encode: same")

        code, out = self.run_slot(8, "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("Slot 8 already matches the plan.", out)
        self.assertEqual(self.file.read_bytes(), after)

    def test_a_plan_sets_the_slots_theme(self):
        """The plan's theme goes into the slot's SaveData copy; without one the slot keeps what it has."""
        self.make()
        raw = bytearray(self.file.read_bytes())
        at = slots.span(8, "save")[0] + slots.OFF_THEME
        raw[at:at + 8] = bytes.fromhex("3400000009020000")       # as HOME saves a theme of the pack
        raw[slots.span(8, "save")[0] + slots.OFF_SHUFFLE_ON] = 0
        self.file.write_bytes(raw)
        code, out = self.run_slot(8, "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("theme: content 52 of theme DLC variation 09 (the plan names none: kept)", out)
        kept = self.file.read_bytes()
        self.assertEqual(slots.read_slot(kept, 8)["theme"].hex(), "3400000009020000")

        path = self.root / "layout.json"
        plan = json.loads(path.read_text("utf-8"))
        for theme, entry in (("none", "0000000000000000"), ({"type": 1, "index": 4}, "0400000000010000"),
                             ({"type": 2, "variation": 9, "index": 52}, "3400000009020000")):
            plan["theme"] = theme
            path.write_text(json.dumps(plan), "utf-8")
            before = self.file.read_bytes()
            code, out = self.run_slot(8, "--write")
            self.assertEqual(code, 0, out)
            self.assertIn("1 item(s) differ from the plan", out)
            after = self.file.read_bytes()
            self.assertEqual(slots.read_slot(after, 8)["theme"].hex(), entry)
            ranges = slots.changed_ranges(before, after)
            first = slots.span(8, "save")[0] + slots.OFF_THEME
            self.assertTrue(ranges and all(first <= a and b <= first + 8 for a, b in ranges),
                            "only the theme entry changes")
        self.assertIn("theme content 52 of theme DLC variation 09", out)
        code, out = self.run_slot(8, "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("Slot 8 already matches the plan.", out)

        plan["theme"] = "none"
        path.write_text(json.dumps(plan), "utf-8")
        raw = bytearray(self.file.read_bytes())
        raw[slots.span(8, "save")[0] + slots.OFF_SHUFFLE_ON] = 1
        self.file.write_bytes(raw)
        code, out = self.run_slot(8, "--write")
        self.assertEqual(code, 1, out)
        self.assertIn("was saved with theme shuffle on", out)
        self.assertEqual(self.file.read_bytes(), bytes(raw), "nothing is written")

        for bad in ("white", {"type": 3, "index": 255}, {"type": 2, "variation": 10, "index": 1},
                    {"type": 1, "variation": 2, "index": 1}):
            plan["theme"] = bad
            path.write_text(json.dumps(plan), "utf-8")
            code, out = self.run_slot(8)
            self.assertEqual(code, 1, out)
            self.assertIn('theme must be "none"', out)

    def test_an_empty_slot_is_refused(self):
        self.make()
        before = self.file.read_bytes()
        code, out = self.run_slot(5, "--write")
        self.assertEqual(code, 2, out)
        self.assertIn("Slot 5 holds no layout", out)
        self.assertEqual(self.file.read_bytes(), before)

    def test_banners_and_icons_from_two_sets(self):
        self.make(ordner=[n for n in ORDNER if n != "Knobeln"], serien2=("Beta", "Knobeln"))
        code, out = self.run_slot(8)
        self.assertEqual(code, 1, out)
        self.assertIn('Banner "Beta" for Beta is not in badge set "Serien".', out)

        def own_set(plan):
            plan["groups"][1]["badge_set"] = "Serien 2"
        code, out = self.run_slot(8, "--write", layout=self.edit_plan(own_set))
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'Alpha: columns 2-4, banner "Alpha" -> badges 0, 1, 2 ')
        self.assertRegex(out, r'Beta: columns 5-6, planned 4-5, banner "Beta" -> badges 4, 5, 3 ')
        self.assertEqual(where_in(self.file.read_bytes(), 8)[3], {3: 0, 4: 1, 5: 2, 12: 4, 13: 5, 14: 3})

        folder_plan(self.root)
        code, out = self.run_slot(2, layout="folders.json")
        self.assertEqual(code, 1, out)
        self.assertIn('Folder icon "Knobeln" for Knobeln: 0 badge(s) with this name in set "Ordner"', out)

        def icon_set(plan):
            next(f for f in plan["folders"] if f["name"] == "Knobeln")["decoration_set"] = "Serien 2"
        code, out = self.run_slot(2, "--write", layout=self.edit_plan(icon_set, "folders.json"))
        self.assertEqual(code, 0, out)
        self.assertIn("11 folder icons", out)
        icons = where_in(self.file.read_bytes(), 2)[4]
        catalog = Badges((self.root / "badge_plain" / "user" / "BadgeData.dat").read_bytes(),
                         (self.root / "badge_plain" / "user" / "BadgeMngFile.dat").read_bytes()).catalog
        self.assertEqual({name: (catalog[n]["setName"], catalog[n]["name"]) for name, n in icons.items()},
                         {name: ("Serien 2" if name == "Knobeln" else "Ordner", name.replace("é", "e"))
                          for name in FOLDER_PLAN})

    def test_a_badge_collection_that_is_not_the_cards_is_refused_on_write(self):
        ordner = [n for n in ORDNER if n != "Knobeln"]
        self.make(ordner=ordner)
        build_card(self.root / "other", ordner=ordner, serien2=("Knobeln",))   # the same collection plus one set
        staged = self.root / "other" / "badge_plain"
        folder_plan(self.root, {"Knobeln": "Serien 2"})
        code, out = self.run_slot(2, layout="folders.json")
        self.assertEqual(code, 1, out)
        self.assertIn('Folder icon "Knobeln" for Knobeln: 0 badge(s) with this name in set "Serien 2"', out)

        code, out = self.run_slot(2, "--badges", str(staged), layout="folders.json")   # trying the plan is fine
        self.assertEqual(code, 0, out)
        self.assertIn("--badges is not the collection of this card's extdata 000014d1", out)
        self.assertIn("With --write this is refused", out)

        def card():
            return {k: v for k, v in files(self.root).items() if k.split("/")[0] in ("plain", "badge_plain",
                                                                                      "slots_plain", "sd")}
        before = card()
        code, out = self.run_slot(2, "--badges", str(staged), "--write", layout="folders.json")
        self.assertEqual(code, 2, out)
        self.assertIn("--badges is not the badge collection of", out)
        self.assertIn("Nothing was written.", out)
        self.assertEqual(card(), before)

        shutil.copytree(staged, self.root / "badge_plain", dirs_exist_ok=True)   # now the card holds that collection
        code, out = self.run_slot(2, "--badges", str(staged), "--write", layout="folders.json")
        self.assertEqual(code, 0, out)
        self.assertNotIn("--badges is not", out)
        catalog = Badges((staged / "user" / "BadgeData.dat").read_bytes(),
                         (staged / "user" / "BadgeMngFile.dat").read_bytes()).catalog
        self.assertEqual(catalog[where_in(self.file.read_bytes(), 2)[4]["Knobeln"]]["setName"], "Serien 2")

    def test_folder_cells_move_a_folder_out_of_column_1(self):
        self.make()

        def cells(text):
            return lambda plan: plan.update(folder_cells={"Apps": text})
        code, out = self.run_slot(8, "--write", layout=self.edit_plan(cells("c1r3")))
        self.assertEqual(code, 0, out)
        self.assertEqual(where_in(self.file.read_bytes(), 8)[1], {"System": (5, 0), "Apps": (3, 2)},
                         "Apps at c1r3, System by first_column")
        code, out = self.run_slot(1, layout=self.edit_plan(cells("c2r1")))
        self.assertEqual(code, 1, out)
        self.assertIn('folder_cells: Apps at c2r1 would sit on banner "Alpha" (1/3).', out)
        code, out = self.run_slot(1, layout=self.edit_plan(cells("c1r1")))
        self.assertEqual(code, 1, out)
        self.assertIn("folder_cells needs one free cell per folder", out)

    def test_a_banner_alone_in_column_1_with_folders_and_game_card_in_column_2(self):
        self.make(ordner=("System", "Apps"))

        def lead(plan):
            alpha, beta = plan["groups"]
            beta["games"], alpha["games"] = alpha["games"] + beta["games"], []
            alpha.update(first_col=1, cols=1)
            beta.update(first_col=3, cols=3)
            del plan["game_card_column"]
            plan.update(folder_cells={"System": "c2r1", "Apps": "c2r2"}, game_card_cell="c2r3")
            for cell in plan["first_column"][:2]:
                cell["decoration"] = cell["name"]   # from the plan's decoration_set, "Ordner" by default
        code, out = self.run_slot(8, "--write", layout=self.edit_plan(lead))
        self.assertEqual(code, 0, out)
        where, folders, cart, banners, icons = where_in(self.file.read_bytes(), 8)
        catalog = Badges((self.root / "badge_plain" / "user" / "BadgeData.dat").read_bytes(),
                         (self.root / "badge_plain" / "user" / "BadgeMngFile.dat").read_bytes()).catalog
        self.assertEqual({folder: (catalog[b]["setName"], catalog[b]["name"]) for folder, b in icons.items()},
                         {"System": ("Ordner", "System"), "Apps": ("Ordner", "Apps")})
        self.assertEqual({name: pos for name, (_, pos) in folders.items()}, {"System": 3, "Apps": 4})
        self.assertEqual(cart, 5)
        self.assertEqual(sorted(banners), [0, 1, 2, 6, 7, 8], "Alpha's banner fills column 1, Beta's column 3")
        self.assertEqual(min(pos for folder, pos in where.values() if folder == -1), 9, "games from column 4")

        def card_on_a_folder(plan):
            lead(plan)
            plan["game_card_cell"] = "c2r1"
        code, out = self.run_slot(1, layout=self.edit_plan(card_on_a_folder))
        self.assertEqual(code, 1, out)
        self.assertIn("The Game Card at c2r1 would sit on folder System.", out)

        def folder_stays(plan):
            lead(plan)
            plan["folder_cells"] = {"Apps": "c2r2"}
        code, out = self.run_slot(1, layout=self.edit_plan(folder_stays))
        self.assertEqual(code, 1, out)
        self.assertIn('Group "Alpha" must start right of column 1.', out)

        code, out = self.run_slot(1, layout=self.edit_plan(lambda plan: plan.update(game_card_cell="c2r4")))
        self.assertEqual(code, 1, out)
        self.assertIn("game_card_cell must be one cell", out)

    def test_titles_added_and_removed_since_the_slot_was_saved(self):
        self.make()
        raw = bytearray(self.file.read_bytes())
        a, _ = slots.span(2, "launcher")
        b, _ = slots.span(2, "save")
        nand = list(NAND).index(0x0004800445505345)        # Epsilon was installed after slot 2 was saved ...
        struct.pack_into("<Q", raw, a + ln.OFF_TID + nand * 8, slots.NO_TID)
        struct.pack_into("<h", raw, a + ln.OFF_POS + nand * 2, -1)
        game = list(SD_GAMES).index(0x0004000000100100)    # ... and Beta Racer too; an older game is gone since
        struct.pack_into("<Q", raw, b + OFF_TID + game * 8, 0x0004000000999900)
        self.file.write_bytes(raw)

        code, out = self.run_slot(2)
        self.assertEqual(code, 1, out)
        self.assertIn('added: "Beta Racer" 0004000000100100 SD', out)
        self.assertIn("dropped (not on the console any more): 0004000000999900 SD", out)
        self.assertIn('Plan title not found: "Epsilon" (DS, Alpha)', out)   # the NAND list needs a newer slot

        code, out = self.run_slot(2, "--titles-from", "8", "--write")
        self.assertEqual(code, 0, out)
        self.assertIn('added: "Epsilon" 0004800445505345 NAND', out)
        where = where_in(self.file.read_bytes(), 2)[0]
        self.assertEqual(where[0x0004800445505345], (-1, 9))
        self.assertEqual(where[0x0004000000100100], (-1, 15))
        self.assertNotIn(0x0004000000999900, where)
        self.assertEqual(len(where), len(SD_GAMES) + len(NAND))


if __name__ == "__main__":
    unittest.main()
