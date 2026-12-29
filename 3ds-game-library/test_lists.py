"""Tests of lists.py, and of pick.py and join.py reading what it wrote.

    python3 -I test_lists.py

The library, the data dir and every game in them are made up and live in a temporary folder.
"""
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOON, STAR = "0004000000ABC100 Moon Farm (CTR-P-AMFP) (E).cia", "0004000000ABC200 Stärne & Co (CTR-P-ASCP) (E).cia"
TDB = ('<datafile><game name="{0}"><id>{1}</id><region>EUR</region><type/><languages>EN</languages>'
       '<locale lang="EN"><title>{0}</title></locale></game></datafile>')


class ListsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.library, self.data = Path(tmp.name, "library"), Path(tmp.name, "data")
        for folder in (self.library / "n3ds", self.library / "nds", self.data):
            folder.mkdir(parents=True)

    def rom(self, name, size):
        (self.library / name).write_bytes(b"\0" * size)

    def zip(self, name, entries):
        with zipfile.ZipFile(self.library / name, "w", zipfile.ZIP_DEFLATED) as z:
            for entry, size in entries.items():
                z.writestr(entry, b"\0" * size)

    def run_script(self, script, *args, code=0):
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(HERE / script), "--data", str(self.data),
                               *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
        self.assertEqual(done.returncode, code, done.stdout)
        return done.stdout

    def lists(self, code=0):
        return self.run_script("lists.py", self.library, code=code)

    def read(self, name):
        return json.loads((self.data / "web" / name).read_text("utf-8"))

    def fill(self):
        self.rom(f"n3ds/{STAR}", 300)
        self.rom(f"n3ds/{MOON}", 200)
        self.rom("nds/0042 - Cat Errand (Europe).nds", 500)
        self.zip("nds/Dog Errand (Europe).zip", {"readme.txt": 9, "xy-dogerr.nds": 7000})

    def test_shapes(self):
        self.fill()
        self.lists()
        self.assertEqual(self.read("hub-n3ds.json"), [{"name": MOON, "size": 200}, {"name": STAR, "size": 300}])
        self.assertEqual(self.read("hub-nds.json"), {"games": [
            {"name": "0042 - Cat Errand (Europe).nds", "file": "0042 - Cat Errand (Europe).nds", "size": 500},
            {"name": "Dog Errand (Europe).nds", "file": "Dog Errand (Europe).zip", "size": 7000}]})

    def test_names_come_out_composed(self):
        self.rom("n3ds/Sta\u0308rne.cia", 1)
        self.zip("nds/Mu\u0308hle.zip", {"other.nds": 2})
        self.lists()
        self.assertEqual(self.read("hub-n3ds.json"), [{"name": "St\u00e4rne.cia", "size": 1}])
        self.assertEqual(self.read("hub-nds.json"), {"games": [{"name": "M\u00fchle.nds", "file": "M\u00fchle.zip", "size": 2}]})

    def test_names_are_safe_for_the_card(self):
        for stem, name in {'Who? "Me": <A|B>*': "Who_ _Me__ _A_B__", " Dots... ": "Dots", "aux": "_aux",
                           "L" * 241 + "\U0001f3ae" * 3: "L" * 241 + "\U0001f3ae" * 2, "M" * 251: "M" * 246}.items():
            with self.subTest(stem=stem):
                self.setUp()
                self.rom(f"nds/{stem}.nds", 3)
                self.lists()
                self.assertEqual(self.read("hub-nds.json"), {"games": [{"name": name + ".nds", "file": stem + ".nds", "size": 3}]})

    def test_a_damaged_zip_does_not_stop_the_run(self):
        self.zip("nds/M.zip", {"M\u00fchle.nds": 5})
        good = (self.library / "nds" / "M.zip").read_bytes()
        end, far = good.rindex(b"PK\5\6"), b"\xff\xff\xff\x7f"
        for what, data in {"a name that is not UTF-8": good.replace("\u00fc".encode("utf-8"), b"\xff\xff"),
                           # Python 3.9 seeks to before the start of the file for this one
                           "a table of contents of 2 GiB": good[:end + 12] + far + good[end + 16:],
                           "a table of contents 2 GiB away": good[:end + 16] + far + good[end + 20:],
                           "the end cut off": good[:-30]}.items():
            with self.subTest(what=what):
                self.setUp()
                self.fill()
                (self.library / "nds" / "Broken.zip").write_bytes(data)
                self.assertIn("left out: nds/Broken.zip: not a readable zip", self.lists())
                self.assertEqual(len(self.read("hub-n3ds.json")), 2)
                self.assertEqual([g["file"] for g in self.read("hub-nds.json")["games"]],
                                 ["0042 - Cat Errand (Europe).nds", "Dog Errand (Europe).zip"])

    def test_a_file_the_system_refuses_stops_the_run(self):
        self.fill()
        (self.library / "nds" / "Dog Errand (Europe).zip").chmod(0)
        self.assertIn("Dog Errand (Europe).zip", self.lists(code=1))
        self.assertFalse((self.data / "web").exists())

    def test_what_is_left_out(self):
        self.rom("n3ds/._Moon.cia", 1)
        self.rom("n3ds/notes.txt", 1)
        (self.library / "n3ds" / "Folder.cia").mkdir()
        self.rom("nds/0042 - Cat Errand (Europe).nds", 500)
        self.zip("nds/Cat Errand (Europe).zip", {"Cat Errand (Europe).nds": 500})
        self.zip("nds/Two.zip", {"a.nds": 1, "b.nds": 1})
        self.zip("nds/None.zip", {"readme.txt": 1})
        self.zip("nds/Mac.zip", {"sub/Mac.NDS": 4, "__MACOSX/sub/._Mac.NDS": 1})
        self.zip("nds/Empty.zip", {"a.nds": 0})
        self.zip("nds/Locked.zip", {"a.nds": 5})
        locked = self.library / "nds" / "Locked.zip"
        data = bytearray(locked.read_bytes())
        data[data.rindex(b"PK\1\2") + 8] |= 1
        locked.write_bytes(data)
        self.rom("nds/Broken.zip", 100)
        out = self.lists()
        self.assertEqual(self.read("hub-n3ds.json"), [])
        self.assertEqual([(g["name"], g["file"], g["size"]) for g in self.read("hub-nds.json")["games"]],
                         [("0042 - Cat Errand (Europe).nds",) * 2 + (500,), ("Mac.nds", "Mac.zip", 4)])
        for line in ("n3ds/notes.txt: not a .cia file", "n3ds/Folder.cia: not a .cia file", "nds/Two.zip: 2 .nds files",
                     "nds/None.zip: 0 .nds files", "nds/Broken.zip: not a readable zip",
                     "nds/Empty.zip: the .nds in the zip is empty", "nds/Locked.zip: the zip is encrypted",
                     "nds/Cat Errand (Europe).zip: same game as 0042 - Cat Errand (Europe).nds"):
            self.assertIn("left out: " + line, out)
        self.assertNotIn("._Moon", out)

    def test_a_missing_folder_leaves_the_old_lists(self):
        self.fill()
        self.lists()
        before = [(p.name, p.read_bytes()) for p in sorted((self.data / "web").iterdir())]
        self.rom("n3ds/New.cia", 1)
        (self.library / "nds").rename(self.library / "away")
        self.assertIn("error: ", self.lists(code=1))
        self.assertEqual([(p.name, p.read_bytes()) for p in sorted((self.data / "web").iterdir())], before)

    def test_pick_reads_the_lists(self):
        self.fill()
        self.lists()
        (self.data / "picks.json").write_text(json.dumps({"3ds": {"00abc100": "Moon Farm"}, "ds": ["Dog Errand"]}), "utf-8")
        self.run_script("pick.py")
        self.assertEqual((self.data / "list-n3ds.txt").read_text("utf-8"), MOON + "\n")
        self.assertEqual((self.data / "list-nds.txt").read_text("utf-8"), "Dog Errand (Europe).zip\n")

    def test_join_reads_the_lists(self):
        self.fill()
        self.lists()
        for folder in ("gametdb", "old"):
            (self.data / folder).mkdir()
        row = dict(code="AMFP", tid="0004000000ABC100", file=MOON, size=200, title="Moon Farm", reg="E", typ="legit", ver="1.0")
        for name, text in {
                "gametdb/3dstdb.xml": TDB.format("Moon Farm", "AMFP"), "gametdb/dstdb.xml": TDB.format("Dog Errand", "ADQP"),
                "old/games.json": "[]", "n3ds-codes.txt": "", "ds-files.txt": "", "web/n3ds-rows.json": json.dumps([row]),
                "web/nds-codes.json": json.dumps([{"file": "Dog Errand (Europe).zip", "code": "ADQP", "title": "DOG"},
                                                  {"file": "Gone.zip", "code": "AGOP", "title": "GONE"}])}.items():
            (self.data / name).write_text(text, "utf-8")
        self.assertIn("skip (not in hub list): Gone.zip", self.run_script("join.py"))
        self.assertEqual([(r["sys"], r["file"], r["size"], r["tdb"]["title"]) for r in self.read("joined.json")],
                         [("3DS", MOON, 200, "Moon Farm"), ("DS", "Dog Errand (Europe).zip", 7000, "Dog Errand")])


if __name__ == "__main__":
    unittest.main()
