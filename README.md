# console-tools

Small tools for game consoles and emulation setups. Each folder stands alone: its own README, no dependencies between folders, Python 3 stdlib unless the README says otherwise.

| Folder | Console | Purpose |
| --- | --- | --- |
| [`3ds-checkpoint-ds-saves/`](3ds-checkpoint-ds-saves/) | 3DS, DS | Checkpoint script that uploads the DS saves of TWiLight Menu++ into a dated folder on a WebDAV server. GPL-3.0. |
| [`3ds-ftp/`](3ds-ftp/) | 3DS | FTP helpers for the console's ftpd: list, fetch and send files, back up and restore the badge extdata, deliver files as new ones, every file read back by hash, address never printed. |
| [`3ds-game-library/`](3ds-game-library/) | 3DS, DS | Build a web page of your 3DS and DS games (covers, multiplayer, online status) and scan a 3DS SD card for what is installed and how much space is left. |
| [`3ds-home-layout/`](3ds-home-layout/) | 3DS | Write planned HOME Menu layouts (series banners, folders with stickers) into the saved layout slots over FTP or into the active layout on the SD card, append and merge badge sets, and generate the plans for a new round of games. GPL-3.0. |
| [`3ds-install/`](3ds-install/) | 3DS | Find one game file (`.cia`) by name, serve it on the home network while it installs, and print the QR code for FBI's Remote Install. Needs uv. |
| [`3ds-title-cleaner/`](3ds-title-cleaner/) | 3DS | Homebrew app that deletes a list of installed SD titles, only where the product code matches, only after confirming. |
| [`3ds-twlbg-wide/`](3ds-twlbg-wide/) | 3DS | Archive: TwlBg patch that adds a wide 1:1 display mode to DS mode. |
| [`esde-sync/`](esde-sync/) | any (ES-DE) | Keep [ES-DE](https://es-de.org) in sync with the actual ROM files: verify custom collections and `gamelist.xml` paths (with fuzzy-match fixes), and build custom collections from a search. |
| [`fat32-fragments/`](fat32-fragments/) | any (FAT32 card) | Count the on-disk fragments of the files in folders of a FAT32 card. |

Save editing (Pokémon Crystal party and DVs) is not part of this repo; it lives in a separate project, memcard.

## Quick start

```bash
# ES-DE: verify gamelists against the ROM folder and fix broken paths
python3 esde-sync/verify_gamelists.py --esde-dir /path/to/ES-DE --roms-dir /path/to/ROMs --replace
```

See each folder's README for all options.

## Data and settings

Code, READMEs and tests live here; nothing a tool reads or writes does. Tools that work on files take `--data DIR`, a folder of your own outside the repo (dumps, caches, outputs). Personal settings (data dirs, console address, card size) go into a `.env` at the repo root: copy [`.env.example`](.env.example) to `.env` and fill it in. `.env` is ignored by git; the environment wins over `.env`, and command-line flags win over both.

Never commit console keys or dumps (boot9, movable.sed, OTP, NAND, saves), Nintendo code or modules, or game art.

## License

MIT, see [`LICENSE`](LICENSE), except folders with their own license file: [`3ds-home-layout/`](3ds-home-layout/) is GPL-3.0 because it vendors 3DSort, with save3ds under MIT or Apache-2.0; [`3ds-checkpoint-ds-saves/`](3ds-checkpoint-ds-saves/) is GPL-3.0 because it adapts functions of Checkpoint; [`3ds-twlbg-wide/`](3ds-twlbg-wide/) has its own MIT license.
