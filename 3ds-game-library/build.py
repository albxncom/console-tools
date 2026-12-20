"""Merge the joined rows with the multiplayer table (tags.json in the data dir, see tags.py) into data.json, one card per game.

python3 -I build.py --data DIR
Reads web/joined.json, installed-tids.txt (title ID lows of the installed 3DS games), installed-nds.txt (installed
DS ROMs, file name without extension), list-n3ds.txt and list-nds.txt (from pick.py). Writes data.json.
"""
import argparse, json, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not add the script directory
import env, tags
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); env.add_data(ap)
S = ap.parse_args().data
tags.load(S)
rows = json.load(open(f'{S}/web/joined.json'))
installed_now = set(open(f'{S}/installed-tids.txt').read().split())
to_install = {l[8:16].lower() for l in open(f'{S}/list-n3ds.txt').read().splitlines() if l}
ds_on_card = {l for l in open(f'{S}/list-nds.txt').read().splitlines() if l}
ds_was_there = {l for l in open(f'{S}/installed-nds.txt', encoding='utf-8').read().splitlines() if l}
LANG = {'D':'DE','E':'US','J':'JA','F':'FR','I':'IT','S':'ES','K':'KO','H':'NL','R':'RU'}
# GameTDB's "3DSWare" also marks the eShop version of cartridge games, so cartridge vs. download-only comes from the
# product code (download-only CTR-N codes start with J or K) plus the titles that were download-only in Europe.
ESHOP_ONLY = {'AX8A', 'AGKP', 'BG6P', 'BHDP', 'AHBP', 'AMXP', 'BLMP', 'BCPP', 'BMMP'}
# Download-only titles that appeared on another platform first (SEGA 3D Classics, PC indies, the AA trilogy).
PORTS = {'JYRP', 'KSRP', 'JD9P', 'JVVP', 'JRXP', 'JKCE', 'JGCP', 'KFRP', 'BMMP', 'BHDP', 'BCPP'}
def origin(sys, code, typ):
    """(kind, New-3DS-only, DSi-enhanced) for one GameTDB entry."""
    if sys == 'DS': return 'Modul', False, typ == 'DSi'
    if typ.startswith('VC-'): return 'Virtual Console', False, False
    if typ in ('3DS', 'New3DS'): return 'Modul', typ == 'New3DS', False
    if code[0] in 'JK' or code in ESHOP_ONLY: return ('eShop-Port' if code in PORTS else 'eShop-Original'), False, False
    return 'Modul', False, False
GENRE_DE = {'action':'Action','adventure':'Adventure','role-playing':'Rollenspiel','rpg':'Rollenspiel','strategy':'Strategie','puzzle':'Puzzle','platformer':'Plattformer','racing':'Rennspiel','fighting':'Kampfspiel','shooter':'Shooter','simulation':'Simulation','sports':'Sport','music':'Musik','rhythm':'Rhythmus','party':'Party','board game':'Brettspiel','dungeon crawler':'Dungeon Crawler','tactical rpg':'Taktik-RPG','visual novel':'Visual Novel','life simulation':'Lebenssimulation','survival horror':'Survival Horror','stealth':'Stealth','kart racing':'Kart-Rennen','arcade':'Arcade','minigames':'Minispiele','trivia':'Quiz','pinball':'Pinball','card game':'Kartenspiel','hidden object':'Wimmelbild','point-and-click':'Point-and-Click','metroidvania':'Metroidvania','beat \'em up':'Beat \'em up','hack and slash':'Hack and Slash','tower defense':'Tower Defense','roguelike':'Roguelike','farming':'Farming','golf':'Golf','tennis':'Tennis','football':'Fussball','pet simulation':'Haustier-Sim','drawing':'Zeichnen','educational':'Lernspiel','compilation':'Sammlung','action rpg':'Action-RPG','jrpg':'JRPG','turn-based':'Rundenbasiert','real-time':'Echtzeit','3d platformer':'3D-Plattformer','2d platformer':'2D-Plattformer','exploration':'Erkundung','horror':'Horror','mystery':'Mystery','sandbox':'Sandbox','logic':'Logik'}
games = {}
for r in rows:
    t = r['tdb']; o = r['old'] or {}
    key = (r['sys'], r['code'][:3])
    code = r['code']
    lang = LANG.get(code[3], 'EN')
    v = dict(code=code, file=r['file'], size=r['size'], lang=lang, tid=r['tid'], ver=r['ver'], reg=r['reg'])
    if key in games:
        g = games[key]; g['versions'].append(v)
        if lang == 'DE': g['de'] = True
        if r['friend']: g['friend'] = True
        if r['tid']:
            if r['tid'][8:] in installed_now: g['installed'] = True
            if r['tid'][8:] in to_install: g['to_install'] = True
        else:
            if r['file'] in ds_on_card: g['to_install'] = True
            if re.sub(r'\.(nds|zip)$', '', r['file']) in ds_was_there: g['installed'] = True
        continue
    tg = tags.T.get(code[:3]); excluded = code[:3] in tags.X
    kind, new3ds, dsi = origin(r['sys'], code, t['type'])
    if r['sys'] == '3DS': local_tdb = t['players']
    else: local_tdb = max(t['multi'], t['single'])
    if tg: local = tg['local']; dl = tg['dl']; coop = tg['coop']; vs = tg['vs']; online = tg['online']; u = tg['u']; note = tg['note']
    elif excluded: local = 0; dl = False; coop = vs = False; online = None; u = False; note = ''
    else:
        local = local_tdb if local_tdb > 1 else 0
        dl = 'download' in t['wifi_feat'] and r['sys'] == 'DS' and t['single'] > 1
        coop = False; vs = local > 1; u = local > 1
        online = None
        if t['wifi'] > 1 and 'online' in t['wifi_feat']:
            online = 'wiimmfi' if r['sys'] == 'DS' else 'dead'
        note = ''
    online_label = {'public':'Pretendo: oeffentlich','tester':'Pretendo: nur Tester','dev':'Pretendo: in Arbeit','dead':'Server abgeschaltet, kein Pretendo','wiimmfi':'Wiimmfi'}.get(online)
    syn = t['syn_de'] or t['syn_en']
    genres = [GENRE_DE.get(x.lower(), x) for x in t['genre']]
    g = dict(
        id=f"{r['sys'].lower()}-{code[:3].lower()}", sys=r['sys'], code=code, tid=r['tid'],
        title=o.get('t') or t['title'] or r['hub_title'], title_en=t['title'],
        tier=o.get('tier', 'cool'), rank=o.get('rank', 999), why=o.get('why', ''), genre_de=o.get('g', ''), genres=genres,
        year=o.get('y') or t['year'], dev=t['dev'], pub=t['pub'], rating=t['rating'][1] if t['rating'] else None,
        syn=syn, syn_lang='DE' if t['syn_de'] else ('EN' if t['syn_en'] else None),
        local=local, dl=dl, coop=coop, vs=vs, online=online, online_label=online_label, mp_u=u, mp_note=note,
        friend=r['friend'], de=(lang == 'DE') or ('DE' in t['langs']), installed=((r['tid'] or '')[8:] in installed_now) if r['tid'] else (re.sub(r'\.(nds|zip)$', '', r['file']) in ds_was_there),
        to_install=((r['tid'] or '')[8:] in to_install) if r['tid'] else (r['file'] in ds_on_card),
        kind=kind, new3ds=new3ds, dsi=dsi, size=r['size'], versions=[v],
    )
    games[key] = g
out = sorted(games.values(), key=lambda g: (g['rank'], g['title']))
json.dump(out, open(f'{S}/data.json', 'w'), ensure_ascii=False)
from collections import Counter
print(len(out), 'cards;', Counter(g['sys'] for g in out)); print('tiers', Counter(g['tier'] for g in out))
print('multi versions:', [(g['title'], [v['code'] for v in g['versions']]) for g in out if len(g['versions']) > 1])
print('local mp:', sum(1 for g in out if g['local'] > 1), 'coop', sum(1 for g in out if g['coop']), 'vs', sum(1 for g in out if g['vs']), 'dl', sum(1 for g in out if g['dl']))
print('online', Counter(g['online'] for g in out)); print('uncertain:', [g['title'] for g in out if g['mp_u']])
print('syn', Counter(g['syn_lang'] for g in out)); print('no why:', sum(1 for g in out if not g['why']), 'no year:', sum(1 for g in out if not g['year']))
print('friend', Counter((g['sys'], g['friend']) for g in out)); print('installed', sum(g['installed'] for g in out), 'to_install', sum(g['to_install'] for g in out))
print('genres top:', Counter(x for g in out for x in g['genres']).most_common(40))
print('genre_de:', Counter(g['genre_de'] for g in out).most_common(60))
print('size json', len(json.dumps(out, ensure_ascii=False)))
