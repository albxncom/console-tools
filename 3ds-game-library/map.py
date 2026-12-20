"""Print the 3dsdb names (all regions) for a list of 3DS title ID lows, one per line or whitespace separated.

python3 -I map.py --data DIR TIDS_FILE    (reads 3dsdb/list_*.json from the data dir)
"""
import argparse, json, sys, glob, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not add the script directory
import env
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); env.add_data(ap)
ap.add_argument('tids', metavar='TIDS_FILE'); a = ap.parse_args()
db = {}
for f in sorted(glob.glob(a.data + '/3dsdb/list_*.json')):
    region = os.path.basename(f)[5:7]
    for e in json.load(open(f)):
        db.setdefault(e['TitleID'].upper(), []).append((region, e['Name'], e.get('Product Code', ''), e.get('Publisher', '')))
for low in open(a.tids).read().split():
    tid = ('00040000' + low).upper()
    hits = db.get(tid)
    if hits:
        names = ' | '.join(f"{r}: {n} [{p}] ({pub})" for r, n, p, pub in hits)
        print(f"{low}  {names}")
    else:
        print(f"{low}  ??? not in 3dsdb")
