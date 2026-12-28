# 3ds-checkpoint-ds-saves

A script for [Checkpoint](https://github.com/BernardoGiordano/Checkpoint) on a hacked 3DS that backs up the DS saves of [TWiLight Menu++](https://github.com/DS-Homebrew/TWiLightMenu). It uploads every file of the save folder, one by one, into a dated folder on the WebDAV server Checkpoint's own `webdav` script is set up for. DS games started through TWiLight Menu++ are not titles in Checkpoint, so its own backup does not see their saves.

- No title is selected and nothing is typed, except the vault's passphrase if you set one.
- Each run uploads everything into a new folder. No complete backup is ever replaced or deleted, so remove old ones on the server yourself. Only the unfinished folder of a cancelled or failed run is removed, by the next run.
- It never changes the saves: the save folder and the login are only read, and the script writes no file of its own on the card. (Checkpoint keeps its usual log there.)

## What you need

- Checkpoint 5.3.0 (the version this was written and checked against).
- The bundled `webdav` script set up once: Checkpoint, SELECT, Scripts, `webdav`, enter the server. That writes the encrypted `config/webdav.vault`, which this script opens. Without it, the script tells you to do that first.
- Wi-Fi, and a WebDAV server that can rename a folder (`MOVE`).

## Install

Copy `ds-saves.c` to `/3ds/Checkpoint/scripts/universal/ds-saves.c` on the SD card and restart Checkpoint.

The save folder is `/roms/nds/saves`. If your DS ROMs live elsewhere, change `SAVES_DIR` at the top of `ds-saves.c` to the `saves` folder beside them.

## Use

Checkpoint, SELECT, Scripts, `ds-saves`, confirm. For each file the top screen gets a line when its upload starts, like `3/30 Mario Kart DS (Europe)`. Names are shown without `.sav` and cut to 45 characters, ending in `...`. The bottom screen shows the same name with the progress. After each upload the size on the server is compared with the one on the card.

The last line is the outcome: the number of files, their size and the folder on the server. That line and every failed file with its full name also go into Checkpoint's log in `/3ds/Checkpoint/logs/`.

If a file fails, the run goes on with the next one; after three failures in a row it stops.

Hold B to cancel. Checkpoint then ends the script at once and prints the line of the script it was at, with `aborted by user`: that is not an error, and a script cannot change it. The next run removes the unfinished folder.

## Where the saves land

```
<base URL>/Checkpoint/3ds-twilight/<YYYYMMDD-HHMMSS>/
```

While a run is going, the folder is called `<YYYYMMDD-HHMMSS>-incomplete`. It gets its final name only when every file is there with the right size. A folder that keeps `-incomplete` is from a run that failed or was cancelled: files are missing, or the last one may be cut off.

Each run starts by removing those folders and prints `removed unfinished run <YYYYMMDD-HHMMSS>` for each. Only a folder directly in `3ds-twilight/` whose name is exactly a date, a time and `-incomplete` is removed; to keep one, rename it. If that fails, a line says so and the backup goes on. So do not run the script on two consoles with the same server at the same time: the second would remove the folder the first is still filling.

The folder is beside those of the `webdav` script (`Checkpoint/3ds`, `Checkpoint/switch`), so its own lists do not show these backups. Date and time come from the console's clock. Subfolders of the save folder are kept, empty ones are left out.

## Restore by hand

1. Download the `.sav` file you want from a folder without `-incomplete`.
2. Close TWiLight Menu++ and copy the current save on the SD card somewhere safe.
3. Copy the downloaded file into `/roms/nds/saves` on the card, under exactly the same name.

## Check a change

Checkpoint ships a syntax check for scripts: in a clone of Checkpoint (tag `v5.3.0`, with submodules) run its `tools/scriptlint.sh /path/to/ds-saves.c`. It finds syntax errors only; a wrong name or argument shows up when the line runs on the console.

## License

GPL-3.0, see [`LICENSE`](LICENSE): the functions for the login and WebDAV are adapted from Checkpoint's `webdav.c`, Copyright (C) 2017-2026 Bernardo Giordano, FlagBrew.
