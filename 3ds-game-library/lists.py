"""List the games of a library folder: writes web/hub-n3ds.json and web/hub-nds.json into the data dir.

python3 -I lists.py --data DIR LIBRARY_DIR
LIBRARY_DIR (only read) holds n3ds/ with .cia files and nds/ with .nds files and .zip files of one .nds each, no
subfolders. A game's name is the file's own name as .nds, safe for an SD card, also for a zip; the size is that of the
ROM, unpacked. A zip whose game is there as .nds too is left out.
"""
import argparse, errno, json, re, sys, unicodedata, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not add the script directory
import env


MAX_BASE = 255 - len('.nds') - len('.part')  # FAT32 names hold 255 UTF-16 units; .part: a copy in progress


class LeftOut(Exception):
    """Why a file is not in the lists."""


def nfc(name):
    return unicodedata.normalize('NFC', name)  # a share mounted on macOS can give decomposed names


def files(folder, endings):
    """The files with one of these endings, by name; names every other entry except dotfiles."""
    found = []
    for path in sorted(folder.iterdir(), key=lambda p: nfc(p.name).lower()):
        if path.name.startswith('.'): continue
        if path.suffix.lower() in endings and path.is_file(): found.append(path)
        else: print(f'left out: {folder.name}/{path.name}: not a {" or ".join(endings)} file')
    return found


def sd_name(path):
    """The name of the game's .nds on a FAT32 card: that of the library file, whatever the ROM in a zip is called."""
    base = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', '_', nfc(path.stem)).lstrip(' ').rstrip('. ') or '_'
    if re.fullmatch(r'(con|prn|aux|nul|com\d|lpt\d)', base, re.IGNORECASE | re.ASCII): base = '_' + base
    if len(base.encode('utf-16-le')) > 2 * MAX_BASE:
        base = base.encode('utf-16-le')[:2 * MAX_BASE].decode('utf-16-le', 'ignore').rstrip('. ')
    return base + '.nds'


def title(path):
    """The game's name without a leading release number, to find a zip and a loose .nds of one game."""
    return re.sub(r'^[0-9a-z]\d{3} - ', '', sd_name(path).lower())


def zipped_size(path):
    """The unpacked size of the one .nds in the zip, from the zip's table of contents."""
    try:
        with zipfile.ZipFile(path) as z:
            roms = [i for i in z.infolist() if i.filename.lower().endswith('.nds')]
    except (zipfile.BadZipFile, NotImplementedError, UnicodeDecodeError) as e:
        raise LeftOut(f'not a readable zip ({e})')
    except OSError as e:
        # Python 3.9 seeks to where a damaged zip points; any other error is the disk's or the share's, not the zip's
        if e.errno != errno.EINVAL: raise
        raise LeftOut(f'not a readable zip ({e})')
    roms = [i for i in roms if not i.filename.rsplit('/', 1)[-1].startswith('._')]  # macOS adds a ._ file per file
    if len(roms) != 1: raise LeftOut(f'{len(roms)} .nds files in the zip, expected one')
    if roms[0].flag_bits & 0x41: raise LeftOut('the zip is encrypted')
    if not roms[0].file_size: raise LeftOut('the .nds in the zip is empty')
    if not 0 <= roms[0].header_offset <= path.stat().st_size - 30 - roms[0].compress_size:  # 30: its header
        raise LeftOut('not a readable zip (its .nds lies outside the file)')
    return roms[0].file_size


def list_n3ds(folder):
    return [dict(name=nfc(p.name), size=p.stat().st_size) for p in files(folder, ['.cia'])]


def list_nds(folder):
    found = files(folder, ['.nds', '.zip'])
    loose = {title(p): p.name for p in found if p.suffix.lower() == '.nds'}
    games = []
    for p in found:
        try:
            if p.suffix.lower() == '.nds': size = p.stat().st_size
            elif title(p) in loose: raise LeftOut(f'same game as {loose[title(p)]}')
            else: size = zipped_size(p)
        except LeftOut as e: print(f'left out: {folder.name}/{p.name}: {e}'); continue
        games.append(dict(name=sd_name(p), file=nfc(p.name), size=size))
    return dict(games=games)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); env.add_data(ap)
    ap.add_argument('library', metavar='LIBRARY_DIR', type=Path)
    a = ap.parse_args()
    web = Path(a.data) / 'web'
    try:
        # both folders are read before anything is written: a share that fails halfway leaves the old lists alone
        n3ds, nds = list_n3ds(a.library / 'n3ds'), list_nds(a.library / 'nds')
        web.mkdir(exist_ok=True)
        for name, doc in (('hub-n3ds.json', n3ds), ('hub-nds.json', nds)):
            (web / name).write_text(json.dumps(doc, indent=1), encoding='utf-8')
    except OSError as e:
        sys.exit(f'error: {e}')
    print(f'3DS: {len(n3ds)} files, {sum(g["size"] for g in n3ds)/2**30:.1f} GiB; '
          f'DS: {len(nds["games"])} files, {sum(g["size"] for g in nds["games"])/2**30:.2f} GiB')


if __name__ == '__main__':
    main()
