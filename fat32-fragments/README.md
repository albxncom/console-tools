# fat32-fragments

Counts how many on-disk fragments each file in a folder of a FAT32 volume has, by reading the raw device. Useful when a flashcart, nds-bootstrap or a console's SD loader stutters or fails and you want to rule out fragmented ROMs. Works on any FAT32 card (3DS, DSi, Switch, flashcarts). Read only: it opens the device read-only and never writes.

## Usage

```sh
diskutil list                                   # macOS: find the card, e.g. disk4, partition disk4s1
sudo python3 -I fatfrag.py /dev/rdisk4s1 /roms/nds /roms/gba
```

Linux: `sudo python3 -I fatfrag.py /dev/sdb1 /roms/nds`. Unmount the card first, or at least make sure nothing writes to it while it runs.

Output per folder: the number of files and how many are contiguous, then one line per file (fragments, size, name), most fragmented first. A file with 1 fragment is contiguous.

Stdlib only, Python 3.8+. Only FAT32 (not exFAT or FAT16).
