#!/usr/bin/env python3
"""Apply a planned HOME Menu layout (layout.json) to a 3DS SD card through 3DSort's core.

    python3 -I apply.py --sd <SD root> --layout <layout.json> [--overrides <overrides.json>] [--write]
    python3 -I apply.py --sd <SD root or FTP mirror> --keys <folder> --slot N --layout <layout.json> [--write]

The first form changes the live layout (SD extdata plus a GodMode9 inject for the NAND part). The second writes
the plan into saved layout N (MngFile.dat in SD extdata 0000165c) and touches neither the live layout nor the
NAND; HOME takes it over when that layout is loaded on the console.
Without --write it only reads the card and reports. See README.md for the console-side steps.
"""
import argparse
import base64
import copy
import difflib
import hashlib
import io
import itertools
import json
import math
import os
import re
import shutil
import struct
import sys
import time
import types
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "vendor" / "3dsort"))
sys.path.insert(0, str(HERE))   # python3 -I leaves the script's folder off the path

import slots  # noqa: E402  (the saved layouts in MngFile.dat)

import app as threedsort  # noqa: E402  (3DSort's app.py: Api, write pipeline, GM9 scripts)
from core import layout as grid  # noqa: E402
from core import titledates  # noqa: E402
from core.badges import Badges  # noqa: E402
from core.icons import cache_index, smdh_entry  # noqa: E402
from core.savedata import SaveData  # noqa: E402
from core.sdcard import Save3ds, find_consoles, id0_from_movable  # noqa: E402
from core.store import Backups  # noqa: E402

REGION = "EUR"
EXTDATA_ID = "0000000000000098"
BADGE_EXTDATA_ID = "00000000000014d1"
SLOTS_EXTDATA_ID = "000000000000165c"   # the saved layouts, MngFile.dat
SAVE3DS = HERE / "bin" / "save3ds_fuse"
SAVE3DS_SHA256 = "f386b6899e3842254302d2602bb4e8a656b279c55570f573e7463046efd13fb4"
ENV_FILE = HERE.parent / ".env"   # the repo's .env, gitignored; .env.example lists the keys
HOME = "HOME"
TWL_GAME = 0x00048004            # DSiWare and NDS forwarders on the NAND
GAME_HIGHS = (0x00040000, 0x00040002, TWL_GAME)
DESTINATIONS = ("System", "Apps", "Unplanned")
DEFAULT_BADGE_SET = "Serien"
DEFAULT_DECORATION_SET = "Ordner"
# series: column 1 folders, banner-led groups (layout 1). folders: every title in a folder,
# folders from cell 1, Game Card after them (layout 2). plain: the groups' games without
# banners from cell 1, then the Game Card, then the folders (layout 3). In both, lead_folders
# puts the Game Card into cell 1 and the folders it names right after it.
SHAPES = ("series", "folders", "plain")


class ApplyError(Exception):
    pass


# ---- console titles -----------------------------------------------------------
@dataclass
class Title:
    key: tuple       # ("g", slot) in SaveData.dat (SD) or ("n", slot) in Launcher.dat (NAND)
    tid: int
    kind: str        # "3DS" (SMDH), "DS" (NDS banner) or "" (no cache entry)
    name: str
    strong: frozenset   # normalized full names, every language
    weak: frozenset     # partial names: first line of a three-line DS banner, the ROM's internal name
    folder: int
    pos: int

    @property
    def loc(self):
        return "SD" if self.key[0] == "g" else "NAND"

    @property
    def hex(self):
        return f"{self.tid:016x}"

    @property
    def gamecode(self):
        if self.tid >> 32 != TWL_GAME:
            return None
        return (self.tid & 0xFFFFFFFF).to_bytes(4, "big").decode("latin-1")

    def label(self):
        return f'"{self.name}" {self.hex} {self.loc}'


def norm(text):
    text = unicodedata.normalize("NFKD", re.sub("[™®©]", "", text))
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = re.sub("['’‘`´]", "", text).replace("&", " and ")
    words = re.sub("[^0-9a-z]+", " ", text).split()
    return " ".join(words[1:] if words[:1] == ["the"] else words)


def compact(text):
    return norm(text).replace(" ", "")


def _utf16(raw):
    text = raw.decode("utf-16-le", "replace").split("\0", 1)[0]
    return "" if "\uffff" in text else text   # unused banner languages are left as 0xFF


def entry_names(entry):
    """(kind, strong names, weak names, English display name) of one CacheD.dat entry.
    3DSort only keeps the first banner line of a DS title, which drops subtitles
    ("Mario & Luigi:" for two different games), so the names are decoded again here."""
    if entry[:4] == b"SMDH":
        names = []
        for lang in range(16):
            base = 0x8 + lang * 0x200
            names += [_utf16(entry[base:base + 0x80]).strip(),
                      " ".join(_utf16(entry[base + 0x80:base + 0x180]).split())]
        return "3DS", names, [], names[2] or next((n for n in names if n), "")
    banner = entry[0x378:]
    if len(banner) < 0x840:
        return "", [], [], ""
    langs = {1: 6, 2: 7, 3: 8, 0x103: 8}.get(struct.unpack_from("<H", banner)[0])
    if not langs:
        return "", [], [], ""
    strong, weak, display = [], [], ""
    for lang in range(langs):
        text = _utf16(banner[0x240 + lang * 0x100:0x340 + lang * 0x100])
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        if not lines:
            continue
        title = " ".join(lines[:-1]) if len(lines) == 3 else lines[0]
        strong += [title, " ".join(lines)]
        if len(lines) == 3:
            weak.append(lines[0])
        if lang == 1:
            display = title
    weak.append(entry[:12].decode("latin-1").strip("\0 "))   # the ROM's short internal name
    return "DS", strong, weak, display or next((n for n in strong if n), "")


def read_titles(api):
    st = api.staging.state
    user = api.workdir / "extract" / "user"
    cached = (user / "CacheD.dat").read_bytes()
    index = cache_index((user / "Cache.dat").read_bytes())
    titles = []
    for kind, tids, folders, positions in (("g", st["tids"], st["folders"], st["game_pos"]),
                                           ("n", st["nand_tids"], st["nand_folder"], st["nand_pos"])):
        for slot, tid in tids.items():
            fmt, strong, weak, display = (entry_names(smdh_entry(cached, index[tid])) if tid in index
                                          else ("", [], [], ""))
            titles.append(Title((kind, slot), tid, fmt, display or f"{tid:016x}",
                                frozenset(compact(n) for n in strong) - {""},
                                frozenset(compact(n) for n in weak) - {""}, folders[slot], positions[slot]))
    return titles


# ---- plan and overrides -------------------------------------------------------
def plan_items(plan):
    """(group or folder name, plan game) in plan order."""
    return ([(g["name"], item) for g in plan.get("groups", []) for item in g["games"]]
            + [(f["name"], item) for f in plan.get("folders", []) if plan["shape"] != "series"
               for item in f.get("games", [])])


def plan_folder_names(plan):
    if plan["shape"] == "series":
        return [c["name"] for c in plan["first_column"] if c["type"] == "folder"]
    return [f["name"] for f in plan["folders"]]


def column_1_free(plan):
    """A series plan may start a group in column 1 once folder_cells has moved every folder of first_column."""
    moved = plan.get("folder_cells", {})
    return isinstance(moved, dict) and all(c.get("type") != "folder" or c.get("name") in moved
                                           for c in plan.get("first_column", []))


def load_plan(path):
    plan = json.loads(Path(path).read_text("utf-8"))
    problems = []
    rows = plan.get("rows")
    if type(rows) is not int or not 1 <= rows <= 6:
        raise ApplyError("layout.json: rows must be 1 to 6.")
    shape = plan.setdefault("shape", "series")
    if shape not in SHAPES:
        raise ApplyError(f"layout.json: shape must be one of {', '.join(SHAPES)}.")
    if shape == "series":
        first = plan.get("first_column", [])
        if len(first) != rows or any(c.get("type") not in ("folder", "empty") for c in first):
            problems.append(f"first_column must list {rows} cells of type folder or empty.")
        folders = [c["name"] for c in first if c.get("type") == "folder"]
        moved = plan.get("folder_cells", {})
        if not isinstance(moved, dict) or set(moved) - set(folders):
            problems.append("folder_cells must map folders of first_column to cells.")
        else:
            taken = [cell_pos(text, rows) for text in moved.values()]
            taken += [r for r, c in enumerate(first) if c.get("type") == "folder" and c.get("name") not in moved]
            if None in taken or len(set(taken)) != len(taken):
                problems.append(f'folder_cells needs one free cell per folder, written "c<column>r<row>" with '
                                f"rows 1 to {rows}.")
        if "game_card_cell" in plan and cell_pos(plan["game_card_cell"], rows) is None:
            problems.append(f'game_card_cell must be one cell, written "c<column>r<row>" with rows 1 to {rows}.')
    else:
        if not isinstance(plan.get("folders"), list) or not all(isinstance(f, dict) for f in plan["folders"]):
            raise ApplyError(f"layout.json: a {shape} plan needs a list of folders.")
        if "first_column" in plan or (shape == "folders" and plan.get("groups")):
            problems.append(f"A {shape} plan has no first_column" + (" and no groups." if shape == "folders" else "."))
        folders = [f.get("name", "") for f in plan.get("folders", [])]
        for name in folders:
            if not name or len(name.encode("utf-16-le")) > 0x20:
                problems.append(f'Folder name "{name}" must be 1 to 16 characters (UTF-16 units).')
        if len({norm(n) for n in folders}) != len(folders):
            problems.append("Folder names must differ (after normalization).")
        lead = plan.get("lead_folders", [])
        if not isinstance(lead, list) or len(set(lead)) != len(lead) or set(lead) - set(folders):
            problems.append("lead_folders must list folders of the plan, each once.")
    if "theme" in plan:
        try:
            slots.theme_entry(plan["theme"])
        except ValueError as exc:
            problems.append(str(exc))
    if sorted(folders) != sorted(set(folders)) or not {"System", "Apps"} <= set(folders):
        problems.append(("first_column" if shape == "series" else "folders")
                        + " must hold the folders System and Apps, each once.")
    seen_groups, last = set(), 0 if shape == "series" and column_1_free(plan) else 1
    for g in plan.get("groups", []):
        if g["name"] in seen_groups:
            problems.append(f'Group "{g["name"]}" appears twice.')
        seen_groups.add(g["name"])
        if shape == "series":
            if g["first_col"] <= last:
                problems.append(f'Group "{g["name"]}" must start right of column {last}.')
            last = g["first_col"]
    seen_titles = set()
    for _, item in plan_items(plan):
        if item["system"] not in ("3DS", "DS"):
            problems.append(f'"{item["title"]}": system must be 3DS or DS.')
        if item["title"] in seen_titles:
            problems.append(f'"{item["title"]}" appears twice in the plan.')
        seen_titles.add(item["title"])
    return plan, problems


def load_overrides(path, plan):
    """overrides.json plus the plan's own `destinations` (the file wins on the same key)."""
    data = {} if path is None else json.loads(Path(path).read_text("utf-8"))
    problems = []
    unknown = set(data) - {"titles", "destinations"}
    if unknown:
        problems.append(f"overrides: unknown keys {sorted(unknown)} (use titles and destinations).")
    titles = data.get("titles", {})
    planned = {item["title"] for _, item in plan_items(plan)}
    for title, tids in titles.items():
        if title not in planned:
            problems.append(f'overrides.titles: "{title}" is not a title in the plan.')
        if not isinstance(tids, list) or any(not re.fullmatch("[0-9a-fA-F]{16}", str(t)) for t in tids):
            problems.append(f'overrides.titles: "{title}" needs a list of 16-digit hex title IDs.')
    # Unplanned stays on HOME after the games; a folders plan has no such place.
    allowed = [d for d in DESTINATIONS if plan["shape"] != "folders" or d != "Unplanned"]
    allowed += [n for n in plan_folder_names(plan) if n not in allowed]
    destinations = {}
    for source, entries in (("layout.json destinations", plan.get("destinations", {})),
                            ("overrides.destinations", data.get("destinations", {}))):
        for key, dest in entries.items():
            if dest not in allowed:
                problems.append(f'{source}: "{key}" -> "{dest}" (use {", ".join(allowed)}).')
            destinations[key] = dest
    return {"titles": titles, "destinations": destinations}, problems


# ---- matching -----------------------------------------------------------------
def suggest(plan_title, pool):
    target = compact(plan_title)

    def score(t):
        return max((difflib.SequenceMatcher(None, target, v).ratio() for v in t.strong | t.weak), default=0.0)
    scored = sorted(((score(t), t) for t in pool), key=lambda s: -s[0])
    return [{"name": t.name, "tid": t.hex, "loc": t.loc, "score": round(s, 2)} for s, t in scored[:3] if s >= 0.45]


def match(plan, titles, overrides):
    """-> (slots per plan title, how each was matched, fixed destinations, claimed tids,
    not found, ambiguous, override problems). Nothing here picks between candidates."""
    by_hex = {t.hex: t for t in titles}
    problems, ambiguous, not_found = [], [], []
    claimed = {}                                  # tid -> who claimed it
    fixed = {}                                    # tid -> (destination, reason)
    for key, dest in overrides["destinations"].items():
        hits = ([by_hex[key.lower()]] if key.lower() in by_hex
                else [t for t in titles if compact(t.name) == compact(key)])
        if len(hits) != 1:
            problems.append(f'overrides.destinations: "{key}" matches {len(hits)} console titles'
                            + (" (use the title ID)." if hits else "."))
        elif hits[0].tid in claimed:
            problems.append(f'overrides.destinations: "{key}" is listed twice.')
        else:
            fixed[hits[0].tid] = (dest, "override")
            claimed[hits[0].tid] = f"destination {dest}"
    items = plan_items(plan)
    system_of = {item["title"]: item["system"] for _, item in items}
    slots, how = {}, {}
    for title in system_of:
        if title not in overrides["titles"]:
            continue
        found = []
        for tid in overrides["titles"][title]:
            t = by_hex.get(str(tid).lower())
            if t is None:
                problems.append(f'overrides.titles: {tid} for "{title}" is not on the console.')
            elif t.tid in claimed:
                problems.append(f'overrides.titles: {tid} for "{title}" is already used by {claimed[t.tid]}.')
            else:
                claimed[t.tid] = f'"{title}"'
                found.append(t)
        slots[title], how[title] = found, "override" if found else "override: not installed"
    # Full names first; the cut-off first banner line only for what is still open,
    # so "Pokémon Ranger" does not also claim "Pokémon Ranger / Guardian Signs".
    blocked = set()
    for names in ("strong", "weak"):
        hits_of = {}
        for title, system in system_of.items():
            if title in slots or title in blocked:
                continue
            want = compact(title)
            hits_of[title] = [t for t in titles if t.kind == system and t.tid not in claimed
                              and want in getattr(t, names)]
        owners = {}
        for title, hits in hits_of.items():
            for t in hits:
                owners.setdefault(t.tid, []).append(title)
        for title, hits in hits_of.items():
            shared = [t for t in hits if len(owners[t.tid]) > 1]
            if shared:
                others = sorted({o for t in shared for o in owners[t.tid]} - {title})
                ambiguous.append({"title": title, "reason": f"same console title as {', '.join(others)}",
                                  "candidates": [t.label() for t in hits]})
                blocked.add(title)
            elif len(hits) > 1 and not (system_of[title] == "DS" and len({t.gamecode[:3] for t in hits}) == 1):
                ambiguous.append({"title": title, "reason": f"{len(hits)} console titles have this name",
                                  "candidates": [t.label() for t in hits]})
                blocked.add(title)
            elif hits:
                slots[title] = sorted(hits, key=lambda t: t.tid)
                how[title] = "name" if names == "strong" else "first banner line"
                if len(hits) > 1:
                    how[title] += f" ({len(hits)} forwarders, gamecode {hits[0].gamecode[:3]})"
                for t in hits:
                    claimed[t.tid] = f'"{title}"'
    # A second forwarder of the same game (another region) often carries another
    # language's name; the first three gamecode letters identify the game itself.
    prefixes = {}
    for title, hits in slots.items():
        for t in hits:
            if t.gamecode:
                prefixes.setdefault(t.gamecode[:3], set()).add(title)
    for t in sorted(titles, key=lambda t: t.tid):
        if t.tid in claimed or not t.gamecode or t.gamecode[:3] not in prefixes:
            continue
        owners_ = prefixes[t.gamecode[:3]]
        if len(owners_) > 1:
            ambiguous.append({"title": t.name, "reason": f"gamecode {t.gamecode} fits {', '.join(sorted(owners_))}",
                              "candidates": [t.label()]})
            continue
        title = next(iter(owners_))
        slots[title].append(t)
        how[title] += f", + {t.hex} by gamecode {t.gamecode[:3]}"
        claimed[t.tid] = f'"{title}"'
    for group, item in items:
        title = item["title"]
        if title in slots or title in blocked:
            continue
        pool = [t for t in titles if t.kind == item["system"] and t.tid not in claimed]
        not_found.append({"title": title, "system": item["system"], "group": group,
                          "suggestions": suggest(title, pool)})
    return slots, how, fixed, claimed, not_found, ambiguous, problems


def default_destination(t):
    high = t.tid >> 32
    if t.loc == "NAND" and high != TWL_GAME:
        return "System", "system title on the NAND"
    if high not in GAME_HIGHS:
        return "System", f"title ID high {high:08x}"
    if titledates.release_date(t.tid):
        return "Unplanned", "listed in 3DSort's release-date table"
    return "Apps", "no release date (homebrew or app)"


# ---- badges -------------------------------------------------------------------
def _premultiplied(img):
    raw = img.convert("RGBA").tobytes()
    return [raw[i + c] * raw[i + 3] // 255 if c < 3 else raw[i + 3] for i in range(0, len(raw), 4) for c in range(4)]


def tile_order(api, tiles, png, rows):
    """Order of the banner's tiles top to bottom, checked against the source PNG.
    -> (tiles, note); a note starting with "unverified" means the order is unknown."""
    from PIL import Image
    if png is None or not png.is_file():
        return tiles, "unverified (no banner_file to compare the tiles with)"
    source = Image.open(png)
    if source.size != (64, 64 * rows):
        return tiles, f"unverified: {png.name} is {source.size[0]}x{source.size[1]}, expected 64x{64 * rows}"
    parts = [_premultiplied(source.crop((0, 64 * r, 64, 64 * (r + 1)))) for r in range(rows)]
    images = api.get_badge_images([b["id"] for b in tiles])
    cost = []
    for b in tiles:
        tile = _premultiplied(Image.open(io.BytesIO(base64.b64decode(images[b["id"]]))))
        cost.append([sum(abs(x - y) for x, y in zip(tile, part)) / len(part) for part in parts])
    best = min(itertools.permutations(range(rows)), key=lambda p: sum(cost[i][p[i]] for i in range(rows)))
    worst_fit = max(cost[i][best[i]] for i in range(rows))
    clear = all(cost[i][best[i]] * 2 + 2 < min(c for j, c in enumerate(cost[i]) if j != best[i])
                for i in range(rows)) if rows > 1 else True
    if worst_fit > 24:
        return tiles, f"unverified: the badge images do not look like {png.name}"
    if not clear:
        return tiles, f"unverified: the tiles of {png.name} are too alike to tell apart"
    ordered = [tiles[i] for i in sorted(range(rows), key=lambda i: best[i])]
    return ordered, "verified" if ordered == tiles else "verified, reordered against install order"


def resolve_banners(api, state, plan, layout_dir, set_name, blocking, warnings):
    """-> {group name: [catalog id per row, top first]}"""
    info = state["badges"]
    rows = plan["rows"]
    if info["error"]:
        blocking.append(f"Badge collection is not editable: {info['error']}")
        return {}
    if not info["catalog"]:
        blocking.append(f'No badge collection on the card. Install the set "{set_name}" in Anemone3DS first.')
        return {}
    by_set = {}
    for b in info["catalog"]:
        by_set.setdefault(b["setName"], {}).setdefault(b["name"], []).append(b)
    missing = sorted({g.get("badge_set", set_name) for g in plan["groups"]} - set(by_set))
    for name in missing:
        blocking.append(f'Badge set "{name}" not found (sets on the card: {", ".join(sorted(by_set))}).')
    out = {}
    for g in plan["groups"]:
        own_set = g.get("badge_set", set_name)   # a group may name its own set; the plan's set is the default
        if own_set in missing:
            continue
        tiles = sorted(by_set[own_set].get(g["banner"], []), key=lambda b: b["index"])
        if not tiles:
            blocking.append(f'Banner "{g["banner"]}" for {g["name"]} is not in badge set "{own_set}".')
            continue
        if len(tiles) != rows or any(b["sub"] for b in tiles):
            blocking.append(f'Banner "{g["banner"]}" has {len(tiles)} badge(s), expected {rows} single 64x64 tiles '
                            "(one 64x192 PNG installed by Anemone3DS).")
            continue
        png = g.get("banner_file")
        png = None if not png else (Path(png) if Path(png).is_absolute() else layout_dir / png)
        ordered, note = tile_order(api, tiles, png, rows)
        g["_tile_note"] = note
        if note.startswith("unverified"):
            blocking.append(f'Banner "{g["banner"]}": tile order {note}. Point banner_file at the PNG that was '
                            "installed.")
            continue
        out[g["name"]] = [b["id"] for b in ordered]
    return out


# ---- proposal -----------------------------------------------------------------
def at(pos, rows):
    return f"c{pos // rows + 1}r{pos % rows + 1}"


def where(container, pos, rows):
    if pos < 0:
        return "nowhere"   # a title the saved layout does not hold yet
    return at(pos, rows) if container == HOME else f"{container} #{pos + 1}"


def cell_pos(text, rows):
    """"c4r3" -> the HOME position of column 4, row 3; None when the text is no cell of this grid."""
    m = re.fullmatch(r"c([1-9][0-9]*)r([1-9])", str(text))
    if not m or int(m[2]) > rows:
        return None
    return (int(m[1]) - 1) * rows + int(m[2]) - 1


def resolve_decorations(state, plan, set_name, skip, blocking, warnings):
    """-> {folder name: catalog id of its icon badge}; badge names match after norm(), because
    macOS writes "é" decomposed to FAT and Anemone3DS copies the file name into the badge."""
    folders = plan["first_column"] if plan["shape"] == "series" else plan.get("folders", [])
    wanted = {f["name"]: (f["decoration"], f.get("decoration_set", set_name)) for f in folders
              if f.get("decoration")}   # a folder may name its own set
    if not wanted:
        return {}
    if skip:
        warnings.append(f"--no-decorations: the icons of {len(wanted)} planned folder(s) stay as they are.")
        return {}
    info = state["badges"]
    if info["error"]:
        blocking.append(f"Badge collection is not editable: {info['error']}")
        return {}
    out = {}
    for folder, (badge, own_set) in wanted.items():
        hits = [b for b in info["catalog"] if b["setName"] == own_set and norm(b["name"]) == norm(badge)]
        if len(hits) != 1 or hits[0]["sub"]:
            blocking.append(f'Folder icon "{badge}" for {folder}: {len(hits)} badge(s) with this name in set '
                            f'"{own_set}", expected one single 64x64 badge. Install /Badges/{own_set}/{badge}.png '
                            "with Anemone3DS, or run with --no-decorations.")
            continue
        out[folder] = hits[0]["id"]
    return out


def propose(api, state, plan, overrides, layout_dir, set_name, decoration_set=DEFAULT_DECORATION_SET,
            skip_decorations=False):
    rows = plan["rows"]
    shape = plan["shape"]
    blocking, warnings = [], []
    titles = read_titles(api)
    slots, how, fixed, claimed, not_found, ambiguous, override_problems = match(plan, titles, overrides)
    blocking += override_problems
    blocking += [f'Plan title not found: "{n["title"]}" ({n["system"]}, {n["group"]})' for n in not_found]
    blocking += [f'Ambiguous: "{a["title"]}": {a["reason"]}' for a in ambiguous]
    banners = resolve_banners(api, state, plan, layout_dir, set_name, blocking, warnings) if shape == "series" else {}
    decorations = resolve_decorations(state, plan, decoration_set, skip_decorations, blocking, warnings)

    def entry(title, t, pos, container=HOME):
        return {"cell": where(container, pos, rows), "plan": title, "console": t.name, "tid": t.hex,
                "loc": t.loc, "how": how[title], "now": where_now(t, state, rows)}

    expected, badges, groups, cells, shifted = {}, {}, [], {}, []
    rest = [t for t in titles if t.tid not in claimed or t.tid in fixed]
    dest = {t.tid: fixed.get(t.tid) or default_destination(t) for t in rest}
    unplanned = sorted((t for t in rest if dest[t.tid][0] == "Unplanned"), key=lambda t: (t.name.casefold(), t.tid))
    folder_names = plan_folder_names(plan)
    members = {name: sorted((t for t in rest if dest[t.tid][0] == name), key=lambda t: (t.name.casefold(), t.tid))
               for name in folder_names}
    cart_now = state_cart(state)
    cart = None

    if shape == "series":
        end = 0 if column_1_free(plan) else 1
        for g in plan["groups"]:
            start = max(g["first_col"], end + 1)
            seq = [(item["title"], t) for item in g["games"] for t in slots.get(item["title"], [])]
            cols = 1 + math.ceil(len(seq) / rows)
            base = (start - 1) * rows
            for r, badge in enumerate(banners.get(g["name"], [])):
                badges[base + r] = badge
                cells[base + r] = f'banner "{g["banner"]}" ({r + 1}/{rows})'
            placed = []
            for i, (title, t) in enumerate(seq):
                pos = base + rows + i
                expected[t.tid] = (HOME, pos)
                cells[pos] = t.name
                placed.append(entry(title, t, pos))
            if cols > g["cols"]:
                warnings.append(f'{g["name"]} holds {len(seq)} titles and needs {cols} columns, {g["cols"]} planned.')
            if start != g["first_col"]:
                shifted.append(f'{g["name"]} {g["first_col"]}->{start}')
            groups.append({"name": g["name"], "banner": g["banner"], "badges": banners.get(g["name"]),
                           "tiles": g.get("_tile_note"), "columns": [start, start + cols - 1],
                           "planned": [g["first_col"], g["first_col"] + g["cols"] - 1], "titles": placed})
            end = start + cols - 1
        if shifted:
            warnings.append(f"{len(shifted)} group(s) start further right than planned: " + ", ".join(shifted))
        first_free = end + 1
        for i, t in enumerate(unplanned):
            pos = (first_free - 1) * rows + i
            expected[t.tid] = (HOME, pos)
            cells[pos] = t.name
        if unplanned:
            end = first_free + math.ceil(len(unplanned) / rows) - 1
        folder_pos = {c["name"]: r for r, c in enumerate(plan["first_column"]) if c["type"] == "folder"}
        for name, text in plan.get("folder_cells", {}).items():   # a folder moved out of column 1
            pos = cell_pos(text, rows)
            if name in folder_pos and pos is not None:
                if pos in cells:
                    blocking.append(f"folder_cells: {name} at {text} would sit on {cells[pos]}.")
                folder_pos[name] = pos
        if cart_now is not None and cell_pos(plan.get("game_card_cell"), rows) is not None:
            cart = cell_pos(plan["game_card_cell"], rows)
        elif cart_now is not None:   # also for a game_card_cell that is no cell, which load_plan reported
            cart = (max(plan.get("game_card_column", end + 1), end + 1) - 1) * rows
            if plan.get("game_card_column") and cart // rows + 1 != plan["game_card_column"]:
                warnings.append(f"Game Card moves to column {cart // rows + 1} instead of "
                                f"{plan.get('game_card_column')}.")
    else:
        # Contiguous from cell 1: with lead_folders the Game Card, then those folders. Then, in folders: the
        # other folders. In plain: the groups' games, the unplanned titles and, after the Game Card, the other
        # folders. Without lead_folders the Game Card follows the folders (folders) or the titles (plain).
        lead = plan.get("lead_folders", [])
        later = [name for name in folder_names if name not in lead]
        pos = 0
        if lead and cart_now is not None:
            cart = pos
            pos += 1
        folder_pos = {name: pos + i for i, name in enumerate(lead)}
        pos += len(lead)
        if shape == "plain":
            for g in plan["groups"]:
                seq = [(item["title"], t) for item in g["games"] for t in slots.get(item["title"], [])]
                placed = []
                for title, t in seq:
                    expected[t.tid] = (HOME, pos)
                    cells[pos] = t.name
                    placed.append(entry(title, t, pos))
                    pos += 1
                groups.append({"name": g["name"], "titles": placed})
            for t in unplanned:
                expected[t.tid] = (HOME, pos)
                cells[pos] = t.name
                pos += 1
        else:
            blocking += [f"Console title outside the plan with a release date: {t.label()}. Give it a folder in the "
                         'plan\'s "destinations" (or in overrides.json).' for t in unplanned]
        if not lead and cart_now is not None and shape == "folders":
            cart = pos + len(later)
        elif not lead and cart_now is not None:
            cart = pos
            pos += 1
        folder_pos |= {name: pos + i for i, name in enumerate(later)}
        planned_in = {f["name"]: [(item["title"], t) for item in f.get("games", []) for t in slots.get(item["title"], [])]
                      for f in plan["folders"]}
        for name in folder_names:
            seq = planned_in[name]
            members[name] = [t for _, t in seq] + members[name]   # plan order first, then by destination
            groups.append({"name": name, "folder": True, "cell": at(folder_pos[name], rows),
                           "decoration": next(f.get("decoration") for f in plan["folders"] if f["name"] == name),
                           "badge": decorations.get(name),
                           "titles": [entry(title, t, i, name) for i, (title, t) in enumerate(seq)]})
    for name, pos in folder_pos.items():
        cells[pos] = f"folder {name}"
    if cart_now is None:
        warnings.append("Launcher.dat has no Game Card slot; it is left alone.")
    else:
        if cart in cells:
            blocking.append(f"The Game Card at {at(cart, rows)} would sit on {cells[cart]}.")
        cells[cart] = "Game Card"
    for name, ts in members.items():
        if len(ts) > grid.FOLDER_CAPACITY:
            blocking.append(f"Folder {name} would hold {len(ts)} titles; a folder holds {grid.FOLDER_CAPACITY}.")
        for i, t in enumerate(ts):
            expected[t.tid] = (name, i)
    top = max(cells)
    if top >= grid.HOME_CAPACITY:
        blocking.append(f"The layout needs {top + 1} HOME cells ({top // rows + 1} columns); HOME holds "
                        f"{grid.HOME_CAPACITY}.")

    folders = plan_folders(state, folder_names, members, titles)
    placed_badges = [b for b in state["badges"]["placed"] if b["decoration"] is None]
    if state["pendingInject"]:
        warnings.append(f"A write from {state['pendingInject']['when']} still waits for 3DSort_inject; this run "
                        "builds on that payload. Inject before booting HOME.")
    if not state["launcherWritable"]:
        blocking.append("The HOME system save is not editable: "
                        + (state["launcherError"] or "run 3DSort_dump in GodMode9 and try again."))
    order = list(DESTINATIONS) + [n for n in folder_names if n not in DESTINATIONS]
    return {
        "rows": rows, "blocking": blocking, "warnings": warnings, "groups": groups,
        "not_found": not_found, "ambiguous": ambiguous,
        "unplanned": [{"name": t.name, "tid": t.hex, "loc": t.loc, "destination": dest[t.tid][0],
                       "reason": dest[t.tid][1], "to": where(*expected[t.tid], rows) if t.tid in expected else "-",
                       "now": where_now(t, state, rows)}
                      for t in sorted(rest, key=lambda t: (order.index(dest[t.tid][0]), t.name.casefold()))],
        "folders": folders,
        "folder_pos": folder_pos,
        "cart": cart, "cart_now": cart_now,
        "badges": badges,
        "decorations": decorations,
        "remove_badges": [{"slot": b["slot"], "name": b["name"], "at": where(
            HOME if b["folder"] == -1 else state["folderNames"].get(b["folder"], b["folder"]), b["pos"], rows)}
            for b in placed_badges],
        "expected": expected,
        "names": {t.tid: t.name for t in titles},
        "cells": dict(sorted(cells.items())),
        "keys": {t.tid: t.key for t in titles},
    }


def state_cart(state):
    return next((s["pos"] for s in state["system"] if s["key"] == "cart"), None)


def where_now(t, state, rows):
    if t.pos < 0:
        return "nowhere"
    if t.folder == -1:
        return at(t.pos, rows)
    return f'{state["folderNames"].get(t.folder, t.folder)} #{t.pos + 1}'


def plan_folders(state, wanted, members, titles):
    """Keep exactly the planned folders: reuse same-named ones, rename others, delete the rest."""
    names = dict(state["folderNames"])
    inside = {}
    for t in titles:
        inside.setdefault(t.folder, []).append(t.tid)
    left = sorted(names)
    chosen = {}
    for name in wanted:
        same = [fid for fid in left if norm(names[fid]) == norm(name)]
        if same:
            chosen[name] = same[0]
            left.remove(same[0])
    for name in wanted:
        if name not in chosen and left:
            target = {t.tid for t in members[name]}
            fid = max(left, key=lambda f: (len(target & set(inside.get(f, []))), -f))
            chosen[name] = fid
            left.remove(fid)
    decorations = {b["decoration"]: b["name"] for b in state["badges"]["placed"] if b["decoration"] is not None}
    existing = []
    for fid in sorted(names):
        action = next((("keep" if names[fid] == n else "rename", n) for n, f in chosen.items() if f == fid),
                      ("delete", None))
        existing.append({"fid": fid, "name": names[fid], "tile": state["folderPos"][fid],
                         "members": len(inside.get(fid, [])), "decoration": decorations.get(fid),
                         "action": action[0], "becomes": action[1]})
    return {"existing": existing, "create": [n for n in wanted if n not in chosen],
            "chosen": chosen, "delete": left}


# ---- compare and stage --------------------------------------------------------
def stale_numbers(api, st):
    """Folders whose number on the NAND differs from the SD's; HOME then drops the folder's SD members."""
    names = {fid: d["name"] for fid, d in st["folder_defs"].items()}
    return [f"folder {names[fid]}: number {nand} on the NAND, {sd} on the SD, writes {want} to both"
            for fid, (nand, sd, want) in sorted(api.stale_folder_numbers(st).items())]


def differences(st, prop):
    """Every way the staged or imported state `st` differs from the proposal."""
    rows = prop["rows"]
    names = {fid: d["name"] for fid, d in st["folder_defs"].items()}
    actual = {}
    for tids, folders, positions in ((st["tids"], st["folders"], st["game_pos"]),
                                     (st["nand_tids"], st["nand_folder"], st["nand_pos"])):
        for slot, tid in tids.items():
            f = folders[slot]
            actual[tid] = (HOME if f == -1 else names.get(f, f"folder {f}"), positions[slot])
    out = []
    for tid, want in prop["expected"].items():
        got = actual.get(tid)
        if got != want:
            found = "missing" if got is None else where(*got, rows)
            out.append(f'{prop["names"].get(tid, f"{tid:016x}")}: {found}, plan {where(*want, rows)}')
    for tid in sorted(set(actual) - set(prop["expected"])):
        out.append(f"{tid:016x}: not part of the proposal (new title?)")
    tiles = {d["name"]: d["pos"] for d in st["folder_defs"].values()}
    if sorted(tiles) != sorted(prop["folder_pos"]):
        out.append(f"folders: {sorted(tiles)}, plan {sorted(prop['folder_pos'])}")
    for name, pos in prop["folder_pos"].items():
        if name in tiles and tiles[name] != pos:
            out.append(f"folder {name}: {at(tiles[name], rows)}, plan {at(pos, rows)}")
    if prop["cart"] is not None and st["cart_pos"] != prop["cart"]:
        out.append(f"Game Card: {at(st['cart_pos'], rows)}, plan {at(prop['cart'], rows)}")
    placed = {(b["folder"], b["pos"]): b["badge"] for b in st["badge_layout"].values() if b.get("decoration") is None}
    want = {(-1, pos): badge for pos, badge in prop["badges"].items()}
    for cell in sorted(set(placed) | set(want)):
        if placed.get(cell) != want.get(cell):
            out.append(f"badge at {where(HOME if cell[0] == -1 else names.get(cell[0], cell[0]), cell[1], rows)}: "
                       f"{placed.get(cell)}, plan {want.get(cell)}")
    icons = {b["decoration"]: b["badge"] for b in st["badge_layout"].values() if b.get("decoration") is not None}
    fids = {d["name"]: fid for fid, d in st["folder_defs"].items()}
    for name, badge in prop["decorations"].items():
        if icons.get(fids.get(name)) != badge:
            out.append(f"icon of folder {name}: {icons.get(fids.get(name))}, plan {badge}")
    return out


def call(method, *args):
    result = method(*args)
    if isinstance(result, dict) and "error" in result:
        raise ApplyError(result["error"])
    return result


def stage(api, prop):
    rows = prop["rows"]
    for b in prop["remove_badges"]:
        if b["slot"] in api.staging.state["badge_layout"]:   # a multi-part badge leaves as one group
            call(api.remove_badge, f"b:{b['slot']}", rows)
    for fid in prop["folders"]["delete"]:
        call(api.folder_delete, fid, rows)
    for name, fid in prop["folders"]["chosen"].items():
        if api.staging.state["folder_defs"][fid]["name"] != name:
            call(api.folder_rename, fid, name)
    icons = {b["decoration"]: b["badge"] for b in api.staging.state["badge_layout"].values()
             if b.get("decoration") is not None}
    changed = {fid: prop["decorations"][name] for name, fid in prop["folders"]["chosen"].items()
               if name in prop["decorations"] and icons.get(fid) != prop["decorations"][name]}
    for fid in changed:   # first free every replaced icon, so two folders can swap theirs
        if fid in icons:
            call(api.decorate_folder, fid, None)
    for name in prop["folders"]["create"]:
        call(api.folder_create, name, prop["decorations"].get(name))
    for fid, badge in changed.items():
        call(api.decorate_folder, fid, badge)
    st = copy.deepcopy(api.staging.state)
    fid_of = {d["name"]: fid for fid, d in st["folder_defs"].items()}
    for tid, (container, pos) in prop["expected"].items():
        grid.place(st, prop["keys"][tid], -1 if container == HOME else fid_of[container], pos)
    for name, pos in prop["folder_pos"].items():
        grid.place(st, ("f", fid_of[name]), -1, pos)
    if prop["cart"] is not None:
        grid.place(st, ("cart", None), -1, prop["cart"])
    # One commit for the whole re-layout: the public single-item moves refuse the
    # transient overlaps a full reshuffle passes through. move_games and
    # compact_games stage through the same primitive.
    api._commit("home-layout: titles, folders and Game Card", **st)
    for pos, badge in sorted(prop["badges"].items()):
        call(api.place_badge, badge, -1, pos, rows)
    left = differences(api.staging.state, prop)
    if left:
        raise ApplyError("Staging does not match the proposal: " + "; ".join(left[:5]))
    return len(api.staging.staged)


# ---- settings -----------------------------------------------------------------
def setting(name):
    """From the environment, else from the repo's .env (one KEY=value per line); a command-line flag wins over both."""
    if os.environ.get(name):
        return os.environ[name]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text("utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name and value.strip():
                return value.strip().strip("\"'")
    return None


def add_data(parser, what):
    """--data DIR, the state dir (work files and backups with decrypted console data, so never inside the repo);
    defaults to HOME_LAYOUT_DATA and is required when that is not set."""
    default = setting("HOME_LAYOUT_DATA")
    parser.add_argument("--data", type=Path, default=default, required=default is None, metavar="DIR",
                        help=f"state dir for {what} (default: HOME_LAYOUT_DATA)")


def keys_dir(args, sd):
    """--keys, else HOME_LAYOUT_KEYS, else <SD>/3DSort."""
    return Path(args.keys or setting("HOME_LAYOUT_KEYS") or sd / "3DSort").resolve()


# ---- card access --------------------------------------------------------------
def vendored_save3ds():
    if not SAVE3DS.is_file():
        raise ApplyError(f"{SAVE3DS} is missing.")
    if hashlib.sha256(SAVE3DS.read_bytes()).hexdigest() != SAVE3DS_SHA256:
        raise ApplyError(f"{SAVE3DS} is not the vendored save3ds build (sha256 differs); it receives the console keys.")
    return SAVE3DS


def real_save3ds(workdir):
    # placeholders: 3DSort's _resolve_keys swaps in boot9.bin/movable.sed from <SD>/3DSort on import
    return Save3ds(vendored_save3ds(), workdir / "no-keys" / "boot9.bin", workdir / "no-keys" / "movable.sed")


def open_api(sd_root, workdir, save3ds):
    # Api.set_region stores the answer in <workdir>/settings.json, the file 3DSort's
    # build_api reads it back from; a pending inject refuses a second set_region.
    try:
        choices = json.loads((workdir / "settings.json").read_text("utf-8")).get("region_by_id0") or {}
    except (OSError, ValueError):
        choices = {}
    api = threedsort.Api(save3ds, Path(sd_root), workdir / "work", Backups(workdir / "backups"),
                         region_choices=choices)
    state = api.import_sd()
    if state.get("error") == threedsort.PICK_REGION_ERROR or (
            "error" not in state and api.console.region != REGION and not state["recovery"]):
        state = api.set_region(REGION)
    if "error" in state:
        raise ApplyError(state["error"])
    if api.console.region != REGION or api.console.extdata_id != EXTDATA_ID:
        raise ApplyError(f"Expected the {REGION} HOME menu ({EXTDATA_ID}), got {api.console.region}.")
    return api, state


def fresh_anchor(api):
    """The .sha GodMode9's cp --hash left next to the dumped system save; 3DSort's
    inject gate 2 needs it and the app never makes one up."""
    if not api.container_path:
        return False
    sha = Path(str(api.container_path) + ".sha")
    return sha.is_file() and sha.read_bytes() == hashlib.sha256(Path(api.container_path).read_bytes()).digest()


def console_lines(api, state, sd_root):
    c = api.console
    lines = [f"SD {sd_root}", f"id0 {c.id0}  id1 {c.id1}  region {c.region} (extdata {c.extdata_id})"]
    others = [o for o in find_consoles(Path(sd_root)) if (o.id0, o.region) != (c.id0, c.region)]
    if others:
        lines.append("ignored on this card: " + ", ".join(f"{o.id0[:8]}… {o.region}" for o in others))
    if getattr(api.save3ds, "boot9", None) is not None:
        lines.append(f"keys {api.save3ds.boot9}, {api.save3ds.movable}")
    if api.container_path:
        lines.append(f"system save {api.container_path} "
                     f"(GodMode9 anchor {'present' if fresh_anchor(api) else 'MISSING'})")
    b = state["badges"]
    lines.append(f"badges: {len(b['catalog'])} in the collection, {len(b['placed'])} placed")
    return lines


# ---- report -------------------------------------------------------------------
def report(prop, console, changes, out=print, target="The card"):
    rows = prop["rows"]
    out("Console")
    for line in console:
        out(f"  {line}")
    out("")
    out("Groups")
    for g in prop["groups"]:
        if g.get("folder"):
            icon = "" if not g["decoration"] else f', icon "{g["decoration"]}" -> ' + (
                f"badge {g['badge']}" if g["badge"] is not None else "not applied")
            out(f"  folder {g['name']}: {g['cell']}{icon}")
        elif "banner" not in g:
            out(f"  {g['name']}: " + (f"{g['titles'][0]['cell']}-{g['titles'][-1]['cell']}" if g["titles"] else "empty"))
        else:
            moved = "" if g["columns"][0] == g["planned"][0] else f", planned {g['planned'][0]}-{g['planned'][1]}"
            tiles = "" if not g["badges"] else f" -> badges {', '.join(map(str, g['badges']))} ({g['tiles']})"
            out(f"  {g['name']}: columns {g['columns'][0]}-{g['columns'][1]}{moved}, banner \"{g['banner']}\"{tiles}")
        for t in g["titles"]:
            out(f"    {t['cell']:<7} {t['plan']}  <-  \"{t['console']}\" {t['tid']} {t['loc']}"
                f"  [{t['how']}, now {t['now']}]")
    sections = [
        ("Plan titles not found", [f'{n["title"]} ({n["system"]}, {n["group"]})' + (
            "  suggestions: " + "; ".join(f'"{s["name"]}" {s["tid"]} ({s["score"]})' for s in n["suggestions"])
            if n["suggestions"] else "") for n in prop["not_found"]]),
        ("Ambiguous", [f'{a["title"]}: {a["reason"]}: ' + "; ".join(a["candidates"]) for a in prop["ambiguous"]]),
        ("Console titles not in the plan", [f'{u["destination"]:<9} {u["to"]:<11} "{u["name"]}" {u["tid"]} {u["loc"]}'
                                            f'  [{u["reason"]}, now {u["now"]}]' for u in prop["unplanned"]]),
        ("Folders", [f'"{f["name"]}" (fid {f["fid"]}, tile {at(f["tile"], rows)}, {f["members"]} titles'
                     + (f', icon badge "{f["decoration"]}"' if f["decoration"] else "") + "): "
                     + {"keep": f"kept as {f['becomes']}", "rename": f"renamed to {f['becomes']}",
                        "delete": "emptied and deleted"}[f["action"]] for f in prop["folders"]["existing"]]
         + [f"{name}: created" for name in prop["folders"]["create"]]
         + [f"{name} goes to {at(pos, rows)}" for name, pos in prop["folder_pos"].items()]),
        ("Game Card", [] if prop["cart"] is None else [f"{at(prop['cart_now'], rows)} -> {at(prop['cart'], rows)}"]),
        ("Folder numbers, NAND and SD disagree (HOME drops the folder's SD titles)", prop.get("stale", [])),
        ("Saved layout", prop.get("slot", [])),
        ("Placed badges returned to the badge box", [f'"{b["name"]}" at {b["at"]}' for b in prop["remove_badges"]]),
        ("Warnings", prop["warnings"]),
        ("Blocking --write", prop["blocking"]),
    ]
    for title, lines in sections:
        if lines:
            out("")
            out(f"{title} ({len(lines)})")
            for line in lines:
                out(f"  {line}")
    out("")
    if prop["blocking"]:
        out(f"{len(prop['blocking'])} unresolved item(s): --write is refused until they are fixed.")
    elif not changes:
        out(f"{target} already matches the plan.")
    else:
        out(f"{len(changes)} item(s) differ from the plan; --write applies them.")


def save_proposal(prop, console, path):
    data = {k: v for k, v in prop.items() if k not in ("expected", "keys", "names")
            and not (k == "decorations" and not v)}
    data["console"] = console
    data["cells"] = {at(pos, prop["rows"]): label for pos, label in prop["cells"].items()}
    data["badges"] = {at(pos, prop["rows"]): badge for pos, badge in prop["badges"].items()}
    data["folders"] = {k: v for k, v in prop["folders"].items() if k != "chosen"}
    data["cart"] = None if prop["cart"] is None else at(prop["cart"], prop["rows"])
    data["cart_now"] = None if prop["cart_now"] is None else at(prop["cart_now"], prop["rows"])
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")


# ---- main ---------------------------------------------------------------------
def main(argv=None, save3ds=None):
    p = argparse.ArgumentParser(description="Apply a planned HOME Menu layout to a 3DS SD card with 3DSort, or "
                                            "with --slot to one of the eight saved layouts.")
    p.add_argument("--sd", required=True, help="SD card root (the folder that holds 'Nintendo 3DS'); with --slot "
                                               "also a mirror of it made by ftp_sync.py")
    p.add_argument("--layout", required=True, help="the plan, layout.json")
    p.add_argument("--overrides", help="overrides.json: plan title -> title IDs, console title -> destination")
    p.add_argument("--write", action="store_true", help="write the layout (default: dry run)")
    p.add_argument("--recover", choices=("complete", "restore"), help="finish or undo an interrupted write")
    p.add_argument("--badge-set", help=f"Anemone3DS badge set of the banners (default: plan's badge_set or "
                                       f"{DEFAULT_BADGE_SET})")
    p.add_argument("--no-decorations", action="store_true",
                   help="leave folder icons as they are, even when the plan names one")
    add_data(p, "work files and backups")
    p.add_argument("--proposal", type=Path, help="where the proposal is written (default: next to the plan, "
                                                 "<plan>.proposal.json, with --slot <plan>.slotN.proposal.json)")
    g = p.add_argument_group("saved layouts (never the live layout, never the NAND)")
    g.add_argument("--slot", type=int, choices=range(1, slots.SLOTS + 1), metavar="N",
                   help="write the plan into saved layout N (1 to 8) of MngFile.dat, SD extdata 0000165c; the "
                        "slot must already hold a layout")
    g.add_argument("--keys", type=Path, help="folder with boot9.bin and movable.sed (default: HOME_LAYOUT_KEYS, "
                                             "else <SD>/3DSort)")
    g.add_argument("--titles-from", type=int, choices=range(1, slots.SLOTS + 1), metavar="M",
                   help="take the list of NAND titles (system titles, DS forwarders) from saved layout M, which "
                        "was saved on the console after the last install (default: the titles slot N holds)")
    g.add_argument("--badges", type=Path, metavar="TREE",
                   help="dry runs only: decrypted badge extdata (000014d1) to take the badge collection from, to "
                        "try a plan with a set that append_badges.py has not put into the mirror yet; --write "
                        "refuses a collection that is not the card's (default: the card's)")
    args = p.parse_args(argv)
    if args.slot is None and (args.keys or args.titles_from or args.badges):
        p.error("--keys, --titles-from and --badges belong to --slot")
    if args.slot is not None and args.recover:
        p.error("--recover belongs to the live layout; a slot write has nothing to recover")
    try:
        return run_slot(args, save3ds) if args.slot is not None else run(args, save3ds)
    except (ApplyError, slots.SlotError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def run(args, save3ds):
    workdir = args.data.resolve()
    layout_path = Path(args.layout).resolve()
    plan, plan_problems = load_plan(layout_path)
    overrides, override_problems = load_overrides(args.overrides, plan)
    api, state = open_api(args.sd, workdir, save3ds or real_save3ds(workdir))
    if state["recovery"]:
        if not args.recover:
            raise ApplyError("A write was interrupted. Rerun with --recover complete (finish it) or "
                             "--recover restore (put the automatic backup back).")
        call(api.recover_write, args.recover)
        print(f"Recovery ({args.recover}) done. Run the dry run again.")
        return 0
    set_name = args.badge_set or plan.get("badge_set", DEFAULT_BADGE_SET)
    prop = propose(api, state, plan, overrides, layout_path.parent, set_name,
                   plan.get("decoration_set", DEFAULT_DECORATION_SET), args.no_decorations)
    prop["blocking"] = plan_problems + override_problems + prop["blocking"]
    if "theme" in plan:
        prop["warnings"].append("The plan's theme is only written into a saved layout (--slot); the active "
                                "layout keeps its theme.")
    console = console_lines(api, state, args.sd)
    prop["stale"] = stale_numbers(api, api.staging.state)
    changes = differences(api.staging.state, prop) + prop["stale"]
    if not prop["blocking"] and changes:
        try:
            staged = stage(api, prop)
            if api.get_state()["launcherDirty"] and not fresh_anchor(api):
                prop["blocking"].append("NAND positions or folders change, but the system save has no fresh "
                                        "GodMode9 dump: run 3DSort_dump on the console again.")
        except (ApplyError, ValueError) as exc:
            prop["blocking"].append(f"Staging failed: {exc}")
    report(prop, console, changes)
    proposal = args.proposal or layout_path.with_name(layout_path.stem + ".proposal.json")
    save_proposal(prop, console, proposal)
    print(f"Proposal written to {proposal}")
    if prop["blocking"]:
        return 1
    if not args.write or not changes:
        if changes:
            print(f"Dry run: staged in memory as {staged} 3DSort operations and validated; nothing was written.")
        return 0
    result = api.write_sd()
    if "error" in result:
        raise ApplyError(f"write failed: {result['error']}")
    backup = api.backups.history()[-1]
    print(f"Written. Automatic backup {backup['id']} in {api.backups.root / backup['file']}")
    check, _ = open_api(args.sd, workdir, api.save3ds)
    left = differences(check.staging.state, prop)
    if left:
        print(f"Verify: {len(left)} difference(s) after re-import:")
        for line in left:
            print(f"  {line}")
        return 1
    icons = f", {len(prop['decorations'])} folder icons" if prop["decorations"] else ""
    print(f"Verify: every position matches the plan after re-import ({len(prop['expected'])} titles, "
          f"{len(prop['badges'])} banner tiles, {len(prop['folder_pos'])} folders{icons}).")
    if check.get_state()["pendingInject"]:
        print("Next: SD card back into the console, GodMode9 (hold START), HOME button, Scripts, 3DSort_inject. "
              "Do not boot the HOME Menu before the inject: its sha gate aborts if HOME ran since the dump.")
    return 0


# ---- saved layouts (MngFile.dat, SD extdata 0000165c) ---------------------------
def mask(text):
    return re.sub(r"[0-9a-fA-F]{32}", "<id>", str(text))   # the card's ID folders stay out of every message


def slot_save3ds(keys):
    for name in ("boot9.bin", "movable.sed"):
        if not (keys / name).is_file():
            raise ApplyError(f"{name} is missing in {keys} (--keys).")
    return Save3ds(vendored_save3ds(), keys / "boot9.bin", keys / "movable.sed")


def decrypt(save3ds, extdata_id, sd_root, target):
    if target.exists():
        shutil.rmtree(target)
    try:
        save3ds.extract(extdata_id, sd_root, target)
    except (RuntimeError, OSError) as exc:
        raise ApplyError(mask(f"extdata {extdata_id[-8:]} could not be decrypted: {exc}")) from None
    return target


def file_sums(tree):
    return {p.relative_to(tree).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(tree).rglob("*")) if p.is_file()}


def card_extdata(sd, keys, needed):
    """{extdata ID: its encrypted folder} in the one console folder of `sd` that the keys belong to."""
    movable = keys / "movable.sed"
    id0 = id0_from_movable(movable.read_bytes()) if movable.is_file() else None
    try:
        consoles = [c for c in find_consoles(sd, prefer_id0=id0) if c.extdata_id == EXTDATA_ID
                    and (id0 is None or c.id0 == id0)]
    except FileNotFoundError as exc:
        raise ApplyError(mask(exc)) from None
    if len(consoles) != 1:
        raise ApplyError(f"{len(consoles)} folders on this card hold the {REGION} HOME extdata for these keys; "
                         "expected exactly one.")
    present = {e.name.lower(): e for e in consoles[0].extdata_dir.parent.iterdir()}
    for extdata_id in needed:
        if extdata_id[-8:] not in present:
            raise ApplyError(f"Extdata {extdata_id[-8:]} is not on this card.")
    return {extdata_id: present[extdata_id[-8:]] for extdata_id in needed}


def checked_import(save3ds, extdata_id, sd, folder, tree, work, accept):
    """Import `tree` into the encrypted extdata `folder`, decrypt it again into <work>/verify and ask
    accept(decrypted tree) for reasons to reject it. A failed or rejected import puts the folder back byte for
    byte, so that nothing unproven is left for ftp_sync.py push to send. -> the reasons, empty when it holds"""
    keep = work / f"encrypted-before-{extdata_id[-8:]}"
    if keep.exists():
        shutil.rmtree(keep)
    shutil.copytree(folder, keep)
    try:
        save3ds.import_(extdata_id, sd, tree)
        problems = accept(decrypt(save3ds, extdata_id, sd, work / "verify"))
    except (RuntimeError, OSError, ValueError, ApplyError, slots.SlotError) as exc:
        problems = [mask(f"the import or the check after it failed: {exc}")]
    if problems:
        shutil.rmtree(folder)
        shutil.copytree(keep, folder)
    return problems


class SlotSource:
    """What propose() asks 3DSort's Api for, answered from one saved layout."""

    def __init__(self, workdir, st, badges):
        self.workdir = workdir          # <workdir>/extract/user holds HOME's icon cache, as with 3DSort
        self.staging = types.SimpleNamespace(state=st)
        self.badges = badges

    def get_badge_images(self, ids):
        return {n: self.badges.image(n) for n in ids}


def slot_state(st, badges):
    counts = Counter(b["badge"] for b in st["badge_layout"].values())
    return {"badges": {"error": None,
                       "catalog": [{**b, "placed": counts[n]} for n, b in badges.catalog.items()],
                       "placed": [{**b, "slot": n, "name": badges.catalog[b["badge"]]["name"]}
                                  for n, b in st["badge_layout"].items()]},
            "folderNames": {fid: d["name"] for fid, d in st["folder_defs"].items()},
            "folderPos": {fid: d["pos"] for fid, d in st["folder_defs"].items()},
            "system": [] if st["cart_pos"] is None else [{"key": "cart", "pos": st["cart_pos"]}],
            "pendingInject": None, "launcherWritable": True, "launcherError": None}


def slot_titles(st, sd_tids, nand_tids):
    """Make the slot's title lists the console's: `sd_tids` from the live SaveData.dat, `nand_tids` from the
    reference slot (None: keep the slot's). Added titles sit nowhere (position -1) until the plan places them.
    -> (titles added, titles dropped) as (location, title ID)."""
    added, dropped = [], []
    for loc, wanted, tids, folders, positions in (("SD", sd_tids, st["tids"], st["folders"], st["game_pos"]),
                                                   ("NAND", nand_tids, st["nand_tids"], st["nand_folder"],
                                                    st["nand_pos"])):
        if wanted is None:
            continue
        for key in [k for k, tid in tids.items() if tid not in wanted]:
            dropped.append((loc, tids.pop(key)))
            del folders[key], positions[key]
        free = (k for k in itertools.count() if k not in tids)
        for tid in sorted(set(wanted) - set(tids.values())):
            key = next(free)
            tids[key], folders[key], positions[key] = tid, -1, -1
            added.append((loc, tid))
    return added, dropped


def stage_slot(st, prop, badges):
    """The slot's layout after the proposal, in 3DSort's staging shape. Like stage(): placed badges go back to the
    box, the planned folders are kept, renamed or created, the others deleted, a kept folder keeps its icon
    unless the plan names one."""
    st = copy.deepcopy(st)
    defs = st["folder_defs"]
    icons = {b["decoration"]: b["badge"] for b in st["badge_layout"].values() if b.get("decoration") is not None}
    for fid in prop["folders"]["delete"]:
        del defs[fid]
        icons.pop(fid, None)
    for name, fid in prop["folders"]["chosen"].items():
        defs[fid]["name"] = name
    free = (fid for fid in range(60) if fid not in defs)
    for name in prop["folders"]["create"]:
        fid = next(free, None)
        if fid is None:
            raise ApplyError("No free folder (60 in use).")
        defs[fid] = {"name": name, "pos": -1, "rows": 2}
    fid_of = {d["name"]: fid for fid, d in defs.items()}
    for name, badge in prop["decorations"].items():
        icons[fid_of[name]] = badge
    for tid, (container, pos) in prop["expected"].items():
        grid.place(st, prop["keys"][tid], -1 if container == HOME else fid_of[container], pos)
    for name, pos in prop["folder_pos"].items():
        grid.place(st, ("f", fid_of[name]), -1, pos)
    if prop["cart"] is not None:
        st["cart_pos"] = prop["cart"]
    # one fixed record order, so the same plan always gives the same bytes: banners by cell, icons by folder tile
    records = [{"badge": badge, "folder": -1, "pos": pos, "decoration": None}
               for pos, badge in sorted(prop["badges"].items())]
    records += [{"badge": icons[fid], "folder": -1, "pos": 0, "decoration": fid}
                for fid in sorted(icons, key=lambda f: defs[f]["pos"])]
    st["badge_layout"] = dict(enumerate(records))
    grid.validate(st)
    badges.validate(st["badge_layout"])
    left = differences(st, prop)
    if left:
        raise ApplyError("Staging does not match the proposal: " + "; ".join(left[:5]))
    return st


def run_slot(args, save3ds):
    n = args.slot
    workdir = args.data.resolve()
    layout_path = Path(args.layout).resolve()
    plan, plan_problems = load_plan(layout_path)
    overrides, override_problems = load_overrides(args.overrides, plan)
    sd = Path(args.sd).resolve()
    keys = keys_dir(args, sd)
    save3ds = save3ds or slot_save3ds(keys)
    folders = card_extdata(sd, keys, (SLOTS_EXTDATA_ID, BADGE_EXTDATA_ID))

    work = workdir / "slot-work"
    home = decrypt(save3ds, EXTDATA_ID, sd, work / "extract")
    tree = decrypt(save3ds, SLOTS_EXTDATA_ID, sd, work / "slots")
    own_badges = decrypt(save3ds, BADGE_EXTDATA_ID, sd, work / "badges")
    badge_tree = args.badges.resolve() if args.badges else own_badges
    target = tree / "user" / "MngFile.dat"
    try:
        raw = target.read_bytes()
        live_save = SaveData((home / "user" / "SaveData.dat").read_bytes())
        data = (badge_tree / "user" / "BadgeData.dat").read_bytes()
        live_mng = (badge_tree / "user" / "BadgeMngFile.dat").read_bytes()
        # a slot gets a copy of the collection; the console must hold the same one when the slot is loaded
        foreign = any((badge_tree / "user" / name).read_bytes() != (own_badges / "user" / name).read_bytes()
                      for name in ("BadgeData.dat", "BadgeMngFile.dat"))
    except (OSError, ValueError) as exc:
        raise ApplyError(mask(f"The decrypted extdata is incomplete: {exc}")) from None
    if foreign and args.write:
        raise ApplyError(f"--badges is not the badge collection of {sd} (extdata {BADGE_EXTDATA_ID[-8:]}): slot "
                         f"{n} would hold badges the console does not get, and HOME keeps such a placement without "
                         "a badge. Put the set into the mirror first (append_badges.py --write), then write the "
                         "slot without --badges. Nothing was written.")
    slots.check_file(raw)
    if not slots.saved(raw, n):
        raise ApplyError(f"Slot {n} holds no layout. Save any layout into it on the console first (HOME, the "
                         "layout menu, save), then pull again: HOME never loads an empty slot.")
    reference = args.titles_from or n
    if not slots.saved(raw, reference):
        raise ApplyError(f"--titles-from {reference}: that slot holds no layout.")
    slot = slots.read_slot(raw, n, live_mng)
    st = slot["st"]
    nand = None if reference == n else set(slots.read_slot(raw, reference, live_mng)["st"]["nand_tids"].values())
    added, dropped = slot_titles(st, {e.tid for e in live_save.entries}, nand)
    try:
        # the card's file can carry stale per-badge counts; the slot's own table decides what is placed
        badges = Badges(data, slots.build_badges(live_mng, slots.badge_records(st)))
    except ValueError as exc:
        raise ApplyError(f"The badge collection cannot be used: {exc}") from None

    source = SlotSource(work, st, badges)
    state = slot_state(st, badges)
    set_name = args.badge_set or plan.get("badge_set", DEFAULT_BADGE_SET)
    prop = propose(source, state, plan, overrides, layout_path.parent, set_name,
                   plan.get("decoration_set", DEFAULT_DECORATION_SET), args.no_decorations)
    prop["blocking"] = plan_problems + override_problems + prop["blocking"]
    names = prop["names"]
    theme = None
    if "theme" in plan and not plan_problems:
        theme = slots.theme_entry(plan["theme"])
        if theme != slot["theme"] and slot["shuffle"]:
            prop["blocking"].append(f"Slot {n} was saved with theme shuffle on, which the plan's single theme does "
                                    "not replace. Turn shuffle off on the console, save the layout into the slot "
                                    "again and pull.")
    new_theme = theme is not None and theme != slot["theme"]
    prop["slot"] = ([f'added: "{names.get(tid, "?")}" {tid:016x} {loc}' for loc, tid in added]
                    + [f"dropped (not on the console any more): {tid:016x} {loc}" for loc, tid in dropped]
                    + [f"folder {st['folder_defs'][fid]['name']}: number {a} in the Launcher copy, {b} in the "
                       "SaveData copy; a write gives both a fresh one" for fid, (a, b)
                       in sorted(slots.stale_numbers(slot).items())]
                    + slot["notes"])
    console = [f"SD {sd}", f"saved layout {n} of MngFile.dat (extdata {SLOTS_EXTDATA_ID[-8:]}); the live layout "
               "and the NAND are not touched",
               f"titles: {len(st['tids'])} SD from the live SaveData.dat, {len(st['nand_tids'])} NAND from "
               + (f"saved layout {reference}" if reference != n else "this slot"),
               f"badges: {len(badges.catalog)} in the collection"
               + (f" ({badge_tree})" if args.badges else "") + f", {len(st['badge_layout'])} placed in the slot",
               f"theme: {slots.theme_text(slot['theme'])}" + (", shuffle on" if slot["shuffle"] else "")
               + (f" -> {slots.theme_text(theme)}" if new_theme else
                  " (the plan names none: kept)" if theme is None else " (as planned)")]
    if foreign:
        console.append(f"--badges is not the collection of this card's extdata {BADGE_EXTDATA_ID[-8:]}: --write is "
                       "refused until append_badges.py --write has put it there")
    new_raw, ranges = raw, []
    changes = differences(st, prop) + ([f"theme: {slots.theme_text(theme)}"] if new_theme else [])
    if not prop["blocking"]:
        try:
            new_raw = slots.write_slot(raw, n, stage_slot(st, prop, badges), live_mng, theme)
            ranges = slots.changed_ranges(raw, new_raw)
        except (ApplyError, ValueError, slots.SlotError) as exc:
            prop["blocking"].append(f"Staging failed: {exc}")
        # bytes can differ where the layout does not: the slot's copy of the badge collection, folder numbers
        changes = (changes or ["stored data of the slot (badge collection copy, folder numbers)"]) if ranges else []
    report(prop, console, changes, target=f"Slot {n}")
    proposal = args.proposal or layout_path.with_name(f"{layout_path.stem}.slot{n}.proposal.json")
    save_proposal(prop, console, proposal)
    print(f"Proposal written to {proposal}")
    if prop["blocking"]:
        return 1
    if not ranges:
        return 0
    parts = sorted({slots.locate(a).split(" +")[0] for a, _ in ranges})
    print(f"{sum(b - a for a, b in ranges)} bytes change, all inside: {', '.join(parts)}.")
    if not args.write:
        print("Dry run: the new slot was built in memory and read back; nothing was written.")
        if foreign:
            print("With --write this is refused: the badge collection of --badges is not in the mirror yet "
                  "(append_badges.py --write puts it there).")
        return 0
    backups = workdir / "slot-backups"
    backups.mkdir(parents=True, exist_ok=True)
    backup = backups / f"{time.strftime('%Y%m%d-%H%M%S')}-before-slot{n}-MngFile.dat"
    backup.write_bytes(raw)
    before = file_sums(tree)
    target.write_bytes(new_raw)

    def accept(check):
        got = (check / "user" / "MngFile.dat").read_bytes()
        after = file_sums(check)
        others = sorted(k for k in set(before) | set(after)
                        if k != "user/MngFile.dat" and before.get(k) != after.get(k))
        left = ["slot is empty"]
        if slots.saved(got, n):
            read = slots.read_slot(got, n, live_mng)
            left = differences(read["st"], prop) + (["theme"] if theme is not None and read["theme"] != theme else [])
        return [f"file as built: {got == new_raw}; other files changed: {others or 'none'}; differences: "
                f"{left[:5] or 'none'}"] if got != new_raw or others or left else []
    problems = checked_import(save3ds, SLOTS_EXTDATA_ID, sd, folders[SLOTS_EXTDATA_ID], tree, work, accept)
    if problems:
        print(f"Verify FAILED after decrypting again, and extdata {SLOTS_EXTDATA_ID[-8:]} in {sd} was put back as "
              f"it was: {problems[0]}")
        return 1
    print(f"Written into {sd}. The decrypted file as it was: {backup}")
    icons = f", {len(prop['decorations'])} folder icons" if prop["decorations"] else ""
    print(f"Verify: decrypted again, slot {n} matches the plan ({len(prop['expected'])} titles, "
          f"{len(prop['badges'])} banner tiles, {len(prop['folder_pos'])} folders{icons}"
          + (f", theme {slots.theme_text(theme)}" if theme is not None else "") + "); no byte outside the slot "
          "changed.")
    print("Next: send the changed extdata files to the console (ftp_sync.py push), then load the layout in HOME.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
