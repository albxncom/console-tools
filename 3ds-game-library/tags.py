"""Manual multiplayer knowledge that GameTDB lacks or gets wrong, loaded from <data dir>/tags.json.

Keyed by the region-free 3-letter game code prefix. The file is {"tags": {code: {...}}, "exclude": [code, ...]}
(see ../tags.example.json). Per code:
  local: max local players (0 = none); dl: Download Play (one copy); coop, vs: modes;
  online: "public" | "tester" | "dev" | "wiimmfi" | "dead" | null; u: uncertain; note: free text.
"exclude" lists codes where GameTDB says multiplayer but the game has none.
A missing file gives an empty table. Pretendo status labels (3DS) and the DS online rule are applied in build.py.
"""
import json, sys
from pathlib import Path

T = {}   # code prefix -> dict(local, dl, coop, vs, online, u, note)
X = set()  # excluded code prefixes
_DEFAULTS = dict(local=0, dl=False, coop=False, vs=False, online=None, u=False, note='')


def load(data_dir):
    """Fill T and X from <data_dir>/tags.json."""
    path = Path(data_dir) / 'tags.json'
    if not path.is_file():
        print(f'tags: {path} not found, using an empty multiplayer table', file=sys.stderr)
        return
    doc = json.loads(path.read_text(encoding='utf-8'))
    for code, entry in doc.get('tags', {}).items():
        T[code] = {**_DEFAULTS, **entry}
    X.update(doc.get('exclude', []))
