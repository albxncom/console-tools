"""Tests of verify_gamelists.py --replace and create_collection.py on names that XML has to escape.

    python3 test_esde_sync.py

Every test builds an ES-DE folder and a ROM folder of its own in a temporary folder and runs the scripts as a user does.
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent


def run(script, *args):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, str(HERE / script), *map(str, args)], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
    if done.returncode:
        raise AssertionError(f"{script} ended with {done.returncode}:\n{done.stdout}")
    return done.stdout


def parse(path):
    """The file as XML; ES-DE writes files with several roots, so they get one around them."""
    return ET.fromstring("<all>" + re.sub(r"^<\?xml.*?\?>", "", path.read_text("utf-8")) + "</all>")


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.esde, self.roms = Path(tmp.name, "es-de"), Path(tmp.name, "roms")
        self.gamelist = self.esde / "gamelists" / "nes" / "gamelist.xml"
        self.settings = self.esde / "settings" / "es_settings.xml"
        for folder in (self.gamelist.parent, self.settings.parent, self.roms / "nes"):
            folder.mkdir(parents=True)


class ReplaceTest(Case):
    def replace(self, games, roms):
        """games: what stands inside each <path>, as raw XML; returns the output and the paths of the new gamelist."""
        for name in roms:
            (self.roms / "nes" / name).write_bytes(b"rom")
        entries = "".join(f"\t<game>\n\t\t<path>{raw}</path>\n\t\t<name>A &amp; B</name>\n\t</game>\n" for raw in games)
        self.gamelist.write_text('<?xml version="1.0"?>\n<alternativeEmulator>\n\t<label>Any</label>\n'
                                 f"</alternativeEmulator>\n<gameList>\n{entries}</gameList>\n", "utf-8")
        out = run("verify_gamelists.py", "--esde-dir", self.esde, "--roms-dir", self.roms, "--replace")
        return out, [p.text for p in parse(self.gamelist).iterfind(".//game/path")]

    def count(self, out):
        return int(re.search(r"Auto-Replaced: (\d+)", out).group(1))

    def test_every_kind_of_name_is_replaced(self):
        for old, new in (("Cat & Dog Quest (Old).nes", "Cat & Dog Quest (New).nes"),
                         ("Moon and Sun Farm.nes", "Moon & Sun Farm.nes"),
                         ("Robots & Rockets.nes", "Robots and Rockets.nes"),
                         ("Less Than Three.nes", "Less < Three.nes"),
                         ("Big > Small < Tiny (Old).nes", "Big > Small < Tiny (New).nes"),
                         ("Baker's Run (Old).nes", "Baker's Run (New).nes"),
                         ("Äpfeljagd (Old).nes", "Äpfeljagd (New).nes"),
                         ("Tab & Stop (Old).nes", "Tab &\tStop (New).nes"),
                         ("Two Lines (Old).nes", "Two\nLines (New).nes"),
                         ("Plain Name (Old).nes", "Plain Name (New).nes")):
            with self.subTest(old=old, new=new):
                self.setUp()
                out, paths = self.replace(["./" + escape(old)], [new])
                self.assertEqual(paths, ["./" + new])
                self.assertEqual(self.count(out), 1)

    def test_other_spellings_of_the_same_character(self):
        for raw in ("./Baker&apos;s Run (Old).nes", "./Baker&#39;s Run (Old).nes", "\n\t./Baker&#x27;s Run (Old).nes\n"):
            with self.subTest(raw=raw):
                self.setUp()
                out, paths = self.replace([raw], ["Baker's Run (New).nes"])
                self.assertEqual([p.strip() for p in paths], ["./Baker's Run (New).nes"])
                self.assertEqual(self.count(out), 1)

    def test_all_in_one_file_and_the_count(self):
        out, paths = self.replace(["./Cat &amp; Dog Quest (Old).nes", "./sub/Nowhere &amp; Gone.nes", "./Here &amp; Now.nes"],
                                  ["Cat & Dog Quest (New).nes", "Here & Now.nes"])
        self.assertEqual(paths, ["./Cat & Dog Quest (New).nes", "./sub/Nowhere & Gone.nes", "./Here & Now.nes"])
        self.assertEqual(self.count(out), 1)
        self.assertIn("Total Missing ROMs Found: 2", out)
        self.assertIn("(Not replaced): 1", out)

    def test_a_path_it_cannot_replace_is_not_counted(self):
        out, paths = self.replace(["<![CDATA[./Cat & Dog Quest (Old).nes]]>"], ["Cat & Dog Quest (New).nes"])
        self.assertEqual(paths, ["./Cat & Dog Quest (Old).nes"])
        self.assertEqual(self.count(out), 0)
        self.assertNotIn("Saved", out)

    def test_one_path_spelled_in_two_ways(self):
        out, paths = self.replace(["./Cat &amp; Dog Quest (Old).nes", "<![CDATA[./Cat & Dog Quest (Old).nes]]>",
                                   "./Cat &#38; Dog Quest (Old).nes"], ["Cat & Dog Quest (New).nes"])
        self.assertEqual(paths, ["./Cat & Dog Quest (New).nes", "./Cat & Dog Quest (Old).nes", "./Cat & Dog Quest (New).nes"])
        self.assertEqual(self.count(out), 2)
        self.assertIn("(Not replaced): 1", out)

    def test_a_file_name_xml_cannot_hold(self):
        for char in "\x07\r":
            with self.subTest(char=char):
                self.setUp()
                out, paths = self.replace(["./Bell Tower (Old).nes", "./Plain Field (Old).nes"],
                                          [f"Bell Tower (New{char}).nes", "Plain Field (New).nes"])
                self.assertEqual(paths, ["./Bell Tower (Old).nes", "./Plain Field (New).nes"])
                self.assertEqual(self.count(out), 1)

    def test_the_rest_of_the_file_stays_as_it_is(self):
        other = ("<!-- <path>./Cat &amp; Dog (Old).nes</path> -->\n"
                 "<folder>\n\t<path>./Cat &amp; Dog (Old).nes</path>\n</folder>\n")
        (self.roms / "nes" / "Cat & Dog (New).nes").write_bytes(b"rom")
        text = f"<gameList>\n{other}<game><path>./Cat &amp; Dog %s.nes</path><desc>&quot;x&quot; &#233;</desc></game>\n</gameList>\n"
        self.gamelist.write_text(text % "(Old)", "utf-8")
        run("verify_gamelists.py", "--esde-dir", self.esde, "--roms-dir", self.roms, "--replace")
        self.assertEqual(self.gamelist.read_text("utf-8"), text % "(New)")


class SettingsTest(Case):
    HEAD = '<?xml version="1.0"?>\n<bool name="Any" value="true" />\n'

    def create(self, name):
        self.gamelist.write_text("<gameList><game><path>./a.nes</path><name>Moon Farm</name></game></gameList>", "utf-8")
        return run("create_collection.py", "--esde-dir", self.esde, "Moon", "--name", name, "--yes")

    def collections(self):
        """What a reader of es_settings.xml sees: the value of each CollectionSystemsCustom."""
        return [e.get("value") for e in parse(self.settings) if e.get("name") == "CollectionSystemsCustom"]

    def test_a_name_to_escape(self):
        for start in ("", '<string name="CollectionSystemsCustom" value="" />\n'):
            for name in ("Cat & Dog", "Less < More", 'The "Best"', "Baker's", "Äpfel"):
                with self.subTest(name=name, start=start):
                    self.settings.write_text(self.HEAD + start, "utf-8")
                    self.assertIn("Successfully activated", self.create(name))
                    self.assertEqual(self.collections(), [name])
                    before = self.settings.read_bytes()
                    self.assertIn("already enabled", self.create(name))
                    self.assertEqual(self.settings.read_bytes(), before)

    def test_a_name_beside_escaped_ones(self):
        self.settings.write_text(self.HEAD + '<string name="CollectionSystemsCustom" value="Cat &amp; Dog,Zoo" />\n', "utf-8")
        self.create("Moon & Sun")
        self.assertEqual(self.collections(), ["Cat & Dog,Moon & Sun,Zoo"])

    def test_a_file_with_names_that_were_never_escaped(self):
        self.settings.write_text(self.HEAD + '<string name="CollectionSystemsCustom" value="Cats&regions,Rock &amp; Roll" />\n', "utf-8")
        self.create("Zoo")
        self.assertEqual(self.collections(), ["Cats&regions,Rock & Roll,Zoo"])


if __name__ == "__main__":
    unittest.main()
