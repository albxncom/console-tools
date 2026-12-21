"""Tests of merge_badges.py: the merge of the last badge set into the one before it, in the collection, the live
layout and the saved layouts, its refusals, the rollback after a failed import, and the route over FTP.

    python3 -I test_merge_badges.py

The card is the synthetic one of test_apply.py with a third set "Serien 2" that holds one folder icon, "Knobeln";
its set records get the counts and start indices that Anemone3DS and badge_sets.py write and the HOME Menu reads.
save3ds is the stand-in of test_append_badges.py.
"""
import contextlib
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import apply  # noqa: E402
import ftp_sync  # noqa: E402
import merge_badges  # noqa: E402
import slots  # noqa: E402
from core import badges as bdg  # noqa: E402
from core.badges import Badges  # noqa: E402
from test_append_badges import ContainerFake, Damaging  # noqa: E402
from test_apply import ORDNER, build_card, build_slots, folder_plan, files, where_in  # noqa: E402
from test_ftp_sync import Console  # noqa: E402

HOME, BADGES, SLOTS = apply.EXTDATA_ID, apply.BADGE_EXTDATA_ID, apply.SLOTS_EXTDATA_ID
MNG, DATA = "user/BadgeMngFile.dat", "user/BadgeData.dat"
LIVE_POS = 11   # where the live layout holds the sticker, on HOME


def complete_sets(mng):
    """Give every set record its badge count, copies and start index (the fixture writes only ID and name slot)."""
    count, badges = struct.unpack_from("<II", mng, 4)
    start = 0
    for n in range(count):
        off = 0xA028 + n * 0x30
        set_id = struct.unpack_from("<I", mng, off + 0x10)[0]
        members = [i for i in range(badges) if struct.unpack_from("<I", mng, bdg.INFO + i * 0x28 + 8)[0] == set_id]
        assert members == list(range(start, start + len(members))), "the fixture's sets are blocks"
        struct.pack_into("<III", mng, off + 0x1C, len(members), len(members) * 0xFFFF, start)
        start += len(members)


def place(mng, badge, pos):
    """One more placement on HOME, with the counts that go with it."""
    placed = struct.unpack_from("<I", mng, 0xC)[0]
    rec = bdg.LAYOUT + placed * 24
    mng[rec:rec + 16] = mng[bdg.INFO + badge * 0x28:bdg.INFO + badge * 0x28 + 16]
    struct.pack_into("<II", mng, rec + 16, pos, 0xFFFFFFFF)
    struct.pack_into("<I", mng, 0xC, placed + 1)
    struct.pack_into("<H", mng, bdg.INFO + badge * 0x28 + 0x10, 1)


class DamagingSlots(ContainerFake):
    """The collection goes in, the import of the saved layouts leaves a damaged container."""

    def import_(self, extdata_id, sd_root, src_dir):
        super().import_(extdata_id, sd_root, src_dir)
        if extdata_id == SLOTS:
            victim = max(self.folder(extdata_id, sd_root).iterdir(), key=lambda p: p.stat().st_size)
            blob = victim.read_bytes()
            victim.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))


class MergeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="home-layout-merge-test-")
        self.root = Path(self._tmp.name)
        self.ordner = [n for n in ORDNER if n != "Knobeln"]
        console = self.root / "console"
        id0 = build_card(console, ordner=self.ordner, serien2=("Knobeln",))
        path = console / "badge_plain" / MNG
        mng = bytearray(path.read_bytes())
        complete_sets(mng)
        self.knobeln = struct.unpack_from("<I", mng, 8)[0] - 1     # the last badge
        struct.pack_into("<I", mng, 0x10, 2)                        # the case was left open on "Serien 2"
        place(mng, self.knobeln, LIVE_POS)
        path.write_bytes(mng)
        build_slots(console, id0)
        self.sd, self.keys = console / "sd", console / "sd" / "3DSort"
        self.fake = ContainerFake(console / "plain")
        for extdata_id, tree in ((HOME, "plain"), (BADGES, "badge_plain"), (SLOTS, "slots_plain")):
            self.fake.import_(extdata_id, self.sd, console / tree)
        folder_plan(self.root, {"Knobeln": "Serien 2"})
        self.data = self.root / "badge-data"
        self.data.mkdir()
        self.pngs = self.root / "round" / "badges"
        for name, held in (("Ordner", self.ordner), ("Serien 2", ["Knobeln"])):
            (self.pngs / name).mkdir(parents=True)
            for badge in held:
                (self.pngs / name / f"{badge}.png").write_bytes(badge.encode())
        self.server = None

    def tearDown(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        os.environ.pop("CONSOLE_FTP", None)
        self._tmp.cleanup()

    def call(self, main, args, fake):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main([str(a) for a in args], save3ds=fake or self.fake)
        return code, out.getvalue()

    def merge(self, *extra, sd=None, fake=None, names=("Serien 2", "Ordner")):
        return self.call(merge_badges.main, ["--sd", sd or self.sd, "--keys", self.keys, "--badge-data", self.data,
                                             "--data", self.root / "state", "--set", names[0], "--into", names[1],
                                             *extra], fake)

    def slot(self, n, *extra, sd=None):
        return self.call(apply.main, ["--sd", sd or self.sd, "--keys", self.keys, "--slot", n,
                                      "--layout", self.root / "folders.json", "--overrides", self.root / "overrides.json",
                                      "--data", self.root / "state", *extra], None)

    def decrypted(self, extdata_id, name, sd=None):
        target = self.root / "check" / name
        if target.exists():
            shutil.rmtree(target)
        self.fake.extract(extdata_id, sd or self.sd, target)
        return target

    def state(self, sd=None):
        badges, saved = self.decrypted(BADGES, "badges", sd), self.decrypted(SLOTS, "slots", sd)
        return (badges / DATA).read_bytes(), (badges / MNG).read_bytes(), (saved / "user" / "MngFile.dat").read_bytes()

    def untouched(self):
        return files(self.sd), files(self.pngs), sorted(p.name for p in self.data.iterdir())

    def assert_merged(self, data, was, now):
        sets, idents = merge_badges.read_collection(data, now)
        self.assertEqual([(s["name"], s["badges"]) for s in sets],
                         [("Serien", self.knobeln - len(self.ordner)), ("Ordner", len(self.ordner) + 1)])
        self.assertEqual(sets[1]["copies"], (len(self.ordner) + 1) * 0xFFFF)
        old = slots.badge_idents(was)
        self.assertEqual({i: v for i, v in idents.items() if i != self.knobeln},
                         {i: v for i, v in old.items() if i != self.knobeln}, "every other badge is untouched")
        self.assertEqual(struct.unpack_from("<I", idents[self.knobeln], 8)[0], 2, "the sticker carries Ordner's ID")
        self.assertEqual(idents[self.knobeln][:8] + idents[self.knobeln][12:],
                         old[self.knobeln][:8] + old[self.knobeln][12:], "same badge ID, index and sub")
        a = bdg.INFO + self.knobeln * 0x28
        self.assertEqual(now[a + 16:a + 0x28], was[a + 16:a + 0x28])
        self.assertEqual(now[0xA028 + 2 * 0x30:0xA028 + 3 * 0x30], was[0xA028 + 3 * 0x30:0xA028 + 4 * 0x30],
                         "the record of the set that went is a free record again")
        return idents

    def test_a_dry_run_changes_nothing(self):
        before = self.untouched()
        code, out = self.merge("--badges-dir", self.pngs)
        self.assertEqual(code, 0, out)
        self.assertIn(f"Collection: 'Serien 2' (1 badge(s) from index {self.knobeln}) joins 'Ordner': "
                      f"{len(self.ordner)} -> {len(self.ordner) + 1} badges, 3 -> 2 sets; no badge moves.", out)
        self.assertIn("Live layout: 1 placement(s) rewritten", out)
        self.assertIn("the case's view goes back to all sets", out)
        self.assertIn("Saved layout 5: not saved, left as it is.", out)
        self.assertIn("Dry run: nothing was written", out)
        self.assertEqual(self.untouched(), before)

    def test_write_merges_the_collection_the_live_layout_and_the_saved_layouts(self):
        code, out = self.slot(2, "--write")                            # a saved layout that uses the sticker
        self.assertEqual(code, 0, out)
        data, was, raw_was = self.state()
        code, out = self.merge("--badges-dir", self.pngs, "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("Saved layout 2: 1 placement(s) rewritten", out)
        self.assertIn("Saved layout 1: 1 placement(s) rewritten", out, "a copy of the live layout")
        self.assertIn("extdata 000014d1 and 0000165c hold the merged collection", out)
        data_now, now, raw = self.state()
        self.assertEqual(data_now, data, "names and images are not touched")
        idents = self.assert_merged(data, was, now)

        rec = bdg.LAYOUT + 3 * 24                                      # the placement place() added
        self.assertEqual(now[rec:rec + 16], idents[self.knobeln], "the live placement names the badge as it is now")
        self.assertEqual(now[rec + 16:rec + 24], was[rec + 16:rec + 24], "where it was")
        self.assertEqual(now[bdg.LAYOUT:rec], was[bdg.LAYOUT:rec], "the other placements are untouched")
        self.assertEqual(struct.unpack_from("<II", now, 0x10), (0xFFFFFFFF, 0), "the case shows all sets")
        Badges(data, now)                                              # 3DSort's reader takes the file

        mask = bytearray(raw)
        mask_was = bytearray(raw_was)
        for n in range(1, 9):
            a, b = slots.span(n, "badges")
            if n in (1, 2, 3, 4, 8):
                self.assert_merged(data, bytes(raw_was[a:b]), bytes(raw[a:b]))
                mask[a:b] = mask_was[a:b] = bytes(b - a)
        self.assertEqual(mask, mask_was, "nothing else in MngFile.dat changed, the unsaved slots included")
        icon = where_in(raw, 2)[4]["Knobeln"]
        self.assertEqual((icon, Badges(data, now).catalog[icon]["setName"]), (self.knobeln, "Ordner"),
                         "the saved layout still decorates the folder with the sticker")

        self.assertEqual(json.loads((self.data / "merged.json").read_text("utf-8"))["merged"],
                         [{"set_id": 3, "name": "Serien 2", "into": "Ordner", "into_set_id": 2, "badges": 1,
                           "date": json.loads((self.data / "merged.json").read_text("utf-8"))["merged"][0]["date"]}])
        self.assertFalse((self.pngs / "Serien 2").exists())
        self.assertEqual((self.pngs / "Ordner" / "Knobeln.png").read_bytes(), b"Knobeln")

        folder_plan(self.root)                                         # a plan that takes every icon from "Ordner"
        code, out = self.slot(3, "--write")
        self.assertEqual(code, 0, out)
        self.assertEqual(where_in(self.state()[2], 3)[4]["Knobeln"], self.knobeln, "plans find it in the other set")

        before = self.untouched()
        code, out = self.merge("--write")                              # a second merge has nothing to do
        self.assertEqual(code, 2, out)
        self.assertIn("the collection holds no set called 'Serien 2'", out)
        self.assertEqual(self.untouched(), before)

    def test_what_it_refuses(self):
        before = self.untouched()
        code, out = self.merge("--write", names=("Ordner", "Serien"))
        self.assertEqual(code, 2, out)
        self.assertIn("'Ordner' must be the last one and 'Serien' the one right before it", out)
        code, out = self.merge("--write", names=("Serien 2", "Serien"))
        self.assertEqual(code, 2, out)
        self.assertIn("'Serien 2' must be the last one and 'Serien' the one right before it", out)

        (self.pngs / "Ordner" / "Knobeln.png").write_bytes(b"another picture")
        code, out = self.merge("--badges-dir", self.pngs, "--write")
        self.assertEqual(code, 2, out)
        self.assertIn("already holds Knobeln.png", out)
        (self.pngs / "Ordner" / "Knobeln.png").unlink()
        code, out = self.merge("--badges-dir", self.root / "round", "--write")
        self.assertEqual(code, 2, out)
        self.assertIn("it must hold the folders 'Serien 2' and 'Ordner'", out)
        self.assertEqual(self.untouched(), before)

        tree = self.decrypted(BADGES, "renamed")                       # two badges of one name in one set
        data = bytearray((tree / DATA).read_bytes())
        first = self.knobeln - len(self.ordner)                        # the first badge of "Ordner"
        for lang in range(16):
            a, b = (0x35E80 + (i * 16 + lang) * 0x8A for i in (first, self.knobeln))
            data[b:b + 0x8A] = data[a:a + 0x8A]
        (tree / DATA).write_bytes(data)
        self.fake.import_(BADGES, self.sd, tree)
        before = self.untouched()
        code, out = self.merge("--write")
        self.assertEqual(code, 2, out)
        self.assertIn(f"'Ordner' already holds a badge called {self.ordner[0]!r}", out)
        self.assertEqual(self.untouched(), before)

    def test_a_failed_import_puts_both_extdata_back(self):
        before = self.untouched()
        for fake in (Damaging(self.root / "console" / "plain"), DamagingSlots(self.root / "console" / "plain")):
            code, out = self.merge("--badges-dir", self.pngs, "--write", fake=fake)
            self.assertEqual(code, 1, out)
            self.assertIn("both extdata in", out)
            self.assertIn("were put back as they were", out)
            self.assertEqual(self.untouched(), before, "nothing unproven is left for push, no note, no PNG moved")

    def test_pull_merge_push_sends_both_extdata_and_restore_undoes_it(self):
        self.server = Console(self.sd, rename_over=False)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        os.environ["CONSOLE_FTP"] = f"127.0.0.1:{self.server.server_address[1]}"
        mirror = self.root / "mirror"

        def sync(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = ftp_sync.main([args[0], "--mirror", str(mirror), "--env", str(self.root / "none.env"),
                                      *args[1:]])
            return code, out.getvalue()

        code, out = sync("pull")
        self.assertEqual(code, 0, out)
        data, was, _ = self.state()
        console_before = files(self.sd)
        code, out = self.merge("--write", sd=mirror)
        self.assertEqual(code, 0, out)
        self.assertEqual(files(self.sd), console_before, "the merge works on the mirror")

        del self.server.log[:]
        code, out = sync("push", "--write")
        self.assertEqual(code, 0, out)
        sent = sorted({line.split("extdata/00000000/")[1].split("/")[0] for line in self.server.log
                       if line.startswith("STOR")})
        self.assertEqual(sent, ["000014d1", "0000165c"])
        _, now, raw = self.state()
        self.assert_merged(data, was, now)
        a, b = slots.span(1, "badges")
        self.assertEqual(slots.badge_idents(raw[a:b]), slots.badge_idents(now),
                         "the saved layout's copy of the collection is the console's")

        code, out = sync("restore", "--write")
        self.assertEqual(code, 0, out)
        self.assertEqual(files(self.sd), console_before)


if __name__ == "__main__":
    unittest.main()
