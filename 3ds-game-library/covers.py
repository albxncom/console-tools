"""Download the GameTDB cover of every game in data.json into covers/ (cached; writes web/covers-status.json).

python3 -I covers.py --data DIR
"""
import argparse, json, sys, os, time, urllib.request, concurrent.futures as cf
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not add the script directory
import env
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); env.add_data(ap)
S = ap.parse_args().data; OUT = f'{S}/covers'
games = json.load(open(f'{S}/data.json'))
def cands(g):
    sys_ = '3ds' if g['sys'] == '3DS' else 'ds'; v = g['versions'][0]; c = v['code']; base = c[:3]
    langs = []; [langs.append(l) for l in [v['lang'], 'EN', 'US', 'DE', 'JA', 'FR'] if l not in langs]
    out = [f'https://art.gametdb.com/{sys_}/coverM/{l}/{c}.jpg' for l in langs]
    out += [f'https://art.gametdb.com/{sys_}/coverM/EN/{base}P.jpg', f'https://art.gametdb.com/{sys_}/coverM/US/{base}E.jpg', f'https://art.gametdb.com/{sys_}/coverM/JA/{base}J.jpg']
    for v2 in g['versions'][1:]: out.append(f'https://art.gametdb.com/{sys_}/coverM/{v2["lang"]}/{v2["code"]}.jpg')
    return out
def fetch(g):
    p = f'{OUT}/{g["id"]}.jpg'
    if os.path.exists(p) and os.path.getsize(p) > 1000: return g['id'], 'cached', None
    for u in cands(g):
        time.sleep(0.7)
        try:
            req = urllib.request.Request(u, headers={'User-Agent': 'console-tools-game-library/1.0'})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = r.read()
                if r.headers.get_content_type() == 'image/jpeg' and len(data) > 1000:
                    open(p, 'wb').write(data); return g['id'], 'ok', u
        except Exception as e:
            continue
    return g['id'], 'missing', None
with cf.ThreadPoolExecutor(1) as ex:
    res = list(ex.map(fetch, games))
from collections import Counter
print(Counter(r[1] for r in res))
print('missing:', [r[0] for r in res if r[1] == 'missing'])
json.dump({r[0]: r[1] for r in res}, open(f'{S}/web/covers-status.json', 'w'))
