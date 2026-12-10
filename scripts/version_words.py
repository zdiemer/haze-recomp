"""Find 01.36 counterparts of instruction words that native code guards on.

Native hooks check that the guest still has the instructions they were
audited against, for example `lwz r3,0x28c(r3)` at a known address, which
pins a structure offset. For each 01.00 address, this finds the function
containing it, that function's 01.36 counterpart (function map, or --pair
for a hand-audited one), and the instructions there with the same opcode and
registers (the high 16 bits for D-form loads and stores). A different low
half is a changed displacement: a structure that grew or a TOC entry that
moved. Several candidates mean the guard needs reading by hand.

Usage:
  python scripts/version_words.py --old-elf <01.00 EBOOT.ELF> --new-elf <01.36 EBOOT.ELF> \\
      --old-functions <01.00 analysis/EBOOT.functions.json> \\
      --new-functions <01.36 analysis/EBOOT.functions.json> \\
      --map <function-map.json> [--pair OLD=NEW ...] ADDRESS ...
"""
from __future__ import annotations

import argparse
import bisect
import json
from pathlib import Path

from version_data_map import Image


def functions(path: Path) -> tuple[list[int], dict[int, int]]:
    rows = json.loads(path.read_text())
    sizes = {int(f['start'], 16): int(f.get('size', 0) or 0) for f in rows}
    return sorted(sizes), sizes


def containing(starts: list[int], address: int) -> int | None:
    i = bisect.bisect_right(starts, address) - 1
    return starts[i] if i >= 0 else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--old-elf', type=Path, required=True)
    parser.add_argument('--new-elf', type=Path, required=True)
    parser.add_argument('--old-functions', type=Path, required=True)
    parser.add_argument('--new-functions', type=Path, required=True)
    parser.add_argument('--map', type=Path, required=True)
    parser.add_argument('--pair', action='append', default=[], help='OLD=NEW function counterpart')
    parser.add_argument('addresses', nargs='+')
    args = parser.parse_args()
    old, new = Image(args.old_elf), Image(args.new_elf)
    old_starts, _ = functions(args.old_functions)
    new_starts, new_sizes = functions(args.new_functions)
    fmap = {e['old']: e for e in json.loads(args.map.read_text())}
    pairs = {int(a, 16): int(b, 16) for a, b in (p.split('=') for p in args.pair)}
    for text in args.addresses:
        address = int(text, 16)
        word = old.word(address)
        start = containing(old_starts, address)
        if start is None or word is None:
            print(f'{address:08X}: not in a 01.00 function')
            continue
        entry = fmap.get(f'{start:08X}', {})
        target = pairs.get(start) or (int(entry['new'], 16) if entry.get('new') else None)
        if target is None:
            print(f'{address:08X} {word:08X} in {start:08X} ({entry.get("status", "unmapped")}): '
                  'no counterpart; pass --pair')
            continue
        size = new_sizes.get(target) or (new_starts[bisect.bisect_right(new_starts, target)] - target)
        offset = address - start
        hits = [a for a in range(target, target + size, 4) if (new.word(a) or 0) >> 16 == word >> 16]
        exact = [a for a in hits if new.word(a) == word]
        best = sorted(hits, key=lambda a: abs((a - target) - offset))
        shown = ', '.join(f'{a:08X}={new.word(a):08X}' for a in best[:4])
        print(f'{address:08X} {word:08X} in {start:08X}+{offset:X} -> {target:08X} '
              f'({entry.get("status", "hand")}): {len(hits)} same-opcode, {len(exact)} exact; nearest {shown}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
