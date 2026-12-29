"""Tiny FTP helper for the console's ftpd. Reads CONSOLE_FTP (HOST:PORT) from the repo .env; never prints it.
usage: ftpx.py ls PATH | names PATH | folders PATH | exists REMOTE | get REMOTE LOCAL | mirror REMOTE_DIR LOCAL_DIR | put LOCAL REMOTE | rm REMOTE | mkdir REMOTE | rmdir REMOTE | size REMOTE"""
import sys, os, re, ftplib, unicodedata
ENV = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, '.env')
ARGS = {'ls': 1, 'names': 1, 'folders': 1, 'exists': 1, 'get': 2, 'mirror': 2, 'put': 2, 'rm': 1, 'mkdir': 1, 'rmdir': 1, 'size': 1}
if len(sys.argv) < 2 or ARGS.get(sys.argv[1]) != len(sys.argv) - 2: raise SystemExit(__doc__)
# ftpd's LIST row: type and permissions, links, owner, group, size, month, day, year or time, one space, the bare name
ROW = re.compile(r'([-d])[-rwx]{9} +\d+ +\S+ +\S+ +(\d+) +[A-Z][a-z]{2} +\d{1,2} +(?:\d{4}|\d\d:\d\d) (.+)')
def tail_addr(t):
    """CONSOLE_FTP_TAIL="A.B:PORT": the last two numbers of the console's address as the owner names them. The full
    host is built from the one network of this Mac that can hold it; it is never written or printed."""
    import re, subprocess, ipaddress
    ab, port = t.rsplit(':', 1); a, b = (int(x) for x in ab.split('.'))
    hosts = []
    for ip, mask in re.findall(r'inet (\d+\.\d+\.\d+\.\d+) netmask (0x[0-9a-f]+)', subprocess.run(['ifconfig'], capture_output=True, text=True).stdout):
        if ip.startswith('127.'): continue
        n = ipaddress.ip_network(ip + '/' + str(bin(int(mask, 16)).count('1')), strict=False)
        h = ipaddress.ip_address((int(n.network_address) & 0xFFFF0000) | (a << 8) | b)
        if h in n and str(h) != ip: hosts.append(str(h))
    if len(set(hosts)) != 1: raise SystemExit('the address tail fits %d of this Mac\'s networks, need exactly one' % len(set(hosts)))
    return hosts[0], int(port)
def addr():
    if os.environ.get('CONSOLE_FTP_TAIL'): return tail_addr(os.environ['CONSOLE_FTP_TAIL'])
    for line in open(ENV, encoding='utf-8'):
        if line.startswith('CONSOLE_FTP='):
            h, p = line.strip().split('=', 1)[1].rsplit(':', 1)
            return h, int(p)
    raise SystemExit('CONSOLE_FTP not set')
def connect():
    h, p = addr()
    f = ftplib.FTP(); f.connect(h, p, timeout=20); f.login(); return f
def listing(f, path):
    rows = []; f.retrlines('LIST ' + path, rows.append); return rows
def parse(row):
    parts = row.split(None, 8)
    return parts[0].startswith('d'), int(parts[4]) if parts[4].isdigit() else 0, parts[8]
def names(f, path, types='-d'):
    """[(size, name)] of a folder; types 'd': only the folders in it. One row in any other form ends the run
    with code 3: no name is guessed."""
    rows = [ROW.fullmatch(row) for row in listing(f, path)]
    if None in rows: print('the listing holds a row that cannot be read as a name', file=sys.stderr); sys.exit(3)
    return [m.group(2, 3) for m in rows if m[1] in types]
def exists(f, remote):
    """True if the folder lists the name (capitals and the two Unicode spellings of an accent do not count as a
    difference: FAT ignores case) or if the console itself finds a file under it (SIZE)."""
    folder, _, name = remote.rpartition('/')
    def key(n): return unicodedata.normalize('NFC', n).lower()
    if key(name) in [key(n) for _, n in names(f, folder or '/')]: return True
    f.voidcmd('TYPE I')
    try: f.sendcmd('SIZE ' + remote)
    except ftplib.error_perm as e:
        if str(e).startswith('550'): return False
        raise
    return True
def mirror(f, remote, local):
    os.makedirs(local, exist_ok=True); n = 0
    for row in listing(f, remote):
        isdir, size, name = parse(row)
        if name in ('.', '..'): continue
        r = remote.rstrip('/') + '/' + name; l = os.path.join(local, name)
        if isdir: n += mirror(f, r, l)
        else:
            with open(l, 'xb') as out: f.retrbinary('RETR ' + r, out.write)
            assert os.path.getsize(l) == size, (r, size, os.path.getsize(l)); n += 1
    return n
cmd = sys.argv[1]; f = connect()
if cmd == 'ls':
    for row in listing(f, sys.argv[2]): print(row)
elif cmd == 'names':
    for size, name in names(f, sys.argv[2]): print(size, name)
elif cmd == 'folders':
    for _, name in names(f, sys.argv[2], 'd'): print(name)
elif cmd == 'exists':
    print('yes' if exists(f, sys.argv[2]) else 'no')
elif cmd == 'get':
    with open(sys.argv[3], 'xb') as out: f.retrbinary('RETR ' + sys.argv[2], out.write)
    print('got', os.path.getsize(sys.argv[3]), 'bytes')
elif cmd == 'mirror':
    print('files:', mirror(f, sys.argv[2], sys.argv[3]))
elif cmd == 'put':
    with open(sys.argv[2], 'rb') as src: f.storbinary('STOR ' + sys.argv[3], src)
    print('put ok')
elif cmd == 'rm':
    print(f.delete(sys.argv[2]))
elif cmd == 'mkdir':
    print(f.mkd(sys.argv[2]))
elif cmd == 'rmdir':    # an empty folder only (the server refuses otherwise)
    print(f.rmd(sys.argv[2]))
elif cmd == 'size':
    f.voidcmd('TYPE I'); print(f.size(sys.argv[2]))
f.quit()
