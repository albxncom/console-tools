"""Checks the four plans of a round before anything touches the console.

    python3 -I check_plans.py --data <round dir>

Reads layout.json, folders.layout.json, alle.layout.json and serien-ordner.layout.json, new-games.json (when it
exists) and serien-rules.json from <round dir>. Checks: every new game in all four plans, each under its own title;
HOME's 360 entries per list and 60 per folder (a game installed as two forwarders counts twice); all four plans hold
the same games; banner and sticker PNGs exist and have the badge sizes. Exit 1 on any failure.
"""
import argparse
import json
import sys
import unicodedata
from pathlib import Path

from PIL import Image

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--data", type=Path, required=True, metavar="DIR", help="the round's folder")
d = ap.parse_args().data
new_path = d / "new-games.json"
new = [g["title"] for g in json.loads(new_path.read_text("utf-8"))] if new_path.is_file() else []
rules = json.loads((d / "serien-rules.json").read_text("utf-8"))
two = set(rules["two_forwarders"])
plans = {n: json.loads((d / f"{n}.json").read_text("utf-8"))
         for n in ("layout", "folders.layout", "alle.layout", "serien-ordner.layout")}
fails = []


def check(ok, text):
    print(("ok   " if ok else "FAIL ") + text)
    if not ok:
        fails.append(text)


def games(plan):
    return [x["title"] for g in plan.get("groups", []) for x in g["games"]] + \
           [x["title"] for f in plan.get("folders", []) for x in f.get("games", [])]


def entries(titles):
    return sum(2 if t in two else 1 for t in titles)


base = sorted(games(plans["layout"]))
for name, plan in plans.items():
    titles = games(plan)
    check(len(titles) == len(set(titles)), f"{name}: every title once ({len(titles)} titles)")
    check(all(t in titles for t in new), f"{name}: holds the new games ({', '.join(new) or 'none'})")
    check(sorted(titles) == base, f"{name}: same games as the Serien plan")
    if plan.get("shape", "series") == "series":
        cells = plan["columns"] * plan["rows"]
        check(cells <= 360, f"{name}: {cells} cells incl. the Game Card column, at most 360")
        need = max(g["first_col"] + g["cols"] - 1 for g in plan["groups"])
        if card := plan.get("game_card_cell"):
            col = int(card[1:card.index("r")])
            check(not any(g["first_col"] <= col < g["first_col"] + g["cols"] for g in plan["groups"]),
                  f"{name}: Game Card at {card}, outside every group's columns")
        else:
            check(plan["game_card_column"] > need, f"{name}: groups end in column {need}, Game Card in "
                                                    f"{plan['game_card_column']}")
        for g in plan["groups"]:
            cols = 1 + -(-entries([x["title"] for x in g["games"]]) // plan["rows"])
            if cols != g["cols"]:
                check(False, f"{name}: {g['name']} needs {cols} columns, plan has {g['cols']}")
            png = d / g["banner_file"]
            if not png.exists() or Image.open(png).size != (64, 64 * plan["rows"]):
                check(False, f"{name}: banner {png} missing or not 64x{64 * plan['rows']}")
        check(True, f"{name}: group columns and banner PNGs")
    else:
        folders = plan["folders"]
        top = (entries(games(plan)) if plan["shape"] == "plain" else 0) + len(folders) + 1
        check(top <= 360, f"{name}: {top} entries on HOME (games, folders, Game Card), at most 360")
        lead = plan.get("lead_folders", [])
        check(set(lead) <= {f["name"] for f in folders}, f"{name}: lead_folders {lead} are folders of the plan")
        over = [(f["name"], entries([x["title"] for x in f.get("games", [])])) for f in folders]
        check(all(n <= 60 for _, n in over), f"{name}: largest folder {max(over, key=lambda x: x[1])}, at most 60")
        sets = ({plan.get("decoration_set")} | {f.get("decoration_set") for f in folders}) - {None}
        for f in folders:
            if f.get("decoration"):
                png = d / "badges" / f.get("decoration_set", plan["decoration_set"]) / f"{f['decoration']}.png"
                ascii_png = png.with_name(unicodedata.normalize("NFKD", png.name).encode("ascii", "ignore").decode())
                ok = any(p.exists() and Image.open(p).size == (64, 64) for p in (png, ascii_png))
                if not ok:
                    check(False, f"{name}: sticker for {f['name']} missing in {png.parent}")
        check(True, f"{name}: stickers present, sets {sorted(sets)}")
print("plans check:", "FAILED" if fails else "passed")
sys.exit(1 if fails else 0)
