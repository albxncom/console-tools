"""Local preview page of a round: banner variants of the groups that gained games, the appended badge set, where
each new game sits in the four layouts, and layout 1 as a grid. Page copy in German.

    python3 -I make_preview.py --data <round dir> [--variants DIR]

Reads from <round dir> the four plans (layout.json, folders.layout.json, alle.layout.json,
serien-ordner.layout.json), the banner and sticker PNGs they name, folders.json (every game's HOME icon),
new-games.json, serien-rules.json, and plans-rules.json for new_set, the set this round appends (badges/<new_set>/;
the plans may use any number of earlier appended sets besides). --variants holds self-made banner variants that are
in no installed set (default <round dir>/variants; a missing one is named, not shown). Writes <round dir>/preview.html.
"""
import argparse
import base64
import html
import json
from pathlib import Path

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--data", type=Path, required=True, metavar="DIR", help="the round's folder")
ap.add_argument("--variants", type=Path, help="self-made banner variants (default <round dir>/variants)")
args = ap.parse_args()
d = args.data
variants_dir, out = args.variants or d / "variants", d / "preview.html"
folder_plan = json.loads((d / "folders.json").read_text("utf-8"))
new_path = d / "new-games.json"
new_games = json.loads(new_path.read_text("utf-8")) if new_path.is_file() else []
rules = json.loads((d / "serien-rules.json").read_text("utf-8"))
new_set = json.loads((d / "plans-rules.json").read_text("utf-8"))["new_set"]
serien = json.loads((d / "layout.json").read_text("utf-8"))
folders = json.loads((d / "folders.layout.json").read_text("utf-8"))
alle = json.loads((d / "alle.layout.json").read_text("utf-8"))
ordner = json.loads((d / "serien-ordner.layout.json").read_text("utf-8"))
icon = {i["title"]: i["icon"] for f in folder_plan for i in f["items"]}
new = [g["title"] for g in new_games]
two = set(rules["two_forwarders"])
rows = serien["rows"]
esc = html.escape


def uri(path):
    return "data:image/png;base64," + base64.b64encode(Path(path).read_bytes()).decode()


def cell(col, row):
    return f"Spalte {col}, Reihe {row}"


# where each new game sits
where = {t: {} for t in new}
for g in serien["groups"]:
    i = 0
    for x in g["games"]:
        if x["title"] in where:
            where[x["title"]]["1 Serien"] = f'{cell(g["first_col"] + 1 + i // rows, i % rows + 1)}, Gruppe {g["name"]}'
        i += 2 if x["title"] in two else 1
i = len(alle["lead_folders"]) + 1 if alle.get("lead_folders") else 0   # the lead folders and the Game Card
for g in alle["groups"]:
    for x in g["games"]:
        if x["title"] in where:
            where[x["title"]]["3 Alle"] = f"{cell(i // rows + 1, i % rows + 1)}, Gruppe {g['name']}"
        i += 2 if x["title"] in two else 1
for key, plan in (("2 Ordner", folders), ("4 Serien-Ordner", ordner)):
    for f in plan["folders"]:
        titles = [x["title"] for x in f.get("games", [])]
        for t in titles:
            if t in where:
                set_name = f.get("decoration_set", plan["decoration_set"])
                where[t][key] = f'Ordner "{f["name"]}", Platz {titles.index(t) + 1} von {len(titles)} (Sticker aus Set {set_name})'

# banner variants of the groups that gained games
base_set = rules["badge_set"]
cards = []
for g in serien["groups"]:
    if len(g["banner_variants"]) < 2 or not any(x["title"] in where for x in g["games"]):
        continue
    for b in g["banner_variants"]:
        in_set = rules.get("banner_sets", {}).get(b, base_set)
        path = d / rules["banner_dirs"][base_set] / f"{b}.png" if in_set == base_set else variants_dir / f"{b}.png"
        picked = b == g["banner"]
        origin = (f"schon im Set {base_set} auf der Konsole: kein neuer Badge nötig" if in_set == base_set
                  else f"selbst gemacht, käme ins Set {in_set}")
        image = (f'<img class="banner" src="{uri(path)}" alt="{esc(b)}">' if path.is_file()
                 else f'<p>{esc(str(path))} fehlt</p>')
        cards.append(f'<figure class="{"pick" if picked else ""}">{image}'
                     f'<figcaption><b>{esc(g["name"])}: {esc(b)}</b>{" &middot; gewählt" if picked else ""}<br>'
                     f'{esc(origin)}</figcaption></figure>')

# the set this round appends
badges = sorted((d / "badges" / new_set).glob("*.png"))
set_cards = "".join(f'<figure><img class="sticker" src="{uri(p)}" alt="{esc(p.stem)}"><figcaption>{esc(p.name)}'
                    f'</figcaption></figure>' for p in badges)

# placement table
heads = ["1 Serien", "2 Ordner", "3 Alle", "4 Serien-Ordner"]
table = "".join(f'<tr><th><img class="ic" src="data:image/png;base64,{icon[t]}" alt=""> {esc(t)}</th>'
                + "".join(f"<td>{esc(where[t].get(h, 'fehlt'))}</td>" for h in heads) + "</tr>" for t in new)

# layout 1 grid
grid = {}
for r, c in enumerate(serien["first_column"]):
    if c["type"] == "folder":
        grid[(1, r + 1)] = ("folder", c["name"])
moved = serien.get("folder_cells", {})
for name, at in moved.items():
    grid = {k: v for k, v in grid.items() if v != ("folder", name)}
    col, row = int(at[1:at.index("r")]), int(at[at.index("r") + 1:])
    grid[(col, row)] = ("folder", name)
for g in serien["groups"]:
    grid[(g["first_col"], 1)] = ("banner", g)
    i = 0
    for x in g["games"]:
        for _ in range(2 if x["title"] in two else 1):
            grid[(g["first_col"] + 1 + i // rows, i % rows + 1)] = ("game", x["title"])
            i += 1
card = serien.get("game_card_cell")   # "c2r3", else the first cell of game_card_column
grid[(int(card[1:card.index("r")]), int(card[card.index("r") + 1:])) if card else (serien["game_card_column"], 1)] = \
    ("card", "Spielmodul")
cols = []
for c in range(1, serien["columns"] + 1):
    if grid.get((c, 1), ("",))[0] == "banner":
        g = grid[(c, 1)][1]
        cols.append(f'<div class="col"><img class="tile-banner" src="{uri(d / g["banner_file"])}" '
                    f'title="{esc(g["name"])}: {esc(g["banner"])}" alt="{esc(g["banner"])}"><span class="cn">{c}</span></div>')
        continue
    cells_html = []
    for r in range(1, rows + 1):
        kind, val = grid.get((c, r), ("empty", ""))
        if kind == "game":
            cells_html.append(f'<img class="tile{" new" if val in new else ""}" src="data:image/png;base64,{icon[val]}" '
                              f'title="{esc(val)}" alt="{esc(val)}">')
        elif kind in ("folder", "card"):
            cells_html.append(f'<div class="tile label">{esc(val)}</div>')
        else:
            cells_html.append('<div class="tile"></div>')
    cols.append(f'<div class="col">{"".join(cells_html)}<span class="cn">{c}</span></div>')

page = f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Neue Spiele</title>
<style>
:root {{ --bg: #f4f3ef; --card: #fff; --ink: #1d1d1b; --muted: #6b6a64; --line: #dddbd3; --accent: #b4441c; --hl: #f5b301; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #17171a; --card: #222226; --ink: #ecebe6; --muted: #a09f99; --line: #34343a; --accent: #f08a5d; }} }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--ink); font: 15px/1.45 system-ui, sans-serif; }}
main {{ max-width: 1100px; margin: 0 auto; padding: 24px 16px 48px; }}
h1 {{ margin: 0 0 4px; font-size: 1.6rem; }} h2 {{ margin: 32px 0 8px; font-size: 1.2rem; }}
p {{ color: var(--muted); max-width: 75ch; }}
.row {{ display: flex; gap: 16px; flex-wrap: wrap; }}
figure {{ margin: 0; background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 12px; width: 240px; }}
figure.pick {{ border: 2px solid var(--accent); }}
figcaption {{ font-size: .85rem; color: var(--muted); margin-top: 8px; }}
figcaption b {{ color: var(--ink); }}
.banner {{ width: 128px; height: 384px; image-rendering: pixelated; display: block; margin: 0 auto; background: #8f9aa3; border-radius: 8px; }}
.sticker {{ width: 128px; height: 128px; image-rendering: pixelated; display: block; background: #8f9aa3; border-radius: 8px; padding: 8px; }}
table {{ border-collapse: collapse; width: 100%; background: var(--card); border: 1px solid var(--line); border-radius: 12px; overflow: hidden; font-size: .9rem; }}
th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }}
thead th {{ color: var(--muted); font-weight: 600; }}
.ic {{ width: 24px; height: 24px; image-rendering: pixelated; vertical-align: middle; }}
.scroll {{ overflow-x: auto; background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 12px; }}
.grid {{ display: flex; gap: 4px; width: max-content; }}
.col {{ display: flex; flex-direction: column; gap: 4px; align-items: center; }}
.tile {{ width: 48px; height: 48px; border-radius: 8px; background: rgba(127,127,127,.12); image-rendering: pixelated; }}
.tile.new {{ outline: 3px solid var(--hl); outline-offset: -1px; }}
.tile.label {{ display: grid; place-items: center; font-size: .6rem; text-align: center; background: rgba(127,127,127,.3); }}
.tile-banner {{ width: 48px; height: 152px; image-rendering: pixelated; }}
.cn {{ font-size: .65rem; color: var(--muted); }}
</style></head><body><main>
<h1>Neue Spiele</h1>
<p>{esc(", ".join(new)) or "Keine neuen Spiele"}: wo sie in allen vier Ansichten landen.</p>
<h2>Banner-Varianten (Ansicht 1)</h2>
<p>Für jede Gruppe mit neuen Spielen und mehreren Bannern; die gewählte Variante ist umrandet.</p>
<div class="row">{''.join(cards) or '<p>keine</p>'}</div>
<h2>Neues Badge-Set "{esc(new_set)}"</h2>
<p>Wird hinter den bestehenden Sets angehaengt; die bestehenden Badges bleiben Byte für Byte gleich. Inhalt mit der gewählten Variante:</p>
<div class="row">{set_cards or '<p>leer: nichts anzuhängen</p>'}</div>
<h2>Wo die neuen Spiele landen</h2>
<table><thead><tr><th>Spiel</th>{''.join(f'<th>{esc(h)}</th>' for h in heads)}</tr></thead><tbody>{table}</tbody></table>
<h2>Ansicht 1 "Serien" als Raster</h2>
<p>{serien["columns"]} Spalten, {serien["columns"] * rows} Felder von 360. Neue Spiele gelb umrandet. System und Apps wie von Hand verschoben ({', '.join(f'{esc(k)} {esc(v)}' for k, v in moved.items())}). Nach rechts scrollen.</p>
<div class="scroll"><div class="grid">{''.join(cols)}</div></div>
</main></body></html>
"""
out.write_text(page, "utf-8")
print(out)
