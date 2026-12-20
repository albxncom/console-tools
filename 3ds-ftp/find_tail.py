"""find_tail.py: on an iPhone hotspot only (its fixed network of at most 14 hosts, see the regex below), find the one host that
greets as an FTP server on the given port and print its address tail "A.B:PORT" on stdout, for CONSOLE_FTP_TAIL
(captured by the shell, never shown, never written). Prints only a count on stderr.
Read only: connects, reads the greeting, closes. One pass.
usage: find_tail.py stored | find_tail.py PORT   ("stored": the port of CONSOLE_FTP in the repo .env)"""
import ipaddress
import os
import re
import socket
import subprocess
import sys

if len(sys.argv) != 2 or not (sys.argv[1] == 'stored' or sys.argv[1].isdigit() and 0 < int(sys.argv[1]) < 65536):
    raise SystemExit(__doc__)
port = None
if sys.argv[1] != 'stored':
    port = int(sys.argv[1])
else:
    env = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, '.env')
    for line in open(env, encoding='utf-8'):
        if line.startswith('CONSOLE_FTP='):
            port = int(line.strip().split('=', 1)[1].rsplit(':', 1)[1])
if port is None:
    raise SystemExit('CONSOLE_FTP not set')
out = subprocess.run(['ifconfig'], capture_output=True, text=True).stdout
found = []
for ip, mask in re.findall(r'inet (172\.20\.10\.\d+) netmask (0x[0-9a-f]+)', out):
    n = ipaddress.ip_network(ip + '/' + str(bin(int(mask, 16)).count('1')), strict=False)
    if n.prefixlen < 28:
        continue
    for h in n.hosts():
        if str(h) == ip:
            continue
        try:
            s = socket.create_connection((str(h), port), timeout=1.5)
            s.settimeout(3)
            g = s.recv(64)
            s.close()
            if g.startswith(b'220'):
                found.append(h)
        except OSError:
            pass
print('hosts greeting as FTP on that port in the hotspot network: %d' % len(found), file=sys.stderr)
if len(found) != 1:
    sys.exit(2)
o = str(found[0]).split('.')
print('%s.%s:%d' % (o[2], o[3], port))
