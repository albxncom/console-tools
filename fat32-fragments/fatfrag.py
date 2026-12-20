"""Count on-disk fragments of files on a FAT32 volume by reading the raw device (read-only).

usage: sudo python3 -I fatfrag.py /dev/rdiskNs1 /roms/nds [/another/dir ...]
"""
import argparse
import struct
import sys
from array import array

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('device', help='raw device of the FAT32 partition, e.g. /dev/rdisk4s1 (macOS) or /dev/sdb1 (Linux)')
ap.add_argument('dirs', nargs='*', default=['/roms/nds'], help='folders on the volume to check (default: /roms/nds)')
args = ap.parse_args()
dirs = args.dirs
f = open(args.device, 'rb', buffering=0)

bs = f.read(512)
bps = struct.unpack_from('<H', bs, 0x0B)[0]
spc = bs[0x0D]
reserved = struct.unpack_from('<H', bs, 0x0E)[0]
nfats = bs[0x10]
fatsz = struct.unpack_from('<I', bs, 0x24)[0]
root = struct.unpack_from('<I', bs, 0x2C)[0]
data_start = reserved + nfats * fatsz
cluster_bytes = bps * spc
print(f'bytes/sector {bps}, sectors/cluster {spc} ({cluster_bytes // 1024} KB clusters), FAT {fatsz * bps / 1e6:.1f} MB, root cluster {root}')

f.seek(reserved * bps)
fat = array('I')
fat.frombytes(f.read(fatsz * bps))
if sys.byteorder != 'little':
    fat.byteswap()


def chain(first):
    out = []
    c = first
    while 2 <= c < 0x0FFFFFF8:
        out.append(c)
        c = fat[c] & 0x0FFFFFFF
    return out


def fragments(clusters):
    n = 1 if clusters else 0
    for a, b in zip(clusters, clusters[1:]):
        if b != a + 1:
            n += 1
    return n


def read_cluster(c):
    f.seek((data_start + (c - 2) * spc) * bps)
    return f.read(cluster_bytes)


def listdir(first_cluster):
    """Yields (name, first_cluster, size, is_dir) for the entries of a directory."""
    lfn = []
    for c in chain(first_cluster):
        data = read_cluster(c)
        for i in range(0, len(data), 32):
            e = data[i:i + 32]
            if e[0] == 0:
                return
            if e[0] == 0xE5:
                lfn = []
                continue
            attr = e[11]
            if attr == 0x0F:
                part = e[1:11] + e[14:26] + e[28:32]
                lfn.insert(0, part.decode('utf-16-le', 'replace'))
                continue
            if lfn:
                name = ''.join(lfn).split('\x00')[0].rstrip('￿')
            else:
                base = e[0:8].decode('latin1').rstrip()
                ext = e[8:11].decode('latin1').rstrip()
                name = base + ('.' + ext if ext else '')
            lfn = []
            if attr & 0x08:
                continue
            first = (struct.unpack_from('<H', e, 0x14)[0] << 16) | struct.unpack_from('<H', e, 0x1A)[0]
            size = struct.unpack_from('<I', e, 0x1C)[0]
            yield name, first, size, bool(attr & 0x10)


def find_dir(path):
    c = root
    for part in [p for p in path.split('/') if p]:
        hit = None
        for name, first, size, is_dir in listdir(c):
            if is_dir and name.lower() == part.lower():
                hit = first
                break
        if hit is None:
            raise SystemExit(f'folder not found: {path}')
        c = hit
    return c


for d in dirs:
    rows = []
    for name, first, size, is_dir in listdir(find_dir(d)):
        if is_dir or name.startswith('.') or name.startswith('._'):
            continue
        n = fragments(chain(first))
        rows.append((n, size, name))
    rows.sort(reverse=True)
    print(f'\n{d}: {len(rows)} files, {sum(1 for n, _, _ in rows if n == 1)} contiguous')
    for n, size, name in rows:
        print(f'{n:6d} fragments  {size / 1e6:8.1f} MB  {name[:70]}')
