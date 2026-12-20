"""Tests of append_badges.py, of the rollback after a failed import, and of the whole route for saved layouts:
pull, append a badge set into the mirror, write a slot that uses it, push.

    python3 -I test_append_badges.py

The card is the synthetic one of test_apply.py. save3ds is a stand-in that keeps every extdata where save3ds keeps
it, as numbered files inside the SD tree, so that the files can travel through ftp_sync.py. badge_sets.py is a
stand-in too (it lives in another repository): a script that returns a prepared collection with one set more.
"""
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import append_badges  # noqa: E402
import apply  # noqa: E402
import ftp_sync  # noqa: E402
import slots  # noqa: E402
from app import FakeSave3ds  # noqa: E402
from core import badges as bdg  # noqa: E402
from core.badges import Badges  # noqa: E402
from test_apply import ORDNER, build_card, build_slots, folder_plan, files, where_in  # noqa: E402
from test_ftp_sync import Console  # noqa: E402

HOME, BADGES, SLOTS = apply.EXTDATA_ID, apply.BADGE_EXTDATA_ID, apply.SLOTS_EXTDATA_ID
FLIP = bytes(i ^ 0xFF for i in range(256))

TOOL = '''import argparse, shutil, sys
from pathlib import Path
p = argparse.ArgumentParser()
a = p.add_subparsers(dest="command").add_parser("append")
for name in ("--data", "--in", "--out", "--name"):
    a.add_argument(name)
a.add_argument("set_dir")
args = p.parse_args()
tree, out, data = Path(getattr(args, "in")), Path(args.out), Path(args.data)
if (tree / "user" / "BadgeMngFile.dat").read_bytes() != Path(BASE, "user", "BadgeMngFile.dat").read_bytes():
    sys.exit("error: the set is already in the collection")
manifest = data / "manifest.json"
print("manifest before:", manifest.read_text("utf-8") if manifest.is_file() else "none")
shutil.copytree(tree, out)
for name in ("BadgeData.dat", "BadgeMngFile.dat"):
    shutil.copyfile(Path(RESULT, "user", name), out / "user" / name)
manifest.write_text(args.name, "utf-8")
print("appended set", args.name, "from", Path(args.set_dir).name)
'''


class ContainerFake(FakeSave3ds):
    """An extdata is <eid>/00000000/00000001 (the index) plus one numbered file per entry, every byte flipped.
    An import deletes them all and writes them anew, numbered the other way round each time."""

    def folder(self, extdata_id, sd_root):
        (hit,) = [p for p in Path(sd_root).glob(f"Nintendo 3DS/*/*/extdata/00000000/{extdata_id[-8:]}")
                  if (p.parent / "000014d1").is_dir()]
        return hit / "00000000"

    def extract(self, extdata_id, sd_root, out_dir):
        folder, out_dir = self.folder(extdata_id, sd_root), Path(out_dir)
        index = json.loads((folder / "00000001").read_bytes().translate(FLIP))
        for rel in index["dirs"]:
            (out_dir / rel).mkdir(parents=True, exist_ok=True)
        for rel, number in index["files"].items():
            (out_dir / rel).parent.mkdir(parents=True, exist_ok=True)
            (out_dir / rel).write_bytes((folder / number).read_bytes().translate(FLIP))

    def import_(self, extdata_id, sd_root, src_dir):
        folder, src = self.folder(extdata_id, sd_root), Path(src_dir)
        index = folder / "00000001"
        turned = index.is_file() and not json.loads(index.read_bytes().translate(FLIP))["turned"]
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        names = sorted((p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file()), reverse=turned)
        numbers = {rel: f"{n:08x}" for n, rel in enumerate(names, 2)}
        for rel, number in numbers.items():
            (folder / number).write_bytes((src / rel).read_bytes().translate(FLIP))
        dirs = sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_dir())
        index.write_bytes(json.dumps({"files": numbers, "dirs": dirs, "turned": turned}).encode().translate(FLIP))


class Damaging(ContainerFake):
    """An import that leaves one container damaged, as a crash or a full disk in the middle would."""

    def import_(self, extdata_id, sd_root, src_dir):
        super().import_(extdata_id, sd_root, src_dir)
        victim = max(self.folder(extdata_id, sd_root).iterdir(), key=lambda p: p.stat().st_size)
        blob = victim.read_bytes()
        victim.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))


class RouteTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="home-layout-route-test-")
        self.root = Path(self._tmp.name)
        ordner = [n for n in ORDNER if n != "Knobeln"]
        console = self.root / "console"
        build_slots(console, build_card(console, ordner=ordner))
        build_card(self.root / "staged", ordner=ordner, serien2=("Knobeln",))   # the same collection plus one set
        self.staged = self.root / "staged" / "badge_plain"
        self.sd, self.keys = console / "sd", console / "sd" / "3DSort"
        self.fake = ContainerFake(console / "plain")
        for extdata_id, tree in ((HOME, "plain"), (BADGES, "badge_plain"), (SLOTS, "slots_plain")):
            self.fake.import_(extdata_id, self.sd, console / tree)
        folder_plan(self.root, {"Knobeln": "Serien 2"})
        self.data = self.root / "badge-data"
        self.data.mkdir()
        (self.root / "Serien 2").mkdir()
        self.tool = self.write_tool("badge_sets.py", self.staged)
        self.server = None

    def tearDown(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        os.environ.pop("CONSOLE_FTP", None)
        self._tmp.cleanup()

    def write_tool(self, name, result):
        path = self.root / name
        path.write_text(f"BASE = {str(self.root / 'console' / 'badge_plain')!r}\nRESULT = {str(result)!r}\n" + TOOL,
                        "utf-8")
        return path

    def call(self, main, args, fake):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main([str(a) for a in args], save3ds=fake or self.fake)
        return code, out.getvalue()

    def append(self, *extra, sd=None, fake=None, tool=None):
        return self.call(append_badges.main, ["--sd", sd or self.sd, "--keys", self.keys, "--tool", tool or self.tool,
                                              "--badge-data", self.data, "--data", self.root / "state",
                                              "--name", "Serien 2", self.root / "Serien 2", *extra], fake)

    def slot(self, n, *extra, sd=None, fake=None):
        return self.call(apply.main, ["--sd", sd or self.sd, "--keys", self.keys, "--slot", n,
                                      "--layout", self.root / "folders.json", "--overrides", self.root / "overrides.json",
                                      "--data", self.root / "state", *extra], fake)

    def decrypted(self, extdata_id, name, sd=None):
        target = self.root / "check" / name
        if target.exists():
            shutil.rmtree(target)
        self.fake.extract(extdata_id, sd or self.sd, target)
        return target

    def test_a_dry_run_changes_neither_the_mirror_nor_the_data_dir(self):
        (self.data / "manifest.json").write_text("the IDs handed out so far", "utf-8")
        before = files(self.sd)
        code, out = self.append()
        self.assertEqual(code, 0, out)
        self.assertIn("badge_sets.py: manifest before: the IDs handed out so far", out, "it worked on a copy")
        self.assertIn("badge_sets.py: appended set Serien 2 from Serien 2", out)
        was, now = map(int, re.search(r"Collection: 2 -> 3 sets, (\d+) -> (\d+) badges", out).groups())
        self.assertEqual(now, was + 1)
        self.assertIn("Dry run: nothing was written", out)
        self.assertEqual(files(self.sd), before)
        self.assertEqual((self.data / "manifest.json").read_text("utf-8"), "the IDs handed out so far")
        self.assertEqual(sorted(p.name for p in self.data.iterdir()), ["manifest.json"])
        appended = self.root / "state" / "badge-work" / "appended"
        self.assertEqual(files(appended), files(self.staged), "the tree for apply.py --badges")

        code, out = self.slot(2, "--badges", appended, "--write")     # ... which a write still refuses
        self.assertEqual(code, 2, out)
        self.assertIn("--badges is not the badge collection of", out)
        self.assertEqual(files(self.sd), before)

    def test_write_puts_the_set_into_the_mirror_and_a_slot_can_use_it(self):
        code, out = self.slot(2, "--write")
        self.assertEqual(code, 1, out)
        self.assertIn('0 badge(s) with this name in set "Serien 2"', out)

        code, out = self.append("--write")
        self.assertEqual(code, 0, out)
        self.assertIn("extdata 000014d1 holds the collection with the new set", out)
        self.assertEqual(files(self.decrypted(BADGES, "badges")), files(self.staged))
        self.assertEqual((self.data / "manifest.json").read_text("utf-8"), "Serien 2", "the real data dir this time")

        code, out = self.slot(2, "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("Verify: decrypted again, slot 2 matches the plan", out)
        raw = (self.decrypted(SLOTS, "slots") / "user" / "MngFile.dat").read_bytes()
        catalog = Badges((self.staged / "user" / "BadgeData.dat").read_bytes(),
                         (self.staged / "user" / "BadgeMngFile.dat").read_bytes()).catalog
        self.assertEqual(catalog[where_in(raw, 2)[4]["Knobeln"]]["setName"], "Serien 2")

        before = files(self.sd)
        code, out = self.append("--write")                            # a second append has nothing to do
        self.assertEqual(code, 2, out)
        self.assertIn("badge_sets.py append stopped (exit 1): error: the set is already in the collection", out)
        self.assertEqual(files(self.sd), before)

    def test_a_tree_that_moves_an_existing_badge_is_refused(self):
        moved = self.root / "moved"
        shutil.copytree(self.staged, moved)
        mng = bytearray((moved / "user" / "BadgeMngFile.dat").read_bytes())
        mng[bdg.INFO + 4] ^= 0x40                                     # badge 0 gets another badge ID
        (moved / "user" / "BadgeMngFile.dat").write_bytes(mng)
        before = files(self.sd)
        code, out = self.append("--write", tool=self.write_tool("moving.py", moved))
        self.assertEqual(code, 2, out)
        self.assertIn("1 badge(s) that existed are not the same badge at the same index any more (first: index 0)",
                      out)
        self.assertEqual(files(self.sd), before)

    def test_a_failed_import_puts_the_mirror_back(self):
        before = files(self.sd)
        code, out = self.append("--write", fake=Damaging(self.root / "console" / "plain"))
        self.assertEqual(code, 1, out)
        self.assertIn("Verify FAILED, and extdata 000014d1 in", out)
        self.assertIn("was put back as it was", out)
        self.assertEqual(files(self.sd), before, "nothing unproven is left for push")

        self.assertEqual(self.append("--write")[0], 0)                # the same for a slot write
        before = files(self.sd)
        code, out = self.slot(2, "--write", fake=Damaging(self.root / "console" / "plain"))
        self.assertEqual(code, 1, out)
        self.assertIn("Verify FAILED after decrypting again, and extdata 0000165c in", out)
        self.assertEqual(files(self.sd), before)

    def test_pull_append_slot_write_push_sends_both_extdata(self):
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
        code, out = self.append("--write", sd=mirror)
        self.assertEqual(code, 0, out)
        code, out = self.slot(2, "--write", sd=mirror)
        self.assertEqual(code, 0, out)
        console_before = files(self.sd)
        self.assertEqual(sync("status")[0], 0)

        del self.server.log[:]
        code, out = sync("push", "--write")
        self.assertEqual(code, 0, out)
        sent = sorted({line.split("extdata/00000000/")[1].split("/")[0] for line in self.server.log
                       if line.startswith("STOR")})
        self.assertEqual(sent, ["000014d1", "0000165c"], "the collection travels with the slot that uses it")
        base = next(mirror.glob("Nintendo 3DS/*/*/extdata/00000000")).relative_to(mirror)
        self.assertEqual(files(self.sd / base), files(mirror / base), "the console holds what the mirror holds")
        self.assertNotEqual(files(self.sd), console_before)

        mng = (self.decrypted(BADGES, "badges") / "user" / "BadgeMngFile.dat").read_bytes()
        self.assertEqual(mng, (self.staged / "user" / "BadgeMngFile.dat").read_bytes())
        raw = (self.decrypted(SLOTS, "slots") / "user" / "MngFile.dat").read_bytes()
        a, b = slots.span(2, "badges")
        self.assertEqual(slots.badge_idents(raw[a:b]), slots.badge_idents(mng),
                         "the slot's copy of the collection is the console's")
        icon = where_in(raw, 2)[4]["Knobeln"]
        self.assertEqual(Badges((self.staged / "user" / "BadgeData.dat").read_bytes(), mng).catalog[icon]["setName"],
                         "Serien 2")

        code, out = sync("restore", "--write")                        # and the backup of the pull undoes all of it
        self.assertEqual(code, 0, out)
        self.assertEqual(files(self.sd), console_before)
        self.assertEqual({k: v for k, v in files(self.sd / base).items() if k.split("/")[0] in sent},
                         files(mirror / "backup" / "sdroot" / base), "the backup is what the push replaced")


if __name__ == "__main__":
    unittest.main()
