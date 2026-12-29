"""Join the lists of your collection with GameTDB, the old game list and the friend's card into web/joined.json.

python3 -I join.py --data DIR
Reads gametdb/3dstdb.xml and dstdb.xml, old/games.json, n3ds-codes.txt and ds-files.txt (the friend's card),
web/n3ds-rows.json, web/hub-nds.json and web/nds-codes.json. Prints the matches that need a look.
"""
import argparse, json, re, sys, unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not add the script directory
import env
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); env.add_data(ap)
S = ap.parse_args().data

def norm(s):
    s = unicodedata.normalize('NFKD', s); s = ''.join(c for c in s if not unicodedata.combining(c))
    s = s.lower(); s = re.sub(r'\.(nds|zip|cia)$', '', s); s = re.sub(r'^\d{4} - ', '', s)
    s = re.sub(r'\([^)]*\)', '', s); s = s.replace('&', ' and ')
    s = re.sub(r'\b(the|a|an)\b', ' ', s)
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()

def load_tdb(path):
    db = {}
    for g in ET.parse(path).getroot().iter('game'):
        gid = g.findtext('id') or ''
        loc = {l.get('lang'): l for l in g.findall('locale')}
        def txt(lang, tag):
            l = loc.get(lang); return (l.findtext(tag) or '').strip() if l is not None else ''
        d = g.find('date'); wifi = g.find('wi-fi'); inp = g.find('input'); rating = g.find('rating')
        db[gid] = dict(
            id=gid, name=g.get('name'), region=g.findtext('region'), type=(g.findtext('type') or '').strip(), langs=(g.findtext('languages') or '').split(','),
            title=txt('EN','title') or txt('DE','title') or txt('JA','title'),
            title_de=txt('DE','title'),
            syn_en=txt('EN','synopsis'), syn_de=txt('DE','synopsis'),
            dev=(g.findtext('developer') or '').strip(), pub=(g.findtext('publisher') or '').strip(),
            year=int(d.get('year')) if d is not None and d.get('year') else None,
            genre=[x.strip() for x in (g.findtext('genre') or '').split(',') if x.strip()],
            rating=(rating.get('type'), rating.get('value')) if rating is not None else None,
            wifi=int(wifi.get('players') or 0) if wifi is not None else 0,
            wifi_feat=[f.text for f in wifi.findall('feature')] if wifi is not None else [],
            players=int(inp.get('players') or 0) if inp is not None and inp.get('players') else 0,
            multi=int(inp.get('players-multi-cart') or 0) if inp is not None and inp.get('players-multi-cart') else 0,
            single=int(inp.get('players-single-cart') or 0) if inp is not None and inp.get('players-single-cart') else 0,
        )
    return db

tdb3 = load_tdb(f'{S}/gametdb/3dstdb.xml'); tdbD = load_tdb(f'{S}/gametdb/dstdb.xml')
print('tdb sizes', len(tdb3), len(tdbD))

def lookup(db, code):
    if code in db: return db[code], 'exact'
    pre = code[:3]
    cands = [v for k, v in db.items() if k[:3] == pre and len(k) == 4]
    for r in 'PEJADFISUKX':
        for c in cands:
            if c['id'][3] == r: return c, 'prefix'
    return None, None

old = json.load(open(f'{S}/old/games.json'))
old_by_code = {g['code']: g for g in old if g.get('code')}
old_by_pre = {}
for g in old:
    if g.get('code'): old_by_pre.setdefault((g['p'], g['code'][:3]), g)
old_by_title = {(g['p'], norm(g['t'])): g for g in old}
def old_match(p, code, title):
    g = old_by_code.get(code)
    if g and g['p'] == p: return g, 'code'
    g = old_by_pre.get((p, code[:3]))
    if g: return g, 'prefix'
    g = old_by_title.get((p, norm(title)))
    if g: return g, 'title'
    return None, None

friend3 = {l.split('|')[0] for l in open(f'{S}/n3ds-codes.txt').read().splitlines() if l}
friendD = {norm(l) for l in open(f'{S}/ds-files.txt').read().splitlines() if l}

rows = []
for r in json.load(open(f'{S}/web/n3ds-rows.json')):
    t, how = lookup(tdb3, r['code'])
    o, ohow = old_match('3DS', r['code'], r['title'])
    rows.append(dict(sys='3DS', code=r['code'], tid=r['tid'], file=r['file'], size=r['size'], hub_title=r['title'],
                     tdb=t, tdb_how=how, old=o, old_how=ohow, friend=r['tid'][8:] in friend3, reg=r['reg'], typ=r['typ'], ver=r['ver']))
nds_hub = {g['file']: g for g in json.load(open(f'{S}/web/hub-nds.json'))['games']}
for r in json.load(open(f'{S}/web/nds-codes.json')):
    if r['file'] not in nds_hub: print('skip (not in hub list):', r['file']); continue
    t, how = lookup(tdbD, r['code'])
    base = re.sub(r'^\d{4} - ', '', re.sub(r'\.(nds|zip)$', '', r['file']))
    o, ohow = old_match('DS', r['code'], base.split(' (')[0])
    rows.append(dict(sys='DS', code=r['code'], tid=None, file=r['file'], size=nds_hub[r['file']]['size'], hub_title=base,
                     tdb=t, tdb_how=how, old=o, old_how=ohow, friend=norm(r['file']) in friendD, reg=None, typ=r['title'], ver=None))

json.dump(rows, open(f'{S}/web/joined.json','w'), ensure_ascii=False)
from collections import Counter
print(Counter((r['sys'], r['tdb_how']) for r in rows)); print(Counter((r['sys'], r['old_how']) for r in rows))
print('friend:', Counter((r['sys'], r['friend']) for r in rows))
print('\n--- no GameTDB:'); [print(' ', r['sys'], r['code'], r['hub_title']) for r in rows if not r['tdb']]
print('\n--- no old artifact match:'); [print(' ', r['sys'], r['code'], r['hub_title']) for r in rows if not r['old']]
print('\n--- MULTIPLAYER per GameTDB (sys code | title | players | wifi feats | tier | friend):')
for r in rows:
    t = r['tdb']
    if not t: continue
    lp = t['players'] if r['sys']=='3DS' else f"{t['multi']}/{t['single']}"
    if (r['sys']=='3DS' and t['players']>1) or (r['sys']=='DS' and (t['multi']>1 or t['single']>1)) or t['wifi']>0:
        print(f"  {r['sys']} {r['code']} | {t['title'][:42]:42} | {lp:>5} | wifi {t['wifi']} {','.join(t['wifi_feat'])} | {(r['old'] or {}).get('tier','-'):9} | {'F' if r['friend'] else ''}")
