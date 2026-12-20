"""Read a 3DS SD card over FTP or from its mount point (read only) and write one profile document for the library page.

python3 -I card.py --data DIR [--source HOST:PORT | --source MOUNT] [--card-bytes N] PROFILE NAME CONSOLE
  e.g. card.py --data ~/games/raw/game-library me Me "New 3DS XL"                 (FTP address from CONSOLE_FTP)
       card.py --data ~/games/raw/game-library --source /Volumes/3DS me Me "New 3DS XL"

--source defaults to CONSOLE_FTP and --card-bytes to CARD_BYTES_<PROFILE> (both from the environment or the
repo's .env). The card size is the capacity FAT32 reports; without it the page lets you pick the size by hand.

Writes <data>/profiles/<profile>.json (the db document `profiles/<profile>`) and
<data>/profiles/<profile>-files.json (the raw listing). Sizes are summed file sizes, so
cluster slack is not counted.
"""
import argparse, ftplib, glob, json, os, re, sys, datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not add the script directory
import env

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); env.add_data(ap)
ap.add_argument('--source', default=env.setting('CONSOLE_FTP'), help='FTP HOST:PORT of the console, or the card\'s mount point (default: CONSOLE_FTP)')
ap.add_argument('--card-bytes', type=int, help='card capacity in bytes as FAT32 reports it (default: CARD_BYTES_<PROFILE>)')
ap.add_argument('profile', help='profile id, also the file name')
ap.add_argument('name', help='name shown on the page')
ap.add_argument('console', help='console model shown on the page')
a = ap.parse_args()
if not a.source: ap.error('give --source or set CONSOLE_FTP')
src, S, pid, name, console = a.source, a.data, a.profile, a.name, a.console
card_bytes = a.card_bytes or int(env.setting(f"CARD_BYTES_{re.sub(r'[^A-Z0-9]', '_', pid.upper())}") or 0) or None
# Known to Nintendo's title lists but apps, not games.
APPS = {'00022800': 'StreetPass Mii Plaza', '00153600': 'Nintendo Badge Arcade', '000c9b00': 'Pokemon Bank', '001a2e00': 'Swapdoodle'}

files = []
if os.path.isdir(src):
    # macOS litters a mounted card; the console never sees these
    junk = re.compile(r'(^|/)(\._|\.DS_Store$|\.Spotlight-V100(/|$)|\.fseventsd(/|$)|\.Trashes(/|$)|\.TemporaryItems(/|$))')
    for root, _, entries in os.walk(src):
        for entry in entries:
            p = '/' + os.path.relpath(os.path.join(root, entry), src)
            if not junk.search(p): files.append((p, os.path.getsize(os.path.join(root, entry))))
else:
    host, port = src.split(':')
    f = ftplib.FTP(); f.connect(host, int(port), timeout=60); f.login()
    def walk(path):
        for entry, facts in f.mlsd(path, facts=['type', 'size']):
            if entry in ('.', '..'): continue
            p = path.rstrip('/') + '/' + entry
            if facts.get('type') == 'dir': walk(p)
            elif facts.get('type') == 'file': files.append((p, int(facts.get('size', 0))))
    walk('/'); f.quit()

games = json.load(open(f'{S}/data.json'))
tid2g = {v['tid'][8:].lower(): g['id'] for g in games for v in g['versions'] if v.get('tid')}
stem = lambda n: re.sub(r'\.(nds|zip)$', '', n.rsplit('/', 1)[-1], flags=re.I)
file2g = {stem(v['file']): g['id'] for g in games if g['sys'] == 'DS' for v in g['versions']}
names = {}
for path in sorted(glob.glob(f'{S}/3dsdb/list_*.json')):
    for e in json.load(open(path)): names.setdefault(e['TitleID'][8:].lower(), e['Name'])

TITLE = re.compile(r'/Nintendo 3DS/[^/]+/[^/]+/title/(0004000[0e]|0004008c)/([0-9a-f]{8})/')
apps_on_card = {m.group(2) for p, _ in files if (m := TITLE.match(p)) and m.group(1) == '00040000'}
installed, extra, unknown = {}, {}, {}
b3 = bd = 0
for p, s in files:
    m = TITLE.match(p)
    if m:
        low = m.group(2); gid = tid2g.get(low)
        if gid and low in apps_on_card: installed[gid] = installed.get(gid, 0) + s; b3 += s
        elif (gid or low in names) and low not in APPS:
            # a game outside the library, or the update/DLC of a game that is not installed (a cartridge)
            key = (names.get(low) or next(g['title'] for g in games if g['id'] == gid)).replace('™', '')
            if low not in apps_on_card and not key.endswith('Update'): key += ': Update'
            extra[key] = extra.get(key, 0) + s; b3 += s
        else: unknown[low] = unknown.get(low, 0) + s
    elif p.startswith('/roms/nds/'):
        gid = file2g.get(stem(p)) if p.lower().endswith('.nds') else None
        if gid: installed[gid] = installed.get(gid, 0) + s
        bd += s                                  # ROMs, saves and anything else in the DS folder
total = sum(s for _, s in files)
doc = dict(name=name, console=console, card_bytes=card_bytes, scanned=datetime.date.today().isoformat(),
           used_bytes=total, b3ds=b3, bds=bd, other_bytes=total - b3 - bd, installed=installed,
           extra=[{'name': k, 'bytes': v} for k, v in sorted(extra.items(), key=lambda x: -x[1])])
os.makedirs(f'{S}/profiles', exist_ok=True)
json.dump(doc, open(f'{S}/profiles/{pid}.json', 'w'), ensure_ascii=False, indent=1)
json.dump(files, open(f'{S}/profiles/{pid}-files.json', 'w'), ensure_ascii=False)
gb = lambda b: f'{b / 1e9:.2f} GB'
print(len(files), 'files,', gb(total), 'used; 3DS', gb(b3), 'DS', gb(bd), 'other', gb(total - b3 - bd))
print('library titles installed:', sum(1 for k in installed if k.startswith('3ds-')), '3DS,', sum(1 for k in installed if k.startswith('ds-')), 'DS')
print('outside the library:', {k: gb(v) for k, v in extra.items()})
print('counted as other (apps, homebrew):', {APPS.get(k) or names.get(k) or k: gb(v) for k, v in unknown.items()})
