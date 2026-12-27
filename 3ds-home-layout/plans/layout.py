"""HOME layout 1 "Serien": series and genre banners, games in columns of three. Writes the plan (layout.json) and
its Markdown list.

    python3 -I layout.py --data <round dir> --grouped <grouped.json>

<grouped.json> is the series grouping of the library as the last round left it (<last round>/grouped.json:
{"groups": {series: [[system, title], ...]}, "rest": [...]}). <round dir>/new-games.json (new_games.py), when it
exists, adds games to it, each into its "series" or, with "series" null, to the rest. Reads the rules from
<round dir>/serien-rules.json (keys below). Writes <round dir>/layout.json, layout.md and grouped.json (the grouping
with the new games, for the next round); banner_file paths are relative to <round dir>.

serien-rules.json:
- genre_keys: {genre group: [title substrings]}; every game outside a series must hit exactly one.
- single_to: {single-game series: genre group}; such a series joins the front of that group.
- order: [[block, [group, "*genre group", ...]], ...]; every group exactly once.
- banners: {group: [badge names]}, the first is the plan's banner, the rest variants; default [group].
- badge_set: the set of the banners; banner_sets: {badge name: set} for banners in another set (written as the
  group's "badge_set"); banner_dirs: {set: dir relative to <plan dir>} where each set's PNGs lie.
- two_forwarders: titles installed as two DS forwarders (two cells); removed: titles left out.
- free_columns: empty columns after column 1; first_column: column 1 (rows cells); folder_cells: {folder: cell}
  where a folder of first_column really sits ("c4r3": column 4, row 3), for apply.py's slot writer.
- lead_group: a group without games whose banner fills column 1 (every folder of first_column then needs its cell
  in folder_cells); its banner comes from banners like any group's. game_card_cell: the Game Card's cell instead of
  the column after the last group.
- theme: the theme the saved layout gets, as apply.py reads it ("none" is the white HOME Menu); without it the slot
  keeps its theme.
"""
import argparse
import json
import math
import sys
from pathlib import Path

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--data", type=Path, required=True, metavar="DIR", help="the round's folder")
ap.add_argument("--grouped", type=Path, required=True, help="grouped.json of the last round")
args = ap.parse_args()
out_dir = args.data
if args.grouped.resolve() == (out_dir / "grouped.json").resolve():
    sys.exit("--grouped is this round's own output: pass the last round's grouped.json")
rules = json.loads((out_dir / "serien-rules.json").read_text("utf-8"))
g = json.loads(args.grouped.read_text("utf-8"))
groups, rest = g["groups"], g["rest"]
new_path = out_dir / "new-games.json"
new_games = json.loads(new_path.read_text("utf-8")) if new_path.is_file() else []
for x in new_games:
    target = groups.setdefault(x["series"], []) if x["series"] else rest
    if [x["system"], x["title"]] in target:
        sys.exit(f'{x["title"]} is already in {x["series"] or "the rest"}')
    target.append([x["system"], x["title"]])
    target.sort(key=lambda r: (r[0], r[1].lower()))   # the library's order (library.py): system, then title
grouped = json.dumps(g, ensure_ascii=False, indent=1) + "\n"   # before single-game series leave for genre groups

genre = {k: [] for k in rules["genre_keys"]}
for y, t in rest:
    hits = [k for k, keys in rules["genre_keys"].items() if any(s in t for s in keys)]
    assert len(hits) == 1, (t, hits)
    genre[hits[0]].append([y, t])
for s, target in rules["single_to"].items():
    assert len(groups[s]) == 1, (s, groups[s])
    genre[target] = groups.pop(s) + genre.setdefault(target, [])
assert all(len(v) > 1 for v in groups.values()), [k for k, v in groups.items() if len(v) < 2]
used = {n.lstrip("*") for _, ns in rules["order"] for n in ns}
assert used == set(groups) | set(genre), used ^ (set(groups) | set(genre))

base_set, banner_sets, banner_dirs = rules["badge_set"], rules.get("banner_sets", {}), rules["banner_dirs"]


def banner_file(badge):
    rel = Path(banner_dirs[banner_sets.get(badge, base_set)]) / f"{badge}.png"
    if not (out_dir / rel).exists():
        sys.exit(f"banner {badge}: {out_dir / rel} missing")
    return str(rel)


two, removed, rows = set(rules["two_forwarders"]), set(rules["removed"]), 3
col = 2 + rules["free_columns"]
out_groups, md = [], []
if lead := rules.get("lead_group"):
    badges = rules["banners"].get(lead, [lead])
    grp = dict(name=lead, kind="lead", block="", first_col=1, cols=1, banner=badges[0], banner_variants=badges,
               banner_file=banner_file(badges[0]), games=[])
    if badges[0] in banner_sets:
        grp["badge_set"] = banner_sets[badges[0]]
    out_groups.append(grp)
    md.append(f"- **{lead}** (banner only), column 1, banner `{badges[0]}`"
              + (f", set `{grp['badge_set']}`" if "badge_set" in grp else ""))
for block, names in rules["order"]:
    md.append(f"\n## {block}\n")
    for n in names:
        kind = "genre" if n.startswith("*") else "series"
        n = n.lstrip("*")
        games = [(y, x) for y, x in (genre if kind == "genre" else groups)[n] if x not in removed]
        badges = rules["banners"].get(n, [n])
        cols = 1 + math.ceil((len(games) + sum(t in two for _, t in games)) / rows)
        grp = dict(name=n, kind=kind, block=block, first_col=col, cols=cols, banner=badges[0],
                   banner_variants=badges, banner_file=banner_file(badges[0]),
                   games=[dict(title=t, system=y) for y, t in games])
        if badges[0] in banner_sets:
            grp["badge_set"] = banner_sets[badges[0]]
        out_groups.append(grp)
        alt = f" (variants: {', '.join(f'`{b}`' for b in badges[1:])})" if len(badges) > 1 else ""
        where = f", set `{grp['badge_set']}`" if "badge_set" in grp else ""
        md.append(f"- **{n}**{' (genre)' if kind == 'genre' else ''}, {len(games)} games, columns {col} to "
                  f"{col + cols - 1}, banner `{badges[0]}`{where}{alt}")
        md += [f"  - {t}{' (DS)' if y == 'DS' else ''}{' (two forwarders, two cells)' if t in two else ''}"
               for y, t in games]
        col += cols
card_cell = rules.get("game_card_cell")
total = col - 1 if card_cell else col   # without its own cell the Game Card takes the column after the last group
card = {"game_card_cell": card_cell} if card_cell else {"game_card_column": total}
layout = dict(rows=rows, columns=total, cells=total * rows, max_entries=360, badge_set=base_set,
              first_column=rules["first_column"], **card, groups=out_groups)
if rules.get("folder_cells"):
    layout["folder_cells"] = rules["folder_cells"]
if "theme" in rules:
    layout["theme"] = rules["theme"]
if total * rows > layout["max_entries"]:
    sys.exit(f"{total * rows} cells, HOME keeps {layout['max_entries']}")
(out_dir / "layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=1) + "\n", "utf-8")
(out_dir / "grouped.json").write_text(grouped, "utf-8")
n_games = sum(len(x["games"]) for x in out_groups)
(out_dir / "layout.md").write_text(f"{n_games} games in {len(out_groups)} groups, {total} columns, {total * rows} "
                                   f"cells, Game Card in {card_cell or f'column {total}'}.\n" + "\n".join(md) + "\n", "utf-8")
print(f"{n_games} games, {len(out_groups)} groups, {total} columns, {total * rows} cells, card {card_cell or f'column {total}'}")
for x in out_groups:
    print(f"  {x['first_col']:>3} {x['name']} ({len(x['games'])}) {x['banner']} {x.get('badge_set', base_set)}")
