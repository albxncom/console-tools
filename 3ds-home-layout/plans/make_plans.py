"""Plans for HOME layouts 2 (folders by who can play), 3 "Alle" and 4 "Serien-Ordner", and the folder sticker PNGs.

    python3 -I make_plans.py --data <round dir> --picks PICKS --pick-dir DIR --sets DIR [--badge-data DIR]
                             [--new-version NAME ...] [folders] [alle] [serien-ordner]

Without plan names it writes all three. Reads from <round dir>: layout.json (layout.py: group and game order),
folders.json (folders_add.py: the folder plan with the HOME icons) and plans-rules.json (keys below). PICKS is the
JSON of the picked "Raster mit Rahmen" folder icons ({"folders": [{"folder", "pick": {"file"}}]}; only the file
names count, looked up in --pick-dir). --sets is the folder of the installed sets as PNG folders
(<set>/<badge>.png): <last round>/badges, which holds every set installed up to the last round. --badge-data is
badge_sets.py's data dir (default BADGES_DATA from the environment, then the repo's .env, as for append_badges.py):
its manifest.json records every set appended to the console, the truth installed_sets and --sets are checked
against; merged.json beside it (merge_badges.py) names the appended sets that were merged into the set before them
and are no sets of their own any more. Writes into <round dir>:
- folders: folders.layout.json and badges/<decoration_set>/<folder name>.png
- alle: alle.layout.json
- serien-ordner: serien-ordner.layout.json, one sticker per folder in badges/<set>/, and the local preview
  serien-ordner.html. Every set of installed_sets is copied whole into badges/, so that folder is the next round's
  --sets. A sticker that an installed set already holds is frozen: the plan keeps it from that set (the last set of
  installed_sets that holds it), and when the new render differs or the group's games no longer fit a sticker, the
  run warns and keeps the installed picture, because an installed set is never changed. A new sticker, and one
  named by --new-version, goes into the appended set new_set, named by the folder's "decoration_set". A file in
  badges/<new_set>/ that the run did not write and no plan uses stops it: append_badges.py appends the whole folder.

plans-rules.json: decoration_set (layout 2's icon set), destinations (console titles outside the plan -> folder),
serien_set (layout 4's sticker set), installed_sets (every set on the console a sticker may be in, in the order they
were appended, default [serien_set]; each must lie in --sets, every set folder in --sets other than decoration_set
must be listed, and so must every appended set of the manifest that holds a sticker of this plan; after the first
appended set, every listed set must be in the manifest; a merged set is listed nowhere, its stickers are in the
folder of the set it joined), new_set (the set this round appends; not installed, not in --sets, not in the
manifest, merged or not),
folder_names (Serien group -> folder name where the group name does not fit 16 UTF-16 units), stickers (Serien group
of more than four -> the four games its sticker shows), sticker_files (System or Apps -> a 64x64 PNG, relative to
<round dir>, that layout 4 renders in place of the picked icon; it reaches the console with --new-version),
icon_sets (folder -> the set its icon comes from in layouts 2 and 3 where that is not the plan's own set: the set
that holds a newer version of the sticker), lead_folders (the folders that open layouts 2 to 4 right after the Game Card in
cell 1: ["System", "Apps"] fills column 1 of three rows with it; without it the Game Card comes after the folders,
in layout 3 after the games and before the folders), theme (the theme each of the three saved
layouts gets, as apply.py reads it: "none" is the white HOME Menu; without it a slot keeps its theme).
"""
import argparse
import base64
import html
import io
import json
import os
import shutil
import sys
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw

PLANS = ("folders", "alle", "serien-ordner")
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"   # the repo's .env, as apply.py reads it


def setting(name):
    """From the environment, else from the repo's .env (one KEY=value per line); the flag wins over both."""
    if os.environ.get(name):
        return os.environ[name]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text("utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name and value.strip():
                return value.strip().strip("\"'")
    return None


ap = argparse.ArgumentParser(usage=__doc__)
ap.add_argument("--data", required=True, type=Path, metavar="DIR", help="the round's folder")
for flag in ("--picks", "--pick-dir", "--sets"):
    ap.add_argument(flag, required=True, type=Path)
ap.add_argument("--badge-data", type=Path, default=setting("BADGES_DATA"), metavar="DIR",
                help="badge_sets.py's data dir with manifest.json (default: BADGES_DATA)")
ap.add_argument("--new-version", action="append", default=[], metavar="NAME",
                help="a Serien-Ordner folder whose installed sticker gets the new render in new_set (repeatable)")
ap.add_argument("plans", nargs="*")
args = ap.parse_args()
if set(args.plans) - set(PLANS):
    ap.error(f"plan names: {', '.join(PLANS)}")
wanted = args.plans or PLANS
out_dir = args.data

serien = json.loads((out_dir / "layout.json").read_text("utf-8"))
folder_plan = json.loads((out_dir / "folders.json").read_text("utf-8"))
icons = json.loads(args.picks.read_text("utf-8"))
rules = json.loads((out_dir / "plans-rules.json").read_text("utf-8"))
DECORATION_SET, DESTINATIONS = rules["decoration_set"], rules["destinations"]
ICON_SETS, STICKER_FILES = rules.get("icon_sets", {}), rules.get("sticker_files", {})
LEAD = {"lead_folders": rules["lead_folders"]} if rules.get("lead_folders") else {}
LEAD |= {"theme": rules["theme"]} if "theme" in rules else {}   # both keys go into all three plans


def icon(name):
    return {"decoration": name} | ({"decoration_set": ICON_SETS[name]} if name in ICON_SETS else {})


system_of = {g["title"]: g["system"] for group in serien["groups"] for g in group["games"]}
GROUPS = [g for g in serien["groups"] if g["games"]]   # layout 1's banner-only group is no group of the other plans
folders = []
for f in folder_plan:
    games = [] if f["kind"] == "system" else [{"title": i["title"], "system": i["system"]} for i in f["items"]]
    for g in games:
        if system_of.get(g["title"]) != g["system"]:
            sys.exit(f'{g["title"]}: not in the Serien plan as {g["system"]}')
    if len(f["name"].encode("utf-16-le")) > 0x20 or len(games) > 60:
        sys.exit(f'{f["name"]}: name over 16 characters or more than 60 games')
    folders.append({"name": f["name"], **icon(f["name"]), "games": games})
planned = [g["title"] for f in folders for g in f["games"]]
if sorted(planned) != sorted(system_of):
    sys.exit(f"folder and Serien plans differ: {sorted(set(planned) ^ set(system_of))}")

layout2 = {"rows": serien["rows"], "shape": "folders", "decoration_set": DECORATION_SET, **LEAD, "folders": folders,
           "destinations": DESTINATIONS}
layout3 = {"rows": serien["rows"], "shape": "plain", "decoration_set": DECORATION_SET, **LEAD,
           "groups": [{"name": g["name"], "games": g["games"]} for g in GROUPS],
           "folders": [{"name": n, **icon(n)} for n in ("System", "Apps")]}
for name, plan in (("folders", layout2), ("alle", layout3)):
    if name in wanted:
        (out_dir / f"{name}.layout.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1) + "\n", "utf-8")

picks = {f["folder"]: args.pick_dir / Path(f["pick"]["file"]).name for f in icons["folders"]}
if set(picks) != {f["name"] for f in folders}:
    sys.exit(f"raster-rahmen picks do not cover the folders: {sorted(set(picks) ^ {f['name'] for f in folders})}")
for folder in (f["name"] for f in folders):
    if Image.open(picks[folder]).size != (64, 64):
        sys.exit(f"{picks[folder]} is not 64x64")
if "folders" in wanted:
    out = out_dir / "badges" / DECORATION_SET
    out.mkdir(parents=True, exist_ok=True)
    for folder in (f["name"] for f in folders):
        shutil.copyfile(picks[folder], out / f"{folder}.png")   # Anemone3DS names the badge after the file
    print(f"folders.layout.json: {len(folders)} folders, {len(planned)} games")
    print(f"{out}: {len(folders)} icons")
if "alle" in wanted:
    print(f"alle.layout.json: {len(layout3['groups'])} groups, {sum(len(g['games']) for g in layout3['groups'])} games")


# ---- layout 4 "Serien-Ordner": one decorated folder per Serien group -------------------------------------------
SERIEN_SET, NEW_SET = rules["serien_set"], rules["new_set"]
INSTALLED = rules.get("installed_sets", [SERIEN_SET])
NEW_VERSION = set(args.new_version)
FOLDER_NAMES, STICKERS = rules["folder_names"], rules["stickers"]
TILE, GAP, RADIUS, GROUND = 31, 2, 5, (246, 246, 242, 255)   # the look "Raster mit Rahmen" (make_grid.py)
# (tile size, x, y) per game: four as a 2x2 grid, three as a pyramid, two as large tiles overlapping diagonally
SPOTS = {4: [(TILE, 0, 0), (TILE, TILE + GAP, 0), (TILE, 0, TILE + GAP), (TILE, TILE + GAP, TILE + GAP)],
         3: [(TILE, 0, 0), (TILE, TILE + GAP, 0), (TILE, (64 - TILE) // 2, TILE + GAP)],
         2: [(40, 0, 0), (40, 24, 24)]}


def native(item):
    """The icon at its native size: 32x32 for DS (folders.json holds it upscaled with nearest), 48x48 otherwise."""
    im = Image.open(io.BytesIO(base64.b64decode(item["icon"]))).convert("RGBA")
    if item["system"] != "DS":
        return im
    small = im.resize((32, 32), Image.NEAREST)
    if small.resize((48, 48), Image.NEAREST).tobytes() != im.tobytes():
        sys.exit(f"{item['title']}: nearest round trip does not restore the 48x48")
    return small


def scaled(im, size):
    if im.size == (32, 32) and size == 31:
        # a DS icon stays sharp: drop the edge row and column that carry the least ink
        alpha = im.getchannel("A")
        col = lambda x: sum(alpha.getpixel((x, y)) for y in range(32))  # noqa: E731
        row = lambda y: sum(alpha.getpixel((x, y)) for x in range(32))  # noqa: E731
        dx, dy = int(col(0) < col(31)), int(row(0) < row(31))
        return im.crop((dx, dy, dx + 31, dy + 31))
    return im if im.size == (size, size) else im.resize((size, size), Image.LANCZOS)


def tile(im, size):
    big = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, size * 4 - 1, size * 4 - 1), RADIUS * 4, fill=255)
    out = Image.alpha_composite(Image.new("RGBA", (size, size), GROUND), scaled(im, size))
    out.putalpha(big.resize((size, size), Image.LANCZOS))
    return out


def sticker(items):
    out = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    for item, (size, x, y) in zip(items, SPOTS[len(items)]):
        out.alpha_composite(tile(native(item), size), (x, y))
    return out


def ascii_name(name):
    return unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()


def data_uri(png_bytes):
    return "data:image/png;base64," + base64.b64encode(png_bytes).decode()


def png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def preview(entries):
    """Local page: per folder the sticker large and its games with their HOME icons."""
    cards = []
    for e in entries:
        games = "".join(f'<li><img src="{data_uri(png(native(i)))}" alt=""><span>{html.escape(i["title"])}</span></li>'
                        for i in e["items"])
        note = "Inhalt nach Zielregeln, Stand Ordner-Ansicht" if e["by_rule"] else "im Ordner"
        badge = f' <span class="new">neu, Set {html.escape(e["set"])}</span>' if e["set"] == NEW_SET else ""
        cards.append(f'<article><img class="sticker" src="{data_uri(e["png"])}" alt="Sticker {html.escape(e["name"])}">'
                     f'<div><h2>{html.escape(e["name"])}{badge}</h2><p>{len(e["items"])} Titel {note}</p>'
                     f'<ul>{games}</ul></div></article>')
    return f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Serien-Ordner</title>
<style>
:root {{ --bg: #f4f3ef; --card: #ffffff; --ink: #1d1d1b; --muted: #6b6a64; --line: #dddbd3; --accent: #b4441c; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #17171a; --card: #222226; --ink: #ecebe6; --muted: #a09f99; --line: #34343a; --accent: #f08a5d; }} }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--ink); font: 15px/1.45 system-ui, sans-serif; }}
main {{ max-width: 1100px; margin: 0 auto; padding: 24px 16px 48px; }}
h1 {{ margin: 0 0 4px; font-size: 1.6rem; }}
main > p {{ margin: 0 0 24px; color: var(--muted); max-width: 70ch; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px; }}
article {{ display: flex; gap: 16px; background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 16px; }}
.sticker {{ width: 128px; height: 128px; flex: none; image-rendering: pixelated; background: #8f9aa3; border-radius: 10px; padding: 8px; }}
h2 {{ margin: 0; font-size: 1.1rem; }}
.new {{ color: var(--accent); font-size: .8rem; font-weight: 600; }}
article p {{ margin: 0 0 8px; color: var(--muted); font-size: .85rem; }}
ul {{ list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }}
li {{ display: flex; align-items: center; gap: 8px; font-size: .85rem; }}
li img {{ width: 24px; height: 24px; flex: none; image-rendering: pixelated; border-radius: 4px; }}
@media (max-width: 420px) {{ article {{ flex-direction: column; }} }}
</style></head><body><main>
<h1>Serien-Ordner</h1>
<p>Ansicht 4: jede Serie der Serien-Ansicht als Ordner mit einem Sticker im Stil "Raster mit Rahmen", {"zuerst das Spielmodul, dann System und Apps" if "lead_folders" in LEAD else "davor System und Apps, nach allen Ordnern das Spielmodul"}. Reihenfolge wie auf dem HOME-Menü.</p>
<div class="grid">{''.join(cards)}</div>
</main></body></html>
"""


def same_pixels(a, path):
    return path.exists() and Image.open(path).convert("RGBA").tobytes() == a.convert("RGBA").tobytes()


def read_manifest():
    """The appended sets as badge_sets.py recorded them: [({set name, folder}, {badge files}, merged)]; merged: the
    set joined the one before it (merge_badges.py, merged.json). Without the manifest no check is possible."""
    if args.badge_data is None:
        sys.exit("the badge manifest is needed to know which sets are on the console: pass --badge-data or set "
                 "BADGES_DATA (badge_sets.py's data dir, as for append_badges.py)")
    path = args.badge_data / "manifest.json"
    try:
        sets = json.loads(path.read_text("utf-8"))["sets"]
        note = args.badge_data / "merged.json"
        merged = {m["set_id"] for m in json.loads(note.read_text("utf-8"))["merged"]} if note.is_file() else set()
        return [({s["name"], s["folder"]}, {b["file"] for b in s["badges"]}, s["set_id"] in merged) for s in sets]
    except (OSError, ValueError, KeyError, TypeError) as e:
        sys.exit(f"badge manifest {path} unreadable ({e!r}); the installed sets cannot be checked")


def check_sets(sticker_files):
    """Stops when installed_sets, --sets and the badge manifest disagree: a set left out would put its stickers into
    new_set again. The manifest knows every appended set; the sets installed with Anemone3DS before are not in it."""
    if not args.sets.is_dir():
        sys.exit(f"--sets {args.sets}: no such folder")
    if args.sets.resolve() == (out_dir / "badges").resolve():
        sys.exit("--sets is this round's own badges/: pass the last round's badges/")
    everything = read_manifest()
    present = {p.name for p in args.sets.iterdir() if p.is_dir()}
    if gone := sorted(min(n) for n, _, merged in everything if merged and n & (set(INSTALLED) | present)):
        sys.exit(f"{gone} were merged into the set before them (merge_badges.py): take them out of installed_sets, "
                 f"and their PNGs belong in that set's folder in --sets {args.sets} (merge_badges.py --badges-dir)")
    appended = [(n, files) for n, files, merged in everything if not merged]
    if any(NEW_SET in n for n, _, _ in everything):
        sys.exit(f"new_set {NEW_SET!r} was appended on the console before (badge manifest; a merged set keeps its "
                 "name and IDs there): set new_set to the next set name")
    if forgotten := sorted(min(n) for n, files in appended if files & sticker_files and not n & set(INSTALLED)):
        sys.exit(f"the badge manifest has stickers of this plan in {forgotten}, which installed_sets lacks: add every "
                 "appended set (the last round's new_set too) and pass the last round's badges/ as --sets")
    known = [any(s in n for n, _ in appended) for s in INSTALLED]
    if late := [s for i, s in enumerate(INSTALLED) if True in known[:i] and not known[i]]:
        sys.exit(f"installed_sets {late} come after an appended set but are not in the badge manifest: a set is "
                 "installed only once append_badges.py --write put it on the console")
    if missing := [s for s in INSTALLED if s not in present]:
        sys.exit(f"installed_sets {missing} not in --sets {args.sets}: pass the last round's badges/")
    if unlisted := sorted(present - set(INSTALLED) - {DECORATION_SET}):
        sys.exit(f"--sets {args.sets} holds {unlisted}, which installed_sets lacks: add every set on the console "
                 "(the last round's new_set too)")
    if NEW_SET in INSTALLED or NEW_SET in present:
        sys.exit(f"new_set {NEW_SET!r} is installed already: set new_set to the next set name")


if "serien-ordner" in wanted:
    item_of = {i["title"]: i for f in folder_plan for i in f["items"]}
    folders_by_name = {f["name"]: f for f in folder_plan}
    names = ["System", "Apps"] + [FOLDER_NAMES.get(g["name"], g["name"]) for g in GROUPS]
    check_sets({f"{ascii_name(n)}.png" for n in names})
    if unknown := sorted(NEW_VERSION - set(names)):
        sys.exit(f"--new-version {unknown}: no Serien-Ordner folder of that name")
    entries, plan_folders, written = [], [], {}
    for s in INSTALLED:   # every installed set whole, so this round's badges/ is the next round's --sets
        (out_dir / "badges" / s).mkdir(parents=True, exist_ok=True)
        for p in sorted((args.sets / s).glob("*.png")):
            shutil.copyfile(p, out_dir / "badges" / s / p.name)

    def put(name, render, misfit=None):
        """-> the set the sticker belongs to. An installed sticker stays (a warning when the render or the group's
        games no longer match it); a new one, or one named by --new-version, is rendered into new_set. misfit: why
        the group's games cannot be rendered into a sticker; render() stops with it."""
        file = f"{ascii_name(name)}.png"   # ASCII: macOS writes accents decomposed to FAT
        held = [s for s in INSTALLED if (args.sets / s / file).exists()]
        if held and name not in NEW_VERSION:
            target = held[-1]   # the newest version
            why = misfit or (None if same_pixels(render(), args.sets / target / file) else "the new sticker differs")
            if why:
                print(f"warning: {name}: {why}; keeping the installed sticker of set {target!r} (--new-version "
                      f"{name!r} renders a new one into {NEW_SET!r})", file=sys.stderr)
        elif name in NEW_VERSION and not held:
            sys.exit(f"--new-version {name}: no installed sticker of that name")
        else:
            target = NEW_SET
            image = render()
            (out_dir / "badges" / target).mkdir(parents=True, exist_ok=True)
            image.save(out_dir / "badges" / target / file)
        written.setdefault(target, []).append(file)
        return target

    def sticker_png(name, target):
        return (out_dir / "badges" / target / f"{ascii_name(name)}.png").read_bytes()

    for name in ("System", "Apps"):   # the Ordner stickers, copied: the installed set holds them too
        source = out_dir / STICKER_FILES[name] if name in STICKER_FILES else picks[name]
        target = put(name, lambda source=source: Image.open(source))
        entries.append({"name": name, "png": sticker_png(name, target), "items": folders_by_name[name]["items"],
                        "by_rule": True, "set": target})
        plan_folders.append({"name": name, "decoration": name, "games": []}
                            | ({"decoration_set": target} if target != SERIEN_SET else {}))
    for g in GROUPS:
        name = FOLDER_NAMES.get(g["name"], g["name"])
        titles = [x["title"] for x in g["games"]]
        shown = STICKERS.get(g["name"], titles)
        misfit = None
        if len(shown) not in SPOTS or len(titles) > 4 and g["name"] not in STICKERS or not set(shown) <= set(titles):
            misfit = f"its games {shown} do not fit a sticker (stickers in plans-rules.json)"

        def render(shown=shown, misfit=misfit, group=g["name"]):
            if misfit:
                sys.exit(f"{group}: {misfit}")
            return sticker([item_of[t] for t in shown])

        target = put(name, render, misfit)
        entries.append({"name": name, "png": sticker_png(name, target), "items": [item_of[t] for t in titles],
                        "by_rule": False, "set": target})
        folder = {"name": name, "decoration": name, "games": g["games"]}
        if target != SERIEN_SET:
            folder["decoration_set"] = target
        plan_folders.append(folder)
    if len(set(map(ascii_name, names))) != len(names):
        sys.exit("Serien-Ordner folder names are not unique")
    for f in plan_folders:
        if len(f["name"].encode("utf-16-le")) > 0x20 or len(f["games"]) > 60:
            sys.exit(f'{f["name"]}: name over 16 characters or more than 60 games')
    if sorted(g["title"] for f in plan_folders for g in f["games"]) != sorted(system_of):
        sys.exit("Serien-Ordner does not hold every Serien game exactly once")
    new_dir = out_dir / "badges" / NEW_SET
    keep = set(written.get(NEW_SET, [])) | {f"{g['banner']}.png" for g in serien["groups"] if g.get("badge_set") == NEW_SET}
    if stale := sorted({p.name for p in new_dir.glob("*.png")} - keep):
        sys.exit(f"{new_dir} holds {stale}, which this run did not write and no plan uses: append_badges.py appends "
                 "the whole folder, so delete them and run again")
    layout4 = {"rows": serien["rows"], "shape": "folders", "decoration_set": SERIEN_SET, **LEAD,
               "folders": plan_folders,
               "destinations": DESTINATIONS}
    (out_dir / "serien-ordner.layout.json").write_text(json.dumps(layout4, ensure_ascii=False, indent=1) + "\n", "utf-8")
    (out_dir / "serien-ordner.html").write_text(preview(entries), "utf-8")
    print(f"serien-ordner.layout.json: {len(plan_folders)} folders, {len(system_of)} games")
    for target, files in written.items():
        print(f"{out_dir / 'badges' / target}: {len(files)} stickers" + (f" ({', '.join(files)})" if target == NEW_SET else ""))
