# 3ds-install

Install a 3DS game from your computer without copying it to the SD card first: one command finds a `.cia` by name in a folder, serves that one file on the home network for as long as the install runs, and prints the QR code that FBI's Remote Install scans. Nothing keeps running afterwards.

## Usage

```sh
uv run 3ds-install/install.py --dir ~/cias star farm
```

1. The script prints the QR code and the address below it, for example `http://192.168.1.20:50123/Star%20Farm.cia`.
2. On the console, open FBI, choose Remote Install, then Scan QR Code.
3. The script ends by itself 10 seconds after the console has taken the whole file.

This folder runs with `uv run` instead of `python3 -I`: it needs one package, [segno](https://github.com/heuer/segno), for the QR code. It is declared at the top of the script, and [uv](https://docs.astral.sh/uv/) fetches it at the first run; there is no install step.

## Choosing the game

- A file matches when its name ends in `.cia` and holds every word, case ignored. Subfolders and dotfiles are not looked at.
- Exactly one match is served. With several the matches are listed and nothing is served: add a word.
- Without a word every CIA of the folder is listed.

The folder comes from `--dir`, then `N3DS_LIBRARY_DIR` in the environment, then the `.env` at the repo root (see [`.env.example`](../.env.example)).

## Options

| Option | Meaning |
| --- | --- |
| `--dir DIR` | The folder of CIAs. |
| `--host IP` | The address of this computer to serve on. Default: the one it uses for its default route. |
| `--port N` | Default: a free port, picked by the system. |
| `--wait MIN` | End after this many minutes without a request. Default: 15. |
| `--keep` | Serve until Ctrl-C, whatever was delivered and however long nobody asks. |
| `--png FILE` | Also write the QR code as a PNG of at least 600 pixels a side. |
| `--open` | Also open the QR code in the system's picture viewer. Use it when the terminal wraps or hides the code. |

Ctrl-C ends the server at any time. Exit codes: 0 the whole file was taken (or the folder listed), 1 the server ended without a complete delivery, 2 nothing was served.

## What it needs

- On the console: FBI, and Wi-Fi on the same network as the computer.
- The computer stays awake and reachable until the game has loaded. On a Mac the script keeps it from falling asleep by itself (`caffeinate`), but closing the lid still ends the download.
- A VPN on the computer can hide it from the home network, or make the script pick the VPN's address. Turn it off, or give the home address with `--host`.
- A firewall on the computer has to let the connection in.

## What it serves

Only the chosen file, only under the address in the QR code, only on that one network address. There is no password: whoever is on the network and knows the address can load the file while the script runs.

The server knows whether clients read every byte of the file, over one or several requests, before they closed the connection in order; it cannot know whether the console installed it, and an answer that breaks off counts for nothing, even when the console kept its first part.

Every request gets one line on stderr: method, range if one was asked for, status, bytes sent, seconds.

```text
GET bytes=0-1048575 206 1048576 bytes 0.4 s
```

## Tests

```sh
uv run 3ds-install/test_install.py
```
