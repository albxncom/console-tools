"""Folder plan for layout 2 (folders by who can play) with the round's new games, without a new HOME cache dump.

    python3 -I folders_add.py --data <round dir> --previous <folders.json> --library <data.json>

<folders.json> is the last round's folder plan with the console's icons (this script's output then). The rules below
place the games of <round dir>/new-games.json (new_games.py: title, system, icon, genre_de, local, coop) into its
folders. <data.json> is the game library (3ds-game-library) with genre_de, local and coop per title;
<round dir>/folders-extra.json (copied from the last round) holds those values for planned games missing from the
library. <round dir>/layout.json (layout.py) gives every game its series and the order inside a folder. Before adding,
every planned game is placed again by the rules and must land in the folder it has, so the rules are the ones that
made the plan. The "Allein" folders are cut again on a letter boundary; their names must stay, since their stickers
carry them.
Writes <round dir>/folders.json, and adds the new games' genre_de, local and coop to <round dir>/folders-extra.json:
the library does not know them, and the next round copies that file.
"""
import argparse
import json
import sys
from pathlib import Path

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--data", type=Path, required=True, metavar="DIR", help="the round's folder")
ap.add_argument("--previous", type=Path, required=True, help="folders.json of the last round")
ap.add_argument("--library", type=Path, required=True, help="the game library's data.json")
args = ap.parse_args()
out_path = args.data / "folders.json"
if args.previous.resolve() == out_path.resolve():
    sys.exit("--previous is this round's own output: pass the last round's folders.json")
new_path, extra_path = args.data / "new-games.json", args.data / "folders-extra.json"
previous, library, extra, layout = (json.loads(Path(p).read_text("utf-8")) for p in
                                  (args.previous, args.library, extra_path, args.data / "layout.json"))
new_games = json.loads(new_path.read_text("utf-8")) if new_path.is_file() else []
data = {}
for g in library:
    data.setdefault(g["title"], g)
data.update({g["title"]: g for g in new_games})

# ---- the folder rules ----
RACE_PARTY = {"Rennspiel", "Party", "Sport", "Minispiele", "Solitaire/Rennen"}
PUZZLE = {"Puzzle", "Puzzle-Action", "Gehirnjogging", "Rhythmus", "Musik-Spielzeug", "Plattformer/Puzzle"}
DUEL = {"Fighting", "Ego-Shooter", "Action-Shooter", "Shooter", "Rail-Shooter", "Shmup", "Arcade", "Jump 'n' Run", "Action",
        "Action-Plattformer", "Run 'n' Gun", "Plattformer", "Flug-Action", "Horror-FPS"}
FOLDERS = [
    ("Rennen und Party", lambda t, g: g["genre_de"] in RACE_PARTY),
    ("Koop-Abenteuer", lambda t, g: not t.startswith("Pokémon") and g.get("coop") and g["genre_de"] not in PUZZLE),
    ("Action-Duelle", lambda t, g: g["genre_de"] in DUEL),
    ("Knobeln", lambda t, g: g["genre_de"] in PUZZLE),
    ("Pokémon", lambda t, g: t.startswith("Pokémon")),
    ("Taktik und Brett", lambda t, g: g["genre_de"].startswith("Taktik") or "strategie" in g["genre_de"].lower() or g["genre_de"] in {"Brettspiele", "Puzzle-RPG", "Tower Defense"}),
    ("Auch zu zweit", lambda t, g: True),
]


def folder_of(title):
    g = data.get(title) or extra.get(title)
    if g is None:
        sys.exit(f"{title}: not in the library nor in {extra_path}; add its genre_de, local and coop there")
    if (g.get("local") or 0) < 2:
        return None   # solo
    return next(name for name, rule in FOLDERS if rule(title, g))


order = [(grp["name"], x["title"]) for grp in layout["groups"] for x in grp["games"]]
series_of = {t: s for s, t in order}
rank = {t: i for i, (_, t) in enumerate(order)}
by_name = {f["name"]: f for f in previous}
items = {}
for f in previous:
    for i in f["items"]:
        if f["kind"] == "system":
            continue
        want = folder_of(i["title"])
        if (want or "solo") != (f["name"] if f["kind"] == "together" else "solo"):
            sys.exit(f'{i["title"]}: the rules give {want or "solo"}, the plan has {f["name"]}')
        items[i["title"]] = dict(i, series=series_of[i["title"]])
for g in new_games:
    if g["title"] in items:
        sys.exit(f'{g["title"]} is already in {args.previous}')
    items[g["title"]] = dict(title=g["title"], console=g["console"], system=g["system"], series=series_of[g["title"]],
                             tids=[], icon=g["icon"])
if set(items) != set(rank):
    sys.exit(f"folder and Serien plans differ: {sorted(set(items) ^ set(rank))}")

together = {f["name"]: [] for f in previous if f["kind"] == "together"}
solo = []
for title in sorted(items, key=rank.get):
    name = folder_of(title)
    (together[name] if name else solo).append(items[title])
solo.sort(key=lambda i: i["title"].casefold().removeprefix("the "))
first = lambda s: s["title"].casefold().removeprefix("the ")[0].upper()  # noqa: E731
cuts = [i for i in range(1, len(solo)) if first(solo[i]) != first(solo[i - 1])]
split = min(cuts, key=lambda i: abs(i - len(solo) / 2))
out = [dict(by_name[n], items=v) for n, v in together.items()]
for part in (solo[:split], solo[split:]):
    a, z = first(part[0]), first(part[-1])
    name = f"Allein {a if a.isalpha() else 'A'} bis {z}"
    if name not in by_name:
        sys.exit(f"the solo games now split into {name}: a new folder name needs a new sticker")
    out.append(dict(by_name[name], items=part))
out += [f for f in previous if f["kind"] == "system"]
if [f["name"] for f in out] != [f["name"] for f in previous]:
    sys.exit("folder order changed")
assert all(len(f["items"]) <= 60 for f in out), [(f["name"], len(f["items"])) for f in out]
out_path.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
extra.update({g["title"]: {k: g[k] for k in ("genre_de", "local", "coop")} for g in new_games})
extra_path.write_text("{\n" + ",\n".join(f" {json.dumps(t, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}"
                                         for t, v in extra.items()) + "\n}\n", "utf-8")
old = {i["title"]: f["name"] for f in previous for i in f["items"]}
for f in out:
    added = [i["title"] for i in f["items"] if i["title"] not in old]
    print(f"{f['name']:18} {len(f['items']):3}" + (f"  new: {', '.join(added)}" if added else ""))
