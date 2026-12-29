"""Pick the titles to install from the lists of lists.py: writes list-n3ds.txt and list-nds.txt into the data dir.

python3 -I pick.py --data DIR
picks.json in the data dir holds the wish list: {"3ds": {"<title ID low>": "<name, used when the ID is not found>"},
"ds": ["<ROM name prefix>", ...]}. Reads web/hub-n3ds.json and web/hub-nds.json.
"""
import argparse, json, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not add the script directory
import env
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); env.add_data(ap)
S = ap.parse_args().data
picks = json.load(open(f'{S}/picks.json', encoding='utf-8'))
def norm(s):
    s = s.lower(); s = re.sub(r'\.(nds|cia)$', '', s); s = re.sub(r'^\d{4} - ', '', s)
    s = re.sub(r'\([^)]*\)', '', s)
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()

# --- 3DS: title ID lows, name fallback
tids = picks['3ds']
cias = json.load(open(f'{S}/web/hub-n3ds.json'))
picked3 = []; miss3 = []
for tid, nm in tids.items():
    hit = [c for c in cias if c['name'].lower().startswith('00040000' + tid)]
    if not hit:
        key = norm(nm)
        hit = [c for c in cias if key in norm(c['name'])]
        tag = 'BY NAME'
    else: tag = 'BY TID'
    if hit:
        for c in hit: picked3.append(c); print(f'3DS {tag:7} {c["size"]/2**30:5.2f} GiB  {c["name"]}')
    else: miss3.append(nm)
print('3DS MISSING:', miss3)
open(f'{S}/list-n3ds.txt','w').write(''.join(c['name']+'\n' for c in picked3))
print(f'3DS total: {len(picked3)} files, {sum(c["size"] for c in picked3)/2**30:.1f} GiB\n')

# --- DS
mp = picks['ds']
ds = json.load(open(f'{S}/web/hub-nds.json'))['games']
pickedD = []; missD = []
for p in mp:
    key = norm(p)
    hit = [g for g in ds if norm(g['name']).startswith(key) or key in norm(g['name'])]
    if hit:
        for g in hit: pickedD.append(g); print(f'DS  {g["size"]/2**20:6.1f} MiB  {g["file"]}')
    else: missD.append(p)
print('DS MISSING:', missD)
seen=set(); files=[g['file'] for g in pickedD if not (g['file'] in seen or seen.add(g['file']))]
open(f'{S}/list-nds.txt','w').write(''.join(f+'\n' for f in files))
print(f'DS total: {len(files)} files, {sum(g["size"] for g in pickedD)/2**30:.2f} GiB')
