"""Build the library page from data.json and covers/; writes pocket-library.html into the data dir.

python3 -I render.py --data DIR
The profile switch falls back to the profiles in profiles/<id>.json when the page has no database.
"""
import argparse, glob, json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not add the script directory
import env
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); env.add_data(ap)
S = ap.parse_args().data
T = os.path.dirname(os.path.abspath(__file__))
data = json.load(open(f'{S}/data.json'))
covers = {f[:-4] for f in os.listdir(f'{S}/covers') if f.endswith('.jpg')}
slim = []
for g in data:
    # what is installed comes from the profiles in the artifact's database, not from the build
    row = {k: g[k] for k in ('id','sys','code','tid','title','title_en','genre_de','genres','year','dev','pub','rating','local','dl','coop','vs','online','mp_u','mp_note','friend','de','kind','new3ds','dsi','size','versions')}
    row['cover'] = g['id'] in covers
    slim.append(row)
js = json.dumps(slim, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
profiles = []
for p in sorted(glob.glob(f'{S}/profiles/*.json')):
    if p.endswith('-files.json'): continue
    pid = os.path.basename(p)[:-5]
    profiles.append({'id': pid, 'name': json.load(open(p, encoding='utf-8')).get('name') or pid})
profiles = profiles or [{'id': 'ich', 'name': 'Ich'}]
html = open(f'{T}/template.html', encoding='utf-8').read().replace('__GAMES__', js).replace('__PROFILES__', json.dumps(profiles, ensure_ascii=False).replace('</', '<\\/'))
open(f'{S}/pocket-library.html', 'w', encoding='utf-8').write(html)
print(len(html), 'bytes')
