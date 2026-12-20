# 3ds-twlbg-wide

Archive: kept for reference, not maintained and not installed anywhere. MIT, see [LICENSE](LICENSE).

Adds a third display mode to DS mode on a hacked 3DS: rows unscaled (192 lines), top screen stretched wide for games that run with a widescreen cheat.

| Held at launch | Picture |
| --- | --- |
| nothing | scaled 4:3, as stock |
| START | 1:1, as stock |
| SELECT | rows 1:1, top screen 320 x 192 wide, bottom screen 256 x 192 |

Parked. Built and tested in an emulator; on the one console it was tried on (New 3DS XL, 2026-11-11) the mode came up, but the bottom screen, touch, sleep and proportions were not checked point by point. One target: TWL_FIRM v10962 on a New 3DS.

## How it works

Widescreen in DS mode has two halves. The game half is a per-game cheat that makes the game render a wider view squeezed into its 256 columns; nds-bootstrap applies it and the cheats ship with TWiLight Menu++ (`widescreen.pck`). The display half stretches the picture back out; that is TwlBg, the module inside TWL_FIRM that drives the screens in DS mode. This repo patches the display half only.

There is no TwlBg source to fork: it is Nintendo's binary and it is not in this repo. The tools take the module from your own console, patch it, and write a complete `TwlBg.cxi`, which Luma3DS loads from `/luma/sysmodules/` when "Enable loading external FIRMs and modules" is on. Deleting that file undoes everything.

The picture cannot be pixel-perfect in both directions: a DS game renders 256 columns, so widescreen always means stretching them. This mode keeps every row as it is and resamples only the columns, 4 source pixels to 5, with Nintendo's own filter. 320 x 192 is 5:3, about 4% wider than the 16:10 the cheats aim at.

What the patch changes and why is in [docs/findings.md](docs/findings.md).

## Build

Everything the tools read or write (your dump, the built modules) lives in a data dir outside the repo: pass it to the scripts, or set `TWLBG_WIDE_DATA` in the environment or in the repo's `.env` (see `../.env.example`).

```sh
DATA=/path/to/twlbg-wide-data

# 1. your own stock TwlBg, from a GodMode9 SysNAND backup (or --firm with a decrypted TWL_FIRM)
uv run --no-project --with pyctr -- python -I tools/extract_twlbg.py --nand <sysnand.bin> --boot9 <boot9.bin> --out "$DATA/dumps"

# 2. the patched module, plus the emulator tests
sh test.sh "$DATA"              # writes $DATA/out/wide/TwlBg.cxi and $DATA/out/wide-sharp/TwlBg.cxi

# optional: the unpatched module in the same uncompressed layout, to test the delivery alone
python3 -I twlbg.py repack "$DATA/dumps/TwlBg.cxi" "$DATA/out/stock/TwlBg.cxi"

# optional: reassemble cave/wide.S (docker, devkitARM) and compare with the committed cave/ files
sh assemble.sh "$DATA"          # writes $DATA/out/asm/
```

The build refuses a TwlBg it has no target for. Never commit the dump or the built modules: they contain Nintendo's code.

## Install

1. Copy `$DATA/out/wide/TwlBg.cxi` to `sd:/luma/sysmodules/TwlBg.cxi`.
2. In the Luma configuration (hold SELECT while powering on), turn on "Enable loading external FIRMs and modules".
3. For each game that should run wide, turn on its widescreen cheat. With a forwarder from the HOME Menu: hold Y at the white screen and set Widescreen to On. No `Widescreen.cxi` may exist in `sd:/_nds/ntr-forwarder/` or `sd:/_nds/TWiLightMenu/TwlBg/`, otherwise the forwarder swaps files and reboots.
4. Launch the game and hold SELECT.

## Layout

```
twlbg.py                 find TwlBg in a FIRM, unpack its code, repack a CXI
twlbg-wide.py            the patch records and the build (--data DIR, or STOCK.cxi OUT.cxi)
cave/wide.S              the four added routines; wide.bin and wide.syms are the assembled result the build reads
assemble.sh              reassembles cave/wide.S with devkitARM (docker) and compares with the committed files
tools/extract_twlbg.py   stock TwlBg from a NAND backup or a decrypted TWL_FIRM
tests/emulate.py         emulator tests against the stock code of the same dump
test.sh                  build and test
docs/findings.md         how TwlBg sets up the display, the patch, open questions
```

## Credits

- TWPatch by Sono showed that TwlBg can be patched for widescreen and where the relevant setup lives.
- Luma3DS (`copyKip` in `arm9/source/firm.c`) is the reference for the uncompressed module layout.
- libn3ds documents the capture and scaler hardware (`lgycap.h`).
