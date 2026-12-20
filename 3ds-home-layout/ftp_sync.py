#!/usr/bin/env python3
"""Copy the HOME Menu's SD extdata between the console's FTP server and a local mirror shaped like the SD card.

    python3 -I ftp_sync.py pull --mirror <new folder>
    python3 -I ftp_sync.py status --mirror <folder>
    python3 -I ftp_sync.py push --mirror <folder> [--write]
    python3 -I ftp_sync.py restore --mirror <folder> [--write]

pull     reads extdata 00000098 (HOME: titles, names, icons, the active layout), 000014d1 (badges) and 0000165c
         (the saved layouts), every file twice, into <folder>/Nintendo 3DS/<id0>/<id1>/extdata/00000000/ (the
         working copy: an SD root for apply.py --sd and for save3ds) and notes each sha256 in <folder>/pull.json.
         The files of 000014d1 and 0000165c, the two extdata this tool replaces, go a second time into
         <folder>/backup/sdroot/ (never written again), with their sha256 in <folder>/backup/encrypted.sha256.
status   the files of the working copy that differ from the console's, and whether the backup is intact.
         Does not contact the console.
push     without --write the same list. With --write it replaces those files on the console, but only if the
         backup is intact and every file of the three extdata on the console is still the one that was pulled.
         Every file is first uploaded beside the old one under a temporary name and read back; only when all of
         them are proven are they renamed into place, and then read back once more. A mirror is pushed once: for
         the next change, pull again.
restore  with --write puts every file of the backup back that differs on the console, in the same way.

00000098 is only read: it holds the SD half of the active layout, whose other half is on the NAND. Neither push
nor restore replaces a file of it.

The address comes from CONSOLE_FTP (HOST:PORT), from the environment or from a .env file (--env; default: .env in
the folder above this script). Neither the address nor the card's ID folders are ever printed.
One pass, no retries. The console's FTP server must stay open until push reports every file proven: save3ds
writes all files of an extdata anew, so they only fit together as a set, and the console's server may have to
delete an old file before the new one can take its name. If push stops while renaming, run the same command again
in the same FTP session (it finishes what is left), or run restore.
"""
import argparse
import ftplib
import hashlib
import io
import json
import os
import re
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
EXTDATA = ("00000098", "000014d1", "0000165c")
REPLACED = EXTDATA[1:]   # 00000098 holds the active layout's SD half; its NAND half is out of reach, so: read only
MANIFEST = "pull.json"
BACKUP = "backup"      # <mirror>/backup/sdroot: the files as pull read them; the layout extdata_restore.sh takes too
SUMS = "encrypted.sha256"
TEMP = ".new"
HEX32 = re.compile("[0-9a-f]{32}")
TIMEOUT = 20


class SyncError(Exception):
    pass


def mask(text, host=None):
    text = str(text)
    if host:
        text = text.replace(host, "<address>")
    return re.sub(r"[0-9]{1,3}(\.[0-9]{1,3}){3}", "<address>", re.sub("[0-9a-fA-F]{32}", "<id>", text))


def short(path):
    """A card path without its ID folders: 0000165c/00000000/00000002."""
    return str(path).split("extdata/00000000/", 1)[-1]


def extdata_of(rel):
    """Nintendo 3DS/<id0>/<id1>/extdata/00000000/0000165c of a file inside it."""
    head, tail = rel.split("extdata/00000000/", 1)
    return f"{head}extdata/00000000/{tail.split('/')[0]}"


def replaced(rel):
    return short(rel).split("/")[0] in REPLACED


def sha(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ---- the console ----------------------------------------------------------------
def address(env_file):
    value = os.environ.get("CONSOLE_FTP", "")
    if not value and env_file.is_file():
        for line in env_file.read_text("utf-8").splitlines():
            if line.startswith("CONSOLE_FTP="):
                value = line.split("=", 1)[1].strip().strip("\"'")
    host, _, port = value.strip().rpartition(":")
    if not host or not port.isdigit():
        raise SyncError("CONSOLE_FTP is not set to HOST:PORT, neither in the environment nor in the .env file "
                        "(--env).")
    return host, int(port)


def connect(env_file):
    host, port = address(env_file)
    ftp = ftplib.FTP()
    try:
        ftp.connect(host, port, timeout=TIMEOUT)
        ftp.login()
    except (OSError, EOFError, ftplib.Error) as exc:
        raise SyncError(f"The console does not answer over FTP ({type(exc).__name__}). Nothing was read or "
                        "written.") from None
    return ftp, host


def close(ftp):
    try:
        ftp.quit()
    except (OSError, EOFError, ftplib.Error):
        ftp.close()


def listing(ftp, path):
    """{name: (is a folder, size)}; a folder that does not exist lists as empty."""
    rows = []
    try:
        ftp.retrlines("LIST " + path, rows.append)
    except ftplib.error_perm:
        return {}
    out = {}
    for row in rows:
        parts = row.split(None, 8)
        if len(parts) == 9 and parts[8] not in (".", ".."):
            out[parts[8]] = (parts[0].startswith("d"), int(parts[4]) if parts[4].isdigit() else 0)
    return out


def fetch(ftp, path):
    chunks = []
    ftp.retrbinary("RETR " + path, chunks.append)
    return b"".join(chunks)


def card_folder(ftp):
    """The one extdata folder on the card that holds all three extdata, as a path without a leading slash."""
    hits = []
    for id0, (is_dir, _) in listing(ftp, "/Nintendo 3DS").items():
        if not is_dir or not HEX32.fullmatch(id0):
            continue
        for id1, (is_dir, _) in listing(ftp, f"/Nintendo 3DS/{id0}").items():
            rel = f"Nintendo 3DS/{id0}/{id1}/extdata/00000000"
            if is_dir and HEX32.fullmatch(id1) and all(x in listing(ftp, "/" + rel) for x in EXTDATA):
                hits.append(rel)
    if len(hits) != 1:
        raise SyncError(f"{len(hits)} folders on the card hold the extdata {', '.join(EXTDATA)}; expected exactly "
                        "one.")
    return hits[0]


def remote_files(ftp, folder):
    out = []
    for name, (is_dir, size) in sorted(listing(ftp, folder).items()):
        if is_dir:
            out += remote_files(ftp, f"{folder}/{name}")
        elif TEMP not in name:
            out.append((f"{folder}/{name}", size))
    return out


def console_state(ftp, manifest, only=EXTDATA):
    """What the console holds now in the extdata `only` -> ({file of the manifest: sha256}, files the manifest
    does not know). A file that is missing on the console is missing in the first."""
    state, new = {}, []
    for folder in sorted({extdata_of(rel) for rel in manifest["files"] if short(rel).split("/")[0] in only}):
        for path, _ in remote_files(ftp, "/" + folder):
            rel = path.lstrip("/")
            if rel in manifest["files"]:
                state[rel] = sha(fetch(ftp, path))
            else:
                new.append(rel)
    return state, new


def clear_temps(ftp, rels):
    folders = {}
    for rel in rels:
        folder, name = ("/" + rel).rsplit("/", 1)
        folders.setdefault(folder, []).append(name)
    for folder, names in sorted(folders.items()):
        for left in sorted(listing(ftp, folder)):
            if any(left.startswith(name + TEMP) for name in names):
                ftp.delete(f"{folder}/{left}")
                print(f"  {short(folder)}/{left}: removed a temporary file left by an earlier push")


def swap(ftp, temp, target, exists):
    try:
        ftp.rename(temp, target)
    except ftplib.error_perm:
        if not exists:
            raise
        # The server does not rename onto an existing file. The old file is only deleted once a rename of the new
        # one to a free name has worked, which proves the refusal was about the existing name.
        ftp.rename(temp, temp + "2")
        ftp.delete(target)
        ftp.rename(temp + "2", target)


def replace(ftp, todo, progress):
    """todo: [(file, its new bytes, the console holds a file of that name)]. All of them go beside the old files
    and are read back, then all are renamed into place, then all are read back again. -> files that differ then"""
    progress.update(stage="uploading", total=len(todo))
    uploaded = []
    for rel, data, _ in todo:
        ftp.storbinary(f"STOR /{rel}{TEMP}", io.BytesIO(data))
        uploaded.append(f"/{rel}{TEMP}")
        if sha(fetch(ftp, uploaded[-1])) != sha(data):
            for temp in uploaded:
                ftp.delete(temp)
            raise SyncError(f"{short(rel)}: the upload reads back differently. The console's own files are "
                            "untouched and the temporary files were removed.")
        print(f"  {short(rel)}: uploaded as {rel.rsplit('/', 1)[1]}{TEMP}, read back identical")
    progress["stage"] = "renaming"
    for rel, _, exists in todo:
        swap(ftp, f"/{rel}{TEMP}", "/" + rel, exists)
        progress["placed"] += 1
    progress["stage"] = "reading back"
    bad = []
    for rel, data, _ in todo:
        if sha(fetch(ftp, "/" + rel)) == sha(data):
            print(f"  {short(rel)}: in place, read back identical")
        else:
            bad.append(rel)
            print(f"  {short(rel)}: READ BACK DIFFERS")
    return bad


def stopped(what, progress, exc, host, mirror):
    state = {"checking": "Nothing on the console was replaced.",
             "uploading": "Nothing on the console was replaced; a temporary file may be left beside the originals "
                          "(the next push or restore removes it).",
             "renaming": f"{progress['placed']} of {progress['total']} file(s) were confirmed in place, so the "
                         "extdata on the console may be INCOMPLETE: run this command again before leaving FTP"
                         + (f", or put the backup back (ftp_sync.py restore --mirror {mirror} --write)."
                            if what == "push" else "."),
             "reading back": "The files are renamed but not all were read back: run this command again."}
    return mask(f"The {what} stopped while {progress['stage']} ({type(exc).__name__}: {exc}). "
                f"{state[progress['stage']]}", host)


# ---- the mirror -----------------------------------------------------------------
def save_manifest(mirror, manifest):
    tmp = mirror / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=1), "utf-8")
    tmp.replace(mirror / MANIFEST)


def load_manifest(mirror):
    try:
        manifest = json.loads((mirror / MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        raise SyncError(f"{mirror} holds no {MANIFEST}: it is not a mirror made by pull.") from None
    if manifest.get("version") != 2:
        raise SyncError(f"{mirror} was made by another version of this tool and has no backup; pull again into a "
                        "new folder.")
    return manifest


def backup_file(mirror, rel):
    return mirror / BACKUP / "sdroot" / rel


def kept(manifest):
    """The files the backup holds: {file: size and sha256 as pulled}."""
    return {rel: info for rel, info in sorted(manifest["files"].items()) if replaced(rel)}


def backup_problems(mirror, manifest):
    """Reasons why <mirror>/backup is not, file for file, what pull read of the extdata this tool replaces."""
    out = []
    for rel, info in kept(manifest).items():
        path = backup_file(mirror, rel)
        if not path.is_file():
            out.append(f"{short(rel)}: missing in the backup")
        elif sha(path.read_bytes()) != info["sha256"]:
            out.append(f"{short(rel)}: the backup copy is not the file that was pulled")
    return out


def on_console(manifest, rel):
    """size and sha256 of the file the console is known to hold: as pushed, else as pulled."""
    return ((manifest.get("pushed") or {}).get("files") or {}).get(rel) or manifest["files"][rel]


def local_state(mirror):
    """-> (manifest, files of the working copy that differ from the console's, reasons not to push)"""
    manifest = load_manifest(mirror)
    changed, problems = [], []
    for rel in manifest["files"]:
        path = mirror / rel
        if not path.is_file():
            problems.append(f"{short(rel)}: missing in the mirror")
        elif sha(path.read_bytes()) != on_console(manifest, rel)["sha256"]:
            changed.append(rel)
            if not replaced(rel):
                problems.append(f"{short(rel)}: changed in the mirror, but 00000098 holds the active layout and is "
                                "never sent")
    for folder in sorted({extdata_of(rel) for rel in manifest["files"]}):
        for path in sorted((mirror / folder).rglob("*")):
            if path.is_file() and path.relative_to(mirror).as_posix() not in manifest["files"]:
                problems.append(f"{short(path.relative_to(mirror).as_posix())}: not on the console when it was "
                                "pulled; this tool only replaces files")
    return manifest, sorted(changed), problems + backup_problems(mirror, manifest)


def report_state(mirror):
    manifest, changed, problems = local_state(mirror)
    pushed = manifest.get("pushed")
    print(f"mirror {mirror}, pulled {manifest['pulled']}" + (f", pushed {pushed['time']}" if pushed else "")
          + f": {len(manifest['files'])} files, {len(changed)} changed" + (" since the push" if pushed else ""))
    for rel in changed:
        print(f"  changed: {short(rel)} ({on_console(manifest, rel)['size']} -> {(mirror / rel).stat().st_size} "
              "bytes)")
    for line in problems:
        print(f"  PROBLEM: {line}")
    if not problems:
        print(f"  backup: {len(kept(manifest))} files of {' and '.join(REPLACED)} as pulled, in {mirror / BACKUP}")
    return manifest, changed, problems


# ---- commands -------------------------------------------------------------------
def cmd_pull(args):
    mirror = Path(args.mirror).resolve()
    if mirror.exists() and (not mirror.is_dir() or any(mirror.iterdir())):
        raise SyncError(f"{mirror} is not empty: pull needs a new folder, so an older state is never mixed in.")
    ftp, host = connect(args.env)
    files, total = {}, 0
    try:
        base = card_folder(ftp)
        for extdata in EXTDATA:
            for path, size in remote_files(ftp, f"/{base}/{extdata}"):
                data = fetch(ftp, path)
                if len(data) != size or fetch(ftp, path) != data:
                    raise SyncError(f"{short(path)}: the size or a second read differs. Nothing was written to the "
                                    "console; start again with a new folder.")
                rel = path.lstrip("/")
                for local in [mirror / rel] + [backup_file(mirror, rel)] * replaced(rel):
                    local.parent.mkdir(parents=True, exist_ok=True)
                    local.write_bytes(data)
                if replaced(rel):
                    backup_file(mirror, rel).chmod(0o444)
                files[rel] = {"size": size, "sha256": sha(data)}
                total += size
                print(f"{short(path)}: {size} bytes, two reads identical")
    except (OSError, EOFError, ftplib.Error) as exc:
        raise SyncError(mask(f"The pull stopped ({type(exc).__name__}: {exc}). Nothing was written to the console; "
                             "start again with a new folder.", host)) from None
    finally:
        close(ftp)
    (mirror / BACKUP).mkdir(parents=True, exist_ok=True)
    sums = "".join(f"{info['sha256']}  ./{rel}\n" for rel, info in sorted(files.items()) if replaced(rel))
    (mirror / BACKUP / SUMS).write_text(sums, "utf-8")   # the list shasum -c and extdata_restore.sh read
    save_manifest(mirror, {"version": 2, "pulled": now(), "pushed": None, "files": files})
    print(f"{len(files)} files, {total} bytes in {mirror}; their sha256 in {mirror / MANIFEST}")
    print(f"backup of {' and '.join(REPLACED)}, never written again: {mirror / BACKUP}")
    return 0


def cmd_status(args):
    _, _, problems = report_state(Path(args.mirror).resolve())
    return 1 if problems else 0


def cmd_push(args):
    mirror = Path(args.mirror).resolve()
    manifest, changed, problems = report_state(mirror)
    if problems:
        raise SyncError("The mirror or its backup does not fit the pull; nothing was sent.")
    if not changed:
        print("Nothing to push.")
        return 0
    if manifest.get("pushed"):
        raise SyncError(f"This mirror was already pushed ({manifest['pushed']['time']}). Its backup is the state "
                        "before that push, not the files a second push would replace. Pull again into a new "
                        "folder for the next change. Nothing was sent.")
    if not args.write:
        print(f"Dry run: {len(changed)} file(s) would replace the console's; the console was not contacted.")
        return 0
    local = {rel: (mirror / rel).read_bytes() for rel in changed}
    ftp, host = connect(args.env)
    progress = {"stage": "checking", "placed": 0, "total": 0}
    try:
        # every file on the console must still be the pulled one (or already ours, after an interrupted push)
        state, new = console_state(ftp, manifest)
        again = "Nothing was replaced; pull again into a new folder and redo the change."
        if new:
            raise SyncError(f"{short(new[0])}: new on the console since the pull. {again}")
        todo = []
        for rel, info in sorted(manifest["files"].items()):
            if rel in local and state.get(rel) == sha(local[rel]):
                print(f"  {short(rel)}: already in place")
            elif rel in local and state.get(rel) in (info["sha256"], None):
                todo.append((rel, local[rel], rel in state))
            elif state.get(rel) != info["sha256"]:
                raise SyncError(f"{short(rel)}: the console's file is not the one that was pulled. {again}")
        clear_temps(ftp, changed)
        bad = replace(ftp, todo, progress)
        if not bad:
            manifest["pushed"] = {"time": now(), "files": {rel: {"size": len(local[rel]), "sha256": sha(local[rel])}
                                                           for rel in changed}}
            save_manifest(mirror, manifest)
    except (OSError, EOFError, ftplib.Error) as exc:
        raise SyncError(stopped("push", progress, exc, host, mirror)) from None
    finally:
        close(ftp)
    if bad:
        print(f"NOT PROVEN: {len(bad)} of {len(changed)} file(s) differ on the console. Put the backup back: "
              f"ftp_sync.py restore --mirror {mirror} --write")
        return 1
    print(f"Pushed and proven: {len(changed)} file(s). The state before it stays in {mirror / BACKUP} (restore puts "
          "it back).")
    return 0


def cmd_restore(args):
    mirror = Path(args.mirror).resolve()
    manifest = load_manifest(mirror)
    problems = backup_problems(mirror, manifest)
    files = kept(manifest)
    print(f"backup {mirror / BACKUP}, pulled {manifest['pulled']}: {len(files)} files of {' and '.join(REPLACED)}")
    for line in problems:
        print(f"  PROBLEM: {line}")
    if problems:
        raise SyncError("The backup is not the state that was pulled; nothing was sent.")
    if not args.write:
        print("Dry run: with --write every file of the backup is compared with the console's and put back where "
              "it differs; the console was not contacted.")
        return 0
    ftp, host = connect(args.env)
    progress = {"stage": "checking", "placed": 0, "total": 0}
    try:
        state, new = console_state(ftp, manifest, REPLACED)
        for rel in new:
            print(f"  {short(rel)}: not in the backup, left on the console")
        todo = [(rel, backup_file(mirror, rel).read_bytes(), rel in state)
                for rel, info in files.items() if state.get(rel) != info["sha256"]]
        print(f"  {len(files) - len(todo)} file(s) on the console are as pulled")
        clear_temps(ftp, files)
        bad = replace(ftp, todo, progress)
        if not bad and manifest.get("pushed"):
            manifest["pushed"] = None
            save_manifest(mirror, manifest)
    except (OSError, EOFError, ftplib.Error) as exc:
        raise SyncError(stopped("restore", progress, exc, host, mirror)) from None
    finally:
        close(ftp)
    if bad:
        print(f"NOT PROVEN: {len(bad)} of {len(todo)} file(s) differ on the console. Run restore again.")
        return 1
    print(f"Restored and proven: {len(todo)} file(s) put back; {' and '.join(REPLACED)} on the console are as "
          "pulled.")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="Pull the HOME Menu's SD extdata from the console over FTP into a local "
                                            "mirror with a backup, push changed files back, each proven by sha256, "
                                            "or put the backup back.")
    sub = p.add_subparsers(dest="command", required=True)
    for name, text in (("pull", "read the three extdata into a new mirror folder with a backup (read only on the "
                                "console)"),
                       ("status", "list the mirror's files that differ from the console's; no connection"),
                       ("push", "replace the changed files on the console (only with --write)"),
                       ("restore", "put the backup's files back onto the console (only with --write)")):
        s = sub.add_parser(name, help=text, description=text)
        s.add_argument("--mirror", required=True, help="the local folder shaped like the SD card's root")
        s.add_argument("--env", type=Path, default=HERE.parent / ".env",
                       help="file with a line CONSOLE_FTP=HOST:PORT, used when the environment has none "
                            "(default: .env in the folder above this script)")
    sub.choices["push"].add_argument("--write", action="store_true", help="really replace the files (default: list)")
    sub.choices["restore"].add_argument("--write", action="store_true",
                                        help="really put the files back (default: check the backup only)")
    args = p.parse_args(argv)
    try:
        return {"pull": cmd_pull, "status": cmd_status, "push": cmd_push, "restore": cmd_restore}[args.command](args)
    except SyncError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
