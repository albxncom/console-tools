# 3ds-title-cleaner

Homebrew app for a hacked 3DS (Homebrew Launcher, `.3dsx`) that deletes a list of installed SD titles in one go, for example dozens of forwarders. Safe by design:

- It only deletes SD applications (title ID high word `00040000`), never system titles, DSiWare on NAND or cartridges.
- Each entry carries the product code you expect; a title is only deleted if the installed product code matches, so a stale or wrong list can never hit another title.
- It lists every entry with OK or SKIP first and deletes nothing until you press A.

## Usage

1. Write `sdmc:/3ds/title-cleaner/delete.txt`, one title per line, tab separated: `<title ID hex>`, `<expected product code>`, `<name>`. Lines starting with `#` are ignored.

   ```
   # title ID	product code	name
   0004000000123400	CTR-N-ABCD	Some forwarder
   ```

2. Copy `title-cleaner.3dsx` to `sdmc:/3ds/` and start it from the Homebrew Launcher.
3. Check the list on the top screen, press A to delete the matching titles (B cancels).
4. The result goes to `sdmc:/3ds/title-cleaner/log.txt`. Restart the console so the HOME Menu drops the icons.

Keep your own lists and logs outside this repo, e.g. in the data dir of your notes.

## Build

Needs devkitARM with libctru. With docker, from this folder:

```sh
docker run --rm --network none --platform linux/amd64 -v "$PWD":/src -w /src devkitpro/devkitarm:latest make
```

This writes `title-cleaner.3dsx` (plus `.elf`, `.smdh` and `build/`, all ignored by git). `make APP_AUTHOR="Your name"` sets the author shown in the Homebrew Launcher.
