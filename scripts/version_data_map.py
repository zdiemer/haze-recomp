"""Map data addresses between two application versions of Haze.

Haze reaches its globals, strings, vtables and function descriptors through
TOC entries: r2 holds the TOC base and most functions load a minimal-TOC base
into r30 from it. For every function pair the function map (version_map.py)
marks identical or relocated, the two lifted bodies differ only in address
tokens, so their TOC loads line up one to one. Each aligned load names an
entry in both ELFs; the two entry values are a candidate pair of data
addresses. Candidates are counted over all functions.

Output JSON: {"old_toc", "new_toc", "map": {old: new} for addresses whose
candidates all agree, "conflicts": {old: {new: votes}}, "votes": {old: n}}.

Query:  python scripts/version_data_map.py --lookup map.json F48DD4 137A390
"""
from __future__ import annotations

import argparse
import json
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path

TOKEN = re.compile(r'\b(?:func|loc)_[0-9A-F]{8}\b|\b0x[0-9A-Fa-f]+')
BASE = re.compile(r'ctx->gpr\[30\] = vm_read32\(ctx->gpr\[2\] \+ (-?0x[0-9A-F]+)\);')
LOAD = re.compile(r'vm_read32\(ctx->gpr\[(2|30)\] \+ (-?0x[0-9A-F]+)\)')
TOC = re.compile(r'ctx->gpr\[2\] = (0x[0-9A-F]+)ULL;')
FUNCTION = re.compile(r'^void func_([0-9A-F]{8})\(ppu_context\* ctx\) \{', re.M)


class Image:
    def __init__(self, path: Path):
        data = path.read_bytes()
        phoff = struct.unpack_from('>Q', data, 0x20)[0]
        size, count = struct.unpack_from('>HH', data, 0x36)
        self.segments = []
        for i in range(count):
            kind, _, offset, vaddr, _, filesz, _, _ = struct.unpack_from('>IIQQQQQQ', data, phoff + i * size)
            if kind == 1:
                self.segments.append((vaddr, data[offset:offset + filesz]))

    def descriptors(self, toc: int) -> dict[int, int]:
        """Code address -> descriptor address, for (code, toc) word pairs."""
        out = {}
        for base, data in self.segments:
            for offset in range(0, len(data) - 7, 4):
                code, entry_toc = struct.unpack_from('>II', data, offset)
                if entry_toc == toc and 0x10000 <= code < 0x02000000 and code % 4 == 0:
                    out.setdefault(code, base + offset)
        return out

    def word(self, address: int) -> int | None:
        for base, data in self.segments:
            if base <= address and address + 4 <= base + len(data):
                return struct.unpack_from('>I', data, address - base)[0]
        return None


def bodies(root: Path) -> dict[str, str]:
    out = {}
    for path in sorted(root.glob('ppu_recomp_*.cpp')):
        text = path.read_bytes().decode('latin1').replace('\r\n', '\n')
        starts = [(m.start(), m.group(1)) for m in FUNCTION.finditer(text)]
        for (start, name), (end, _) in zip(starts, starts[1:] + [(len(text), '')]):
            out[name] = text[start:end]
    return out


def toc_value(texts) -> int:
    counts = Counter(v for text in texts for v in TOC.findall(text))
    return int(counts.most_common(1)[0][0], 16)


def vtables(old_image, new_image, old_descriptors, new_descriptors, descriptor_map, votes):
    """Pair vtables: runs of descriptor pointers whose mapped slots line up in
    the new data. Votes every slot address of an aligned run."""
    where = defaultdict(list)
    for base, data in new_image.segments:
        for offset in range(0, len(data) - 3, 4):
            word = struct.unpack_from('>I', data, offset)[0]
            if word in new_descriptors:
                where[word].append(base + offset)
    for base, data in old_image.segments:
        words = [struct.unpack_from('>I', data, o)[0] for o in range(0, len(data) - 3, 4)]
        i = 0
        while i < len(words):
            if words[i] not in old_descriptors:
                i += 1
                continue
            j = i
            while j < len(words) and words[j] in old_descriptors:
                j += 1
            if j - i >= 3:
                starts = Counter()
                mapped = 0
                for k in range(i, j):
                    target = descriptor_map.get(words[k])
                    if target is None:
                        continue
                    mapped += 1
                    for address in where.get(target, ()):
                        starts[address - 4 * (k - i)] += 1
                best = starts.most_common(2)
                if best and best[0][1] >= max(2, mapped // 2 + 1) and (len(best) == 1 or best[1][1] < best[0][1]):
                    for k in range(j - i):
                        votes[base + 4 * (i + k)][best[0][0] + 4 * k] += 1
            i = j


def build(args) -> dict:
    rows = json.loads(args.map.read_text())
    old_bodies, new_bodies = bodies(args.old_lift), bodies(args.new_lift)
    old_image, new_image = Image(args.old_elf), Image(args.new_elf)
    old_toc = toc_value(old_bodies.values())
    new_toc = toc_value(new_bodies.values())
    votes: dict[int, Counter] = defaultdict(Counter)
    used = 0
    for row in rows:
        if row['status'] not in ('identical', 'relocated') or not row['new']:
            continue
        old, new = old_bodies.get(row['old']), new_bodies.get(row['new'])
        if old is None or new is None or TOKEN.split(old) != TOKEN.split(new):
            continue
        used += 1
        old_base = new_base = None
        for old_line, new_line in zip(old.split('\n'), new.split('\n')):
            ob, nb = BASE.search(old_line), BASE.search(new_line)
            if ob and nb:
                old_base = old_image.word(old_toc + int(ob.group(1), 16))
                new_base = new_image.word(new_toc + int(nb.group(1), 16))
                if old_base is not None and new_base is not None:
                    votes[old_base][new_base] += 1
                continue
            if 'ctx->lr = ' not in old_line:
                # Address constants the lifter folded from addis/addi pairs.
                for a, b in zip(TOKEN.findall(old_line), TOKEN.findall(new_line)):
                    if a != b and a.startswith('0x') and int(a, 16) >= 0x10000 and int(b, 16) >= 0x10000:
                        votes[int(a, 16)][int(b, 16)] += 1
            for (oreg, ooff), (nreg, noff) in zip(LOAD.findall(old_line), LOAD.findall(new_line)):
                if oreg != nreg:
                    continue
                if oreg == '2':
                    oe, ne = old_toc + int(ooff, 16), new_toc + int(noff, 16)
                elif old_base is not None and new_base is not None:
                    oe, ne = old_base + int(ooff, 16), new_base + int(noff, 16)
                else:
                    continue
                ov, nv = old_image.word(oe), new_image.word(ne)
                if ov is not None and nv is not None:
                    votes[ov][nv] += 1
    # Function descriptors (code address, TOC): pair them through the function map.
    old_opd, new_opd = old_image.descriptors(old_toc), new_image.descriptors(new_toc)
    descriptor_map = {}
    for row in rows:
        if row['new'] and row['status'] in ('identical', 'relocated'):
            a, b = old_opd.get(int(row['old'], 16)), new_opd.get(int(row['new'], 16))
            if a is not None and b is not None:
                votes[a][b] += 1
                descriptor_map[a] = b
    vtables(old_image, new_image, set(old_opd.values()), set(new_opd.values()), descriptor_map, votes)
    mapping, conflicts = {}, {}
    for old_value, counts in sorted(votes.items()):
        key = f'{old_value:08X}'
        if len(counts) == 1:
            mapping[key] = f'{next(iter(counts)):08X}'
        else:
            conflicts[key] = {f'{v:08X}': n for v, n in counts.most_common()}
    return {'old_toc': f'{old_toc:08X}', 'new_toc': f'{new_toc:08X}', 'functions': used,
            'map': mapping, 'conflicts': conflicts,
            'votes': {f'{k:08X}': sum(c.values()) for k, c in sorted(votes.items())}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--old-lift', type=Path)
    parser.add_argument('--new-lift', type=Path)
    parser.add_argument('--map', type=Path, help='function map from version_map.py')
    parser.add_argument('--old-elf', type=Path)
    parser.add_argument('--new-elf', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--lookup', type=Path, help='data map to query')
    parser.add_argument('addresses', nargs='*')
    args = parser.parse_args()
    if args.lookup:
        table = json.loads(args.lookup.read_text())
        for address in args.addresses:
            key = f'{int(address, 16):08X}'
            if key in table['map']:
                print(f'{key} -> {table["map"][key]} ({table["votes"][key]} loads)')
            elif key in table['conflicts']:
                print(f'{key} -> conflicting {table["conflicts"][key]}')
            else:
                print(f'{key} -> not referenced through a matched TOC load')
        return 0
    if not all((args.old_lift, args.new_lift, args.map, args.old_elf, args.new_elf, args.output)):
        parser.error('building a map needs --old-lift, --new-lift, --map, --old-elf, --new-elf and --output')
    table = build(args)
    args.output.write_text(json.dumps(table, indent=1) + '\n')
    print(f'{table["functions"]} functions: {len(table["map"])} addresses mapped, '
          f'{len(table["conflicts"])} conflicting; TOC {table["old_toc"]} -> {table["new_toc"]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
