#!/bin/sh
# Reassemble cave/wide.S with devkitARM and compare with the committed cave/wide.bin (byte for byte) and
# cave/wide.syms (routine offsets the records in twlbg-wide.py branch to). Exits non-zero on any difference.
# Needs docker; writes only to DATA_DIR/out/asm/. After changing the source, copy the fresh files from there into cave/.
# Usage: sh assemble.sh [DATA_DIR]   (default: TWLBG_WIDE_DATA from the environment, then ../.env)
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
DATA=${1:-${TWLBG_WIDE_DATA:-$(sed -n 's/^TWLBG_WIDE_DATA=//p' "$HERE/../.env" 2>/dev/null | tr -d "\"'")}}
[ -n "$DATA" ] || { echo "usage: sh assemble.sh DATA_DIR (or set TWLBG_WIDE_DATA)" >&2; exit 2; }
ASM=$DATA/out/asm
BASE=0x301948
rm -rf "$ASM"
mkdir -p "$ASM"

docker run --rm --network none --platform linux/amd64 -v "$HERE/cave":/c:ro -v "$ASM":/a -w /c devkitpro/devkitarm:latest sh -euc "
P=/opt/devkitpro/devkitARM/bin/arm-none-eabi-
\${P}as -march=armv6k -o /a/wide.o wide.S
\${P}ld -Ttext=$BASE -e buttons -o /a/wide.elf /a/wide.o
\${P}objcopy -O binary -j .text /a/wide.elf /a/wide.bin
\${P}nm /a/wide.elf > /a/wide.nm
"

python3 -I -B - "$HERE/cave" "$ASM" "$BASE" <<'EOF'
import json, sys
from pathlib import Path
cave, asm, base = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3], 16)
names = ("buttons", "capture", "gl_sizes", "top_window", "kernel")
nm = {f[2]: int(f[0], 16) for f in (line.split() for line in open(asm / "wide.nm")) if len(f) == 3}
fresh = {k: nm[k] - base for k in names}
(asm / "wide.syms").write_text(json.dumps(fresh))
fails = 0
for name, same in (
    ("cave/wide.bin", (cave / "wide.bin").exists() and (cave / "wide.bin").read_bytes() == (asm / "wide.bin").read_bytes()),
    ("cave/wide.syms", (cave / "wide.syms").exists() and json.loads((cave / "wide.syms").read_text()) == fresh),
):
    fails += not same
    print(f"{'same' if same else 'DIFFERS'}  {name}")
print("RESULT:", "OK" if not fails else f"{fails} DIFFERENCES")
sys.exit(1 if fails else 0)
EOF
