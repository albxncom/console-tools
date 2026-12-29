# console-tools: small standalone tools for game consoles and emulation setups, one folder each

## Commands
- Run: `python3 -I <folder>/<script>.py ...` (`3ds-install/`: `uv run 3ds-install/install.py ...`), as each folder's README shows; no install step
- Checks: `sh 3ds-twlbg-wide/test.sh DATA_DIR` (emulator tests, needs uv); in `3ds-home-layout/`: `python3 -I test_apply.py`, `test_ftp_sync.py`, `test_append_badges.py`, `test_merge_badges.py` (needs Pillow); `uv run 3ds-install/test_install.py`; `python3 -I 3ds-ftp/test_deliver_to.py`, `python3 -I 3ds-ftp/test_extdata_backup.py`, `python3 -I 3ds-ftp/test_extdata_restore.py`; `python3 esde-sync/test_esde_sync.py`; `python3 -I 3ds-game-library/test_lists.py`; the other folders have no tests
- 3DS build of `3ds-title-cleaner/`: `docker run --rm --network none --platform linux/amd64 -v "$PWD":/src -w /src devkitpro/devkitarm:latest make`, run in that folder
- Release: no releases

## Conventions
- Each folder stands alone: its own README, no imports or shared code between folders, Python 3 standard library unless its README says otherwise
- Nothing a tool reads or writes lives in the repo: data goes to `--data DIR` outside it; settings come from a flag, then the environment, then `.env` at the root (keys in `.env.example`)
- Scripts run with `python3 -I`, except `esde-sync/`: its scripts import `utils.py` beside them, which `-I` drops from the path; and `3ds-install/`: `uv run` fetches its one package, segno

## Gotchas
- Public repo: never commit console keys or dumps (boot9, movable.sed, OTP, NAND, saves), Nintendo code or modules, game art, personal paths, the console's address or its ID folder names
- `3ds-ftp/` talks to a real console: back up first as its own command, one pass and no retry loops, delete only by exact name with a listing before and after, never print the address (`3ds-ftp/README.md`, "Rules the tools keep")
- `3ds-twlbg-wide/` is an archive: kept for reference, not maintained

## Pointers
- Each tool's usage and options → `<folder>/README.md`
- TwlBg patch internals → 3ds-twlbg-wide/docs/findings.md
