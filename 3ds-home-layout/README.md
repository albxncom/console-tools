# HOME Menu layout tool

Applies a planned HOME Menu layout (`layout.json`: banner-led series groups, all titles in decorated folders, or plain icons in series order) to a 3DS with the EUR HOME Menu (Luma3DS, GodMode9) by editing its SD card on a Mac. It is a headless front end to the Python core of [3DSort](https://github.com/SalustLab/3DSort) v1.3.0: matching, the report and the plan geometry live in `apply.py`; reading the card, staging, backups, the write journal, the NAND payload and the GodMode9 inject script are 3DSort's own code, with one local patch for folder numbers (below). Reusable for every later HOME Menu sort: write a new plan, run the same flow.

A second route, `--slot N`, writes a plan into one of the eight saved layouts instead of the active one. It needs no GodMode9 and no card reader: the files travel over the console's FTP server. See "Saved layouts", and "A new round of games" for the whole sequence from new games to loaded layouts.

License: GPL-3.0 (the folder imports 3DSort), except `bin/save3ds_fuse` (MIT or Apache-2.0). See "Licenses".

## Contents

- `apply.py`: the tool. Stdlib plus Pillow (the only dependency of this folder; `plans/` needs it too), run with `python3 -I`.
- `test_apply.py`: end-to-end test over a synthetic EUR card through 3DSort's `FakeSave3ds` (everything real except the crypto), with a synthetic `MngFile.dat` of eight slots for the `--slot` route. Run `python3 -I test_apply.py`.
- `slots.py`: the saved layouts (`MngFile.dat`, SD extdata `0000165c`): the format, the reader and the writer behind `apply.py --slot N`, and the commands `show`, `identity` and `compare` on a decrypted file.
- `ftp_sync.py`: pulls HOME's three SD extdata from the console's FTP server into a local mirror shaped like the SD card, keeps a backup of the two it may replace, pushes changed files back, each proven by sha256, and puts the backup back (`restore`). Stdlib only.
- `test_ftp_sync.py`: `ftp_sync.py` against a small FTP server on localhost that stands in for the console. Run `python3 -I test_ftp_sync.py`.
- `append_badges.py`: appends a badge set to the badge collection in the mirror (extdata `000014d1`), so that it travels to the console together with the saved layouts that use it. The edit itself is done by `badge_sets.py` of the 3dstocktheme repository (`tools/badges`), which is not part of this folder; its path is an argument.
- `test_append_badges.py`: `append_badges.py`, the rollback after a failed import, and the whole route (pull, append, slot write, push, restore) over the synthetic card and the local FTP server. Run `python3 -I test_append_badges.py`.
- `merge_badges.py`: merges the last badge set of the mirror's collection into the set right before it, so that a set appended for a few new badges does not stay a set of its own in HOME's badge case. No badge moves; the live layout and the saved layouts that hold the set follow. See "Merging an appended set".
- `test_merge_badges.py`: `merge_badges.py`, its refusals, the rollback after a failed import, and the route (pull, merge, push, restore) over the synthetic card and the local FTP server. Run `python3 -I test_merge_badges.py`.
- `vendor/3dsort/`: `app.py` and `core/` from 3DSort tag v1.3.0, commit `ac8743b8b37db7ffd15ae668ea03974e63c15b2a`, with one local patch: new folders get their folder number on the NAND too (`Launcher.dat` 0x1D58), not only in `SaveData.dat`; without it the HOME Menu drops every SD title from a folder 3DSort created. See `VERSION`.
- `bin/save3ds_fuse`: wwylele/save3ds v1.4.0, macOS arm64, without FUSE, as built by 3DSort's `tools/build_save3ds_macos.sh` and shipped in the release asset `3DSort-v1.3.0-macos-arm64.zip` (zip sha256 `e007bc8022465d1c1909f33d17921f8600eca0d089b462e8c312a7c215fc38fa`, binary sha256 `f386b6899e3842254302d2602bb4e8a656b279c55570f573e7463046efd13fb4`). `apply.py` refuses to run a binary with another hash, because it receives the console keys. The binary is git-ignored: after a fresh checkout, take it from that zip again.
- `gm9/3DSort_dump.gm9`: 3DSort's GodMode9 dump script, the same text `app.gm9_dump_script()` generates.
- `plans/`: the plan generators for layouts 1 to 4 (series banners, folders by who can play, all games, one folder per series with a sticker) and their checks. See "Making the plan".

## Settings and data

Nothing the tools read or write lives in this folder. Settings come from a flag, then the environment, then the repo's `.env` (copy `.env.example` at the repo root):

- `HOME_LAYOUT_DATA` (`--data`): the state dir of `apply.py`, `append_badges.py` and `merge_badges.py`: 3DSort's work folder (`work/`), the automatic backups (`backups/`), `settings.json`, the slot route's `slot-work/`, `slot-backups/`, `badge-work/` and `merge-work/`. It holds decrypted console data: keep it outside any repository and never share it.
- `HOME_LAYOUT_KEYS` (`--keys`): the folder with the console's `boot9.bin` and `movable.sed` for the slot route (default `<SD>/3DSort`, where the GodMode9 dump script puts them).
- `BADGE_SETS_TOOL` (`--tool`) and `BADGES_DATA` (`--badge-data`): `badge_sets.py` of the 3dstocktheme repository (`tools/badges`) and its data dir, for `append_badges.py`; `merge_badges.py` writes `merged.json` into `BADGES_DATA`, and `plans/make_plans.py` reads `BADGES_DATA` too (its `manifest.json` records every set appended to the console, `merged.json` the ones that were merged into the set before them).
- `CONSOLE_FTP`: the console's FTP server as `HOST:PORT`, for `ftp_sync.py` (shared with `3ds-ftp/`).

The plan generators in `plans/` take `--data <round dir>`: one folder per round of new games, outside the repo, with the rules, the game lists and the PNGs of that round.

## Licenses

- 3DSort: GPL-3.0, `vendor/3dsort/LICENSE`. `apply.py`, `slots.py`, `append_badges.py`, `merge_badges.py` and their tests import it and are under the same license; `ftp_sync.py`, `plans/` and the tests go with them, so the whole folder is GPL-3.0.
- save3ds: MIT or Apache-2.0, `bin/LICENSE-MIT` and `bin/LICENSE-APACHE`.

## The flow

The HOME Menu must not boot between step 3 (dump) and step 7 (inject). The inject script's second sha gate compares the NAND with the dump and aborts if HOME ran in between; then dump again and redo steps 4 to 7. Nothing is lost.

1. Badges: copy the 64x192 banner PNGs into `/Badges/<Set>/` on the SD card (the set is `Serien`) and the 64x64 folder icons into `/Badges/Ordner/`. In Anemone3DS press X, then D-pad right to install the badges. Anemone3DS cuts every PNG into 64x64 badges named after the file, so each banner becomes three single badges and each icon one. An install replaces the whole collection: install every set any layout needs in one go.
2. Save the layout that is active now: HOME Menu settings, save layout, its slot. Do this before every write. This flow only reads and writes the active layout; the saved layouts (SD extdata `0000165c`, see "Saved layouts") stay as they are, so the slot is the copy HOME can load back (the automatic backups in `<state dir>/backups/` are the fallback). Then power the console off.
3. Boot GodMode9 (hold START while powering on), press HOME, open Scripts, run `3DSort_dump`. It copies `boot9.bin`, `movable.sed` and the HOME Menu system save to `0:/3DSort/`. If the script is not on the card yet, copy `gm9/3DSort_dump.gm9` to `/gm9/scripts/` first; afterwards every run of `apply.py` puts it there.
4. Put the SD card into the Mac.
5. Dry run, then fix the overrides until it passes:

    ```
    python3 -I apply.py --sd /Volumes/<card> --layout <layout.json> [--overrides <overrides.json>]
    ```

    It prints every match, the plan titles it did not find (with suggestions), ambiguous matches, every console title outside the plan with its destination, missing banners and folder icons, what happens to each existing folder, the Game Card move and the placed badges it returns to the box. The full proposal goes to `<layout>.proposal.json` next to the plan. Exit code 0 means nothing is unresolved and the whole layout was staged in 3DSort in memory and validated; 1 means unresolved items (listed under "Blocking --write").
6. Write:

    ```
    python3 -I apply.py --sd /Volumes/<card> --layout <layout.json> --overrides <overrides.json> --write
    ```

    It runs 3DSort's write: automatic backup into `<state dir>/backups/`, journal, SD extdata (layout and badges) imported and verified, the edited system save `3DSort/homemenu_save_new.bin` and the script `gm9/scripts/3DSort_inject.gm9` on the card. Then it re-imports the card and checks every position against the plan. Eject the card with `cleaneject clean --eject /Volumes/<card>` (removes macOS junk such as `._*` first).
7. SD card back into the console. GodMode9 (hold START), HOME, Scripts, `3DSort_inject`, confirm the prompt.
8. Boot the console normally.

Afterwards a dry run with the card in the Mac confirms the inject receipt (3DSort then retires the payload and the inject script) and should end with "The card already matches the plan". The console may still nudge something itself (3DSort notes reordered folder members and, rarely, one swapped pair at the NAND/SD boundary); a later `--write` fixes that, after a fresh `3DSort_dump` if NAND titles move.

## Saved layouts

The eight saved layouts of the HOME Menu settings are one file: `MngFile.dat` in SD extdata `0000165c`. Each slot holds its own copy of the NAND half (`Launcher.dat`), of the SD half (`SaveData.dat`) and of the badge placements, and loading a layout on the console copies all three into the live files. `apply.py --slot N` writes a plan into slot N. The active layout and the NAND are never written, so there is no dump and no inject. The format is described at the top of `slots.py`.

State 2026-12-07: done on a console. Slot 8 was written over FTP on 2026-12-07 (a layout plus an appended badge set) and loaded fine on the console.

1. On the console: a slot that was never saved is refused, so save any layout into slot N first. After installing titles, save the active layout into one slot M: a saved layout does not learn of titles installed later, and the list of NAND titles (system titles, DS forwarders) is only reachable through such a slot. Then start the FTP server. `CONSOLE_FTP=HOST:PORT` comes from the environment or from the repo's `.env` (`--env` names another file).
2. Back up extdata `000014d1` and `0000165c` first, as its own command: `bash ../3ds-ftp/extdata_backup.sh <new folder>`. This copy lives outside the mirror and is the second way back.
3. Pull into a new folder:

    ```
    python3 -I ftp_sync.py pull --mirror <new folder>
    ```

    It reads extdata `00000098`, `000014d1` and `0000165c` twice and notes every sha256 in `<folder>/pull.json`. The folder is then an SD root for `--sd`: the working copy, which the next steps change. The files of `000014d1` and `0000165c` are also kept a second time, read-only, in `<folder>/backup/sdroot/` with their sha256 in `<folder>/backup/encrypted.sha256`; nothing writes there again. `00000098` is only ever read: it holds the SD half of the active layout.
4. Only when a plan uses badges that are not on the console yet: append the set to the mirror's collection, first as a dry run, then with `--write`:

    ```
    python3 -I append_badges.py --sd <mirror> [--name <set name>] <folder of badge PNGs> [--write]
    ```

    It decrypts the mirror's `000014d1`, lets `badge_sets.py append` add the set after the existing ones, checks that every badge that existed is still the same badge at the same index and that no placement changed, imports the result into the mirror and decrypts it again. `--badge-data` (`BADGES_DATA`) is `badge_sets.py`'s own folder: its `manifest.json` hands out the set and badge IDs and must be the same folder for every append to this console. A dry run works on a copy of that manifest and leaves the appended tree in `<state dir>/badge-work/appended`. Do this before the slot writes: a slot takes over the collection the mirror holds at that moment.
5. Dry run, then fix the overrides until it passes:

    ```
    python3 -I apply.py --sd <mirror> --slot N --layout <layout.json> [--overrides <overrides.json>] [--titles-from M]
    ```

    The report is the one of the card flow plus "Saved layout": the titles added to the slot and dropped from it. The new slot is built in memory and read back; the last lines say how many bytes would change and in which parts. The proposal goes to `<layout>.slotN.proposal.json`. To try a plan against a collection that is not in the mirror yet, add `--badges <tree>` (the appended tree of step 4's dry run); this works for dry runs only.
6. The same command with `--write`: the decrypted old file is kept in `<state dir>/slot-backups/`, the new one goes through save3ds into the mirror and is decrypted again. The write only counts when that file is the one that was built, slot N reads back equal to the plan, and no byte outside slot N's three parts changed; otherwise the mirror's `0000165c` is put back as it was. `--write` refuses a `--badges` tree that is not the mirror's own collection: the slot would name badges the console never receives.
7. Push:

    ```
    python3 -I ftp_sync.py push --mirror <mirror>            # lists the changed files, no connection
    python3 -I ftp_sync.py push --mirror <mirror> --write
    ```

    Both extdata go in the same push when step 4 changed the collection. Before anything is replaced, push checks that the backup in `<mirror>/backup` still holds exactly the files that were pulled, and that every file of the three extdata on the console is still the one that was pulled; a console that moved on since the pull means: pull again into a new folder and redo the change. Then every file is uploaded beside the old one under a temporary name and read back; only then are all of them renamed into place and read back again. save3ds writes every file of an extdata anew, so they only fit together as a set: keep the FTP server open until "Pushed and proven", and if the push stops while renaming, run it again at once (it finishes what is left) or restore. A mirror is pushed once; for the next change, pull again.
8. On the console: leave the FTP server, restart, HOME Menu settings, load layout N.

### Merging an appended set

A set that `append_badges.py` added shows in HOME's badge case as one more set beside the others. HOME builds the case from index ranges: a set's part runs from its start index to the next set's start index (EUR 11.17 HOME code, the list builder at 0x28f67c; the set ID a badge carries plays no part). New badges get the indices after the last one, so they can join the last set and no other. `merge_badges.py` does that: it drops the record of the last set, gives its badges the ID of the set right before it, and rewrites every placement that names one of them, in the live layout and in each saved layout whose copy of the collection holds the set. No badge changes its index, its badge ID or its images.

```
python3 -I merge_badges.py --sd <mirror> --set <last set> --into <the set before it> [--badges-dir <round>/badges] [--write]
```

- Run it on the mirror after the slot writes and before the push: the plans of that round still name the set that goes away, so a slot write after the merge would not find its badges. From the next round on, `make_plans.py` finds them in the set they joined.
- Without `--write` it reports what would change and writes nothing. With `--write` it imports the collection (`000014d1`) and the saved layouts (`0000165c`), each decrypted again and compared; when the second import fails, the first is put back.
- After a write it adds the set to `merged.json` in `--badge-data` (`BADGES_DATA`), and with `--badges-dir` it moves the set's PNGs into the other set's folder there, which makes that folder the next round's `--sets`. Both happen before the push: when the push is not done or is restored, take the entry out of `merged.json` and move the PNGs back.
- It refuses a set that is not the last one, a target that is not the set right before it, a set with a badge ID or a badge name that the target already holds (plans name a badge by its set and its name; a sticker rendered with `--new-version` therefore keeps its own set), and a collection or a saved layout whose sets are not blocks of badge indices.
- Done on a console: on 2026-12-21 a set of one badge was merged into the set before it (three sets left, four saved layouts followed) and HOME showed the case, the placement and the saved layouts as intended.

Going back to the state of the pull:

```
python3 -I ftp_sync.py restore --mirror <mirror>            # checks the backup, no connection
python3 -I ftp_sync.py restore --mirror <mirror> --write
```

It compares every file of `000014d1` and `0000165c` on the console with `<mirror>/backup` and puts back the ones that differ, with the same upload, rename and read-back as push. It works after a complete push, after one that stopped halfway, and it also undoes a layout saved on the console since the pull, because an extdata only fits together as a whole. It never writes `00000098` or the NAND: a layout that was loaded in between stays the active one. `<mirror>/backup` has the shape of an `extdata_backup.sh` folder, so `../3ds-ftp/extdata_restore.sh <mirror>/backup` puts the same files back, as does the backup of step 2.

What the slot route reads and writes:

- SD titles come from the live `SaveData.dat` of the mirror, NAND titles from slot `--titles-from` (default: the ones slot N holds), names and icons from HOME's caches in `00000098`.
- The plan replaces the slot's titles, positions, folders, folder icons and banners, and its theme when the plan has a `theme`. The slot's flag, its two pictures (the slot list shows the old ones until the layout is saved again on the console), the shuffle entries, the theme of a plan without `theme` and every other byte of the file stay as they were.
- Theme: a slot stores which theme HOME applies when it loads the layout, not the theme's data. `"theme": "none"` is the white HOME Menu without a theme; `{"type": 1, "index": i}` is one of HOME's own colour themes (Red, Blue, Yellow, Pink, Black; which index is which colour is not established, read one off a slot saved on the console with `slots.py show`); `{"type": 2, "variation": v, "index": i}` is content `i` of the theme DLC title `0004008C000098vv`, which must be installed, or HOME shows its "cannot change theme" dialog and the white menu. A slot saved with theme shuffle on blocks `--write` when the plan names another theme: shuffle is switched off on the console. `slots.py show` lists every slot's theme.
- The slot's badge copy takes over the badge collection of the mirror, because HOME drops a placement on load when the slot's own copy does not know the badge.
- `--badges <tree>` takes the collection from another decrypted `000014d1` for a dry run, for example the tree `append_badges.py` leaves without `--write`. HOME keeps a placement whose badge the console does not hold as it is, so a slot is only written with the collection that is in the mirror and reaches the console in the same push.
- Checks on a decrypted `MngFile.dat`: `python3 -I slots.py show <file>` (what each slot holds), `identity <file> --out <new file>` (decode and encode every saved slot; the result must be identical), `compare <file> --slot N --proposal <proposal.json>` (every difference by title and cell).

## Rules the tool applies

- Geometry: HOME is column-major, cell = (column - 1) * rows + (row - 1). The plan's `shape` picks one of three layouts; the rules below up to "Matching" are the `series` shape. In `folders`, the folders fill cells 1 to n in plan order, the Game Card follows, nothing else is on the grid. In `plain`, the groups' games follow each other from cell 1 without gaps or banners, then the dated titles outside the plan, then the Game Card, then the folders. In both, `lead_folders` puts the Game Card into cell 1 and the folders it names right after it, in that order, with everything else behind: `["System", "Apps"]` makes the Game Card, System and Apps column 1 of three rows. Column 1 holds the folders from `first_column` (System, Apps, one empty cell); `folder_cells` moves single folders of it to other free cells. Each group's banner fills its first column, top tile first; its titles follow top to bottom; the next group starts in a fresh column. A group that holds more titles than planned (a second forwarder of a game) grows, and the following groups shift right; the report lists every shift. Console titles outside the plan go to System (system titles on the NAND), Apps (no entry in 3DSort's release-date table: homebrew and apps) or after the last group (anything with a release date, listed for review), and the Game Card comes after them, at the planned column or later, unless the plan names its cell (`game_card_cell`); a cell that is taken blocks `--write`.
- Matching: names are compared after normalization (case, accents, punctuation, spaces, a leading "The") against every language of the console title: the SMDH short and long names of 3DS titles, the full NDS banner title of DS forwarders. The first line of a three-line banner and the ROM's internal name only count for plan titles still open after that. A second forwarder whose gamecode shares the first three letters with a matched one (same game, another region) joins it. Several candidates, or one console title fitting several plan titles, is ambiguous and blocks `--write`; nothing is guessed.
- Folders: exactly the folders of `first_column` (`folders` in the other shapes) stay. A folder with the same name is reused, otherwise the existing folder holding most of its future members is renamed, otherwise one is created; every other folder is emptied and deleted. A folder holds its plan games in plan order, then the titles sent there by destination, sorted by name. In `folders`, every console title goes into a folder: a title outside the plan with a release date blocks `--write` until `destinations` names its folder. Folder names have at most 16 UTF-16 units, folders at most 60 titles.
- Folder icons: a folder's `decoration` (in `series`, on its `first_column` cell) is the name of a single badge in the set `decoration_set` of the folder, else of the plan (default `Ordner`), matched after normalization, because macOS writes "é" decomposed and Anemone3DS then names the badge "Pokemon". The icon is set through 3DSort's `folder_create(decoration=...)` and `decorate_folder`, and replaces the icon a kept folder had. A missing icon badge blocks `--write`; `--no-decorations` leaves every icon as it is. Without `decoration`, a kept folder keeps its icon.
- Badges: in `series`, a group's banner comes from the badge set the group names with its own `badge_set`, else from `--badge-set`, `badge_set` in the plan, or `Serien`. A banner must exist as exactly `rows` single badges with its name. Their top-to-bottom order is checked against `banner_file` (the PNG that was installed) and the dry run blocks if the PNG is missing or the order is unclear. Every badge already placed on the grid or in a folder goes back to the box, in every shape.
- Everything else is 3DSort's: the EUR HOME Menu is forced (extdata `00000098`, system save `00020098`), keys come from `<SD>/3DSort/` and must match the card's id0, the system save must carry the `.sha` anchor GodMode9's `cp --hash` wrote (never made up here), the HOME tree is always imported with `boss/`, no file is ever zero-sized, and HOME, folders and badges stay within 360 cells, 60 titles per folder and 360 badge placements.

## overrides.json

```json
{
  "titles": {
    "Pokémon Black": ["0004800449524244"],
    "Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2": []
  },
  "destinations": {
    "TWiLight Menu++": "Apps",
    "00040000001a2e00": "Apps"
  }
}
```

- `titles`: plan title to the console title IDs that fill its slot, in order. An empty list means not installed; its cell is dropped.
- `destinations`: console title (its name as the report prints it, or its title ID) to `System`, `Apps`, `Unplanned` (not in a `folders` plan) or any folder of the plan. Use the title ID when two titles share a name. A plan can carry its own `destinations` with the same format; overrides.json wins on the same key. Plan-specific folders belong in the plan, so one overrides.json serves every layout.

## When something goes wrong

- An interrupted write (card pulled, crash): the next run stops and asks for `--recover complete` (finish it) or `--recover restore` (put the automatic backup back).
- Restoring an older state: the `.3dsl` files in `<state dir>/backups/` are 3DSort backups. The 3DSort app can restore them (SETTINGS, backups folder `<state dir>/backups`, then SYNC), followed by a normal write and inject.
- "Badge collection is not editable": 3DSort refuses badge files whose counts do not add up. Anemone3DS keeps the placement table while it rebuilds the collection; booting HOME once and opening the badge box, or removing all placed badges before reinstalling, are the likely fixes (not tried here).
- What touches the card: `--write` changes only what is listed in step 6. Each run, the dry run too, republishes `gm9/scripts/3DSort_dump.gm9` and copies the regional system save dump onto `3DSort/homemenu_save.bin`, as 3DSort does on every import.

## Making the plan

A plan is one JSON file; banner and icon paths in it are relative to the plan. Keys for every shape: `rows` (3 on this console), `shape` (`series` when absent), optional `destinations` (see overrides.json). A game is `{"title": ..., "system": "3DS" or "DS"}`.

- `series` (layout 1 "Serien"): `first_column` (`rows` cells, `{"type": "folder", "name": ...}` or `{"type": "empty"}`, with System and Apps; a folder cell may carry `decoration` and its own `decoration_set` for the folder's icon), `game_card_column` or `game_card_cell` (the Game Card's own cell, written like a folder cell), optional `badge_set`, optional `folder_cells` (folder of `first_column` to its cell, written `"c<column>r<row>"`, when it does not sit in column 1), and `groups`, each with `name`, `first_col`, `cols`, `banner`, `banner_file`, `games` and optionally its own `badge_set`. Once `folder_cells` has moved every folder, a group may start in column 1, and a group without games is its banner alone: a banner in column 1, the folders and the Game Card in column 2, the series from column 3.
- `folders` (layout 2, folders by who can play; layout 4 "Serien-Ordner", one folder per series): `folders` in cell order, each with `name`, optional `decoration`, optional own `decoration_set` and `games` (System and Apps usually without games: the destination rules fill them), optional `decoration_set` for the whole plan.
- `plain` (layout 3 "Alle"): `groups` with `name` and `games`, in cell order, and `folders` (`name`, optional `decoration`, `games`) after the Game Card.
- Every shape takes an optional `theme` for the saved layout (see "Saved layouts"); the card route does not write it.
- `folders` and `plain` take an optional `lead_folders`: names of the plan's folders that sit in the first cells, right after the Game Card in cell 1 (see "Rules the tool applies").

### The plan generators (`plans/`)

Each script takes `--data <round dir>` and reads and writes fixed file names in it; `--help` lists the rest. A round dir starts as a copy of the last one's rules and lists:

- `new-games.in.json` (by hand): the round's new DS games by gamecode, each with its plan title, its series (or null for a genre group) and the library values the folder rules read (`genre_de`, `local` players, `coop`); `roms/` the header and banner extracts of their ROMs.
- `serien-rules.json` (layout 1: genre keys, group order, banners, `folder_cells`, the banner-only `lead_group` of column 1, `game_card_cell`, `theme`; the keys are listed in `layout.py`), `plans-rules.json` (layouts 2 to 4: folder icon sets, sticker games, `new_set` for this round's stickers, `installed_sets`, `sticker_files` and `icon_sets` for a new version of the System or Apps sticker, `lead_folders` for the folders that open layouts 2 to 4 right after the Game Card, `theme` for the three layouts' theme; listed in `make_plans.py`), `folders-extra.json` (library values of planned games the library lacks; `folders_add.py` adds every round's new games), `overrides.json` (for `apply.py`), `banners/` (the banner PNGs of the installed series set).

| Script | Reads | Writes |
| --- | --- | --- |
| `new_games.py` | `new-games.in.json`, `roms/` | `new-games.json`, `icons/` |
| `layout.py --grouped <last round>/grouped.json` | `serien-rules.json`, `new-games.json` | `layout.json` (layout 1), `layout.md`, `grouped.json` |
| `folders_add.py --previous <last round>/folders.json --library <data.json>` | `layout.json`, `new-games.json`, `folders-extra.json` | `folders.json` (the folder plan with HOME icons), `folders-extra.json` (with the new games) |
| `make_plans.py --picks <picks.json> --pick-dir <dir> --sets <last round>/badges [--badge-data <dir>] [--new-version <folder>]` | `layout.json`, `folders.json`, `plans-rules.json`, the installed sets, the badge manifest | `folders.layout.json`, `alle.layout.json`, `serien-ordner.layout.json`, `serien-ordner.html`, `badges/<set>/` |
| `check_plans.py` | the four plans, `new-games.json`, `serien-rules.json` | nothing; exit 1 on a failed check |
| `make_preview.py [--variants <dir>]` | the four plans, `folders.json`, `new-games.json`, `serien-rules.json`, `plans-rules.json` | `preview.html` |
| `check_badges.py <before> <after>` | two decrypted `000014d1` trees | nothing; exit 1 if an existing badge changed |

`<data.json>` is the library of `../3ds-game-library`. `--picks` and `--pick-dir` are the picked "Raster mit Rahmen" folder icons (64x64 PNGs); `--sets` holds every installed set as a folder of PNGs (`<set>/<badge>.png`), the way they went onto the card: the last round's `badges/`, because `make_plans.py` copies every set of `installed_sets` whole into the round's `badges/`. The run stops when `installed_sets`, `--sets` and the manifest of `badge_sets.py` (`--badge-data`, default `BADGES_DATA`) disagree, so a forgotten set cannot be appended a second time: `installed_sets` must name every set in `--sets` but the folder icon set, and every appended set of the manifest that holds a sticker of the plan; a set listed after an appended one must be in the manifest too (appended with `append_badges.py --write`); `new_set` must be in none of them. A set that `merge_badges.py` merged into the set before it (`merged.json` beside the manifest) is no set of its own any more: it must not be in `installed_sets` or `--sets`, its stickers are found in the set it joined, and its name stays taken for `new_set`. Without a readable manifest the run stops. A sticker of layout 4 that an installed set already holds is frozen: the plan keeps it from that set (the last one in `installed_sets` that holds it). When the new render differs, or the group's games no longer fit a sticker (a fifth game without a `stickers` entry), the run prints a warning naming the sticker and keeps the installed one; `--new-version <folder name>` (repeatable) puts the new render into `new_set` instead and points the plan at it. A new sticker goes into `new_set`, which `append_badges.py` then appends as a whole folder; a file there that the run did not write and no plan uses stops the run with its name. Badge sets are only ever appended, and the last one may be merged into the set before it (`merge_badges.py`); a badge that is installed is never changed. Folder names have at most 16 UTF-16 units; sticker files get ASCII names, because macOS writes accents decomposed to FAT.

## A new round of games

After installing new games (DS forwarders included), from the repo root, with `R` the new round dir, `L` the last one and `M` a new mirror folder:

1. Plans, on the Mac only. Make the folder `R` and copy into it from `L`: `serien-rules.json`, `plans-rules.json`, `overrides.json`, `folders-extra.json` and `banners/`, nothing else (`folders-extra.json` carries the library values of every earlier round's new games, which the library may still lack). Write `R/new-games.in.json` and cut the ROM extracts into `R/roms/`. When `L` appended a set, set `new_set` in `R/plans-rules.json` to the next set name; when `L` did not merge that set (`L/badges/<new_set of L>/` still exists), also add it to `installed_sets` (a missing key means `[<serien_set>]`); otherwise leave both. After a round with `"new_set": "Serien 2"` and no `installed_sets`, that is `"new_set": "Serien 3"`, and without a merge `"installed_sets": ["SerienOrdner", "Serien 2"]` too. Then:

    ```
    python3 -I 3ds-home-layout/plans/new_games.py --data R
    python3 -I 3ds-home-layout/plans/layout.py --data R --grouped L/grouped.json
    python3 -I 3ds-home-layout/plans/folders_add.py --data R --previous L/folders.json --library <data.json>
    python3 -I 3ds-home-layout/plans/make_plans.py --data R --picks <picks.json> --pick-dir <dir> --sets L/badges
    python3 -I 3ds-home-layout/plans/check_plans.py --data R
    python3 -I 3ds-home-layout/plans/make_preview.py --data R
    ```

    Look at `R/preview.html` and `R/serien-ordner.html`; a rule that misplaces a game is fixed in the rules files and the steps rerun. A warning of `make_plans.py` about a sticker means the installed one stays; to show the new one on the console, rerun `make_plans.py` with `--new-version <folder name>`. When it stops on a file in `R/badges/<new_set>/` left by an earlier run, delete that file and run it again.
2. On the console: save the active layout into a spare slot (it then lists the new NAND titles; use its number as `--titles-from`), start the FTP server.
3. Backup and pull:

    ```
    bash 3ds-ftp/extdata_backup.sh <new backup folder>
    python3 -I 3ds-home-layout/ftp_sync.py pull --mirror M
    ```

4. Badges, only when `R/badges/<new_set>/` exists: dry run, then the append into the mirror, and `plans/check_badges.py` on the two trees in `<state dir>/badge-work/` if wanted:

    ```
    python3 -I 3ds-home-layout/append_badges.py --sd M R/badges/<new_set>
    python3 -I 3ds-home-layout/append_badges.py --sd M R/badges/<new_set> --write
    ```

5. Dry run per slot, fixing `R/overrides.json` until each exits 0 (slot 1 `layout.json`, and for example slot 2 `folders.layout.json`, slot 3 `alle.layout.json`, slot 4 `serien-ordner.layout.json`):

    ```
    python3 -I 3ds-home-layout/apply.py --sd M --slot N --layout R/<plan> --overrides R/overrides.json --titles-from S
    ```

6. Slot write: the same commands with `--write`, one per slot.
    - When step 4 appended a set and it should not stay a set of its own in the badge case, merge it now into the set before it, dry run first (see "Merging an appended set"; no slot write after it):

        ```
        python3 -I 3ds-home-layout/merge_badges.py --sd M --set <new_set> --into <last installed set> --badges-dir R/badges
        python3 -I 3ds-home-layout/merge_badges.py --sd M --set <new_set> --into <last installed set> --badges-dir R/badges --write
        ```
7. Push, with the FTP server still open, then on the console leave FTP, restart and load a slot:

    ```
    python3 -I 3ds-home-layout/ftp_sync.py push --mirror M
    python3 -I 3ds-home-layout/ftp_sync.py push --mirror M --write
    ```

8. Restore, if a loaded slot is wrong: `python3 -I 3ds-home-layout/ftp_sync.py restore --mirror M --write` (see "Saved layouts"), or `bash 3ds-ftp/extdata_restore.sh <backup folder>`.
