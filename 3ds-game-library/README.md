# 3ds-game-library

Builds a single-page library of the 3DS and DS games you own (a ROM and CIA collection, e.g. on a home server), for choosing what goes onto a 3DS SD card: covers, genres, local multiplayer, Download Play, online status (Pretendo, Wiimmfi), whether a friend has the game, and a storage bar that shows what is on the card and what a change would need. The page copy is German. Stdlib only, Python 3.8+.

## Data dir

Nothing the scripts read or write lives in this folder. Every script takes `--data DIR`; without it they use `GAME_LIBRARY_DATA` from the environment or from the repo's `.env` (see `../.env.example`).

| Path in the data dir | What | Written by |
| --- | --- | --- |
| `web/hub-n3ds.json`, `web/hub-nds.json` | your collection: the CIAs as `[{"name", "size"}]` and the DS ROMs as `{"games": [{"name", "file", "size"}]}`; `name` is the name of the `.nds` on an SD card: that of the library file, for a zip with `.nds` in place of `.zip`; `size` is that of the ROM, unpacked. The two file names come from the server that once wrote them; lists saved back then still load | `lists.py` |
| `web/n3ds-rows.json`, `web/nds-codes.json` | title IDs and game codes of your collection | you (export from your collection) |
| `gametdb/3dstdb.xml`, `gametdb/dstdb.xml` | [GameTDB](https://www.gametdb.com) databases | you (download) |
| `3dsdb/list_*.json` | 3DS title lists per region (3dsdb format: `TitleID`, `Name`, `Product Code`, `Publisher`) | you (download) |
| `old/games.json` | optional earlier hand-made list (`p`, `code`, `t`, `tier`, `rank`, `why`, `g`, `y`) | you |
| `n3ds-codes.txt`, `ds-files.txt` | a friend's card: `<title ID low>\|<code>\|<name>` lines, and DS ROM file names | you |
| `picks.json` | the wish list for `pick.py`: `{"3ds": {"<title ID low>": "<name>"}, "ds": ["<ROM name prefix>"]}` | you |
| `installed-tids.txt`, `installed-nds.txt` | what is installed now: 3DS title ID lows, DS ROM names without extension | you |
| `list-n3ds.txt`, `list-nds.txt` | the picked CIAs and ROMs | `pick.py` |
| `web/joined.json` | collection joined with GameTDB, the old list and the friend's card | `join.py` |
| `tags.json` | hand-kept multiplayer table, see `tags.example.json` | you |
| `data.json` | one card per game | `build.py` |
| `covers/<id>.jpg`, `web/covers-status.json` | cover cache | `covers.py` |
| `profiles/<id>.json`, `profiles/<id>-files.json` | card state of one profile, and the raw file listing | `card.py` |
| `pocket-library.html` | the finished page | `render.py` |

## Usage

```sh
D=/path/to/game-library-data
python3 -I lists.py  --data "$D" /path/to/library   # -> web/hub-n3ds.json, web/hub-nds.json, prints what it left out
python3 -I pick.py   --data "$D"     # optional: picked titles -> list-n3ds.txt, list-nds.txt
python3 -I join.py   --data "$D"     # -> web/joined.json, prints what did not match
python3 -I build.py  --data "$D"     # -> data.json, prints counts
python3 -I covers.py --data "$D"     # -> covers/ (slow on purpose: one request every 0.7 s)
python3 -I render.py --data "$D"     # -> pocket-library.html
```

The library folder of `lists.py` is any local path or mounted share with `n3ds/` (`.cia` files) and `nds/` (`.nds` files, or `.zip` files with one `.nds` each) in it, without subfolders; it is only read. A zip whose game is also there as `.nds` and a damaged zip are left out and named in the output. If a folder cannot be read, the old lists stay. `python3 -I test_lists.py` tests it.

`map.py --data "$D" TIDS_FILE` prints the 3dsdb names for a list of title ID lows, handy when you read title IDs off a card.

The multiplayer knowledge that GameTDB lacks or gets wrong is hand-kept in `tags.json` in the data dir, keyed by the region-free three-letter game code; `tags.py` loads it. `tags.example.json` shows the shape (`tags`: per code `local`, `dl`, `coop`, `vs`, `online`, `u`, `note`; `exclude`: codes GameTDB wrongly lists as multiplayer). Copy it to the data dir and fill it with your own games; without the file `build.py` prints one line to stderr and uses an empty table.

## Card state (profiles)

`card.py` reads a 3DS SD card, read only, and writes a profile document: which library games are installed and how much space they take, what else is on the card (games outside the library, updates and DLC for cartridges), and the totals for 3DS, DS and other.

```sh
# over FTP (e.g. ftpd on the console); the address comes from CONSOLE_FTP or --source HOST:PORT
python3 -I card.py --data "$D" me Me "New 3DS XL"
# or from the mounted card
python3 -I card.py --data "$D" --source /Volumes/3DS me Me "New 3DS XL"
```

The card capacity (as FAT32 reports it, in bytes) comes from `--card-bytes` or `CARD_BYTES_<PROFILE>` (profile id upper-cased, e.g. `CARD_BYTES_ME`); without it the page lets you pick the card size by hand.

The page keeps profiles and per-profile changes in a small database when it is hosted somewhere that provides one (`window.claude.use('db')`: collections `profiles` and `picks`); `profiles/<id>.json` is the document to write there. Without a database the profile switch falls back to the profiles in the data dir, and changes last until the page is reloaded.
