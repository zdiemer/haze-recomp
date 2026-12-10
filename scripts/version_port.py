"""Record how 01.00-audited guest patches apply to the 01.36 lift.

For each ported patch, every target function must be identical or relocated
in the function map (scripts/version_map.py), and its two lifted bodies must
differ only in address tokens (see patches/port.py), unless the target is
listed in HAND: a changed function audited by hand (scripts/README.md). The
address pairs must be one-to-one across all of the patch's targets, so mapping
the patched text back cannot confuse two addresses. The result is checked by
running each patch, in build order, through port-in, the audited transform
and port-out on the 01.36 module.

Evidence functions are ones a patch's inserted code relies on without
patching (for example, functions whose structure offsets justify a field the
patch reads); they must be identical or relocated, which keeps their constant
operands, including structure offsets, unchanged.

Usage:
  python scripts/version_port.py --old-lift <01.00 generated/ppu> \\
      --new-lift <01.36 generated/ppu> --map <function-map.json> \\
      --old-elf <01.00 EBOOT.ELF> --new-elf <01.36 EBOOT.ELF> \\
      --data-map <version_data_map.py output> [--review <dir>]
"""
from __future__ import annotations

import argparse
import difflib
import importlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from patches import port  # noqa: E402
from version_data_map import BASE, LOAD, Image  # noqa: E402

VERSION = '01.36'
ELF_SHA256 = 'd127c382ba1cdc2fea220e8636586af96950f66705fb89f67799c5cc61f68432'

# Patch -> (patched functions, evidence functions), by 01.00 address.
PORTS = {
    'startup-splash': (('00640440', '006407C0'), ()),
    'movie-poll': (('00718880',), ()),
    'title-prompt': (('005451A0',), ()),
    # The inserted copy reads the network manager's player slots (+c0,
    # 004D11F0), each player's entity handle (+160, 004D1BC8) and display
    # name (+16a, 004D81E0), and the label's 64-byte buffer (+35, 00379EA8).
    'teammate-name': (('0062A280',), ('00379EA8', '004D11F0', '004D1BC8', '004D81E0')),
    # 007246B8 writes the min-LOD the tick computes.
    'texture-fade': (('006A6BE8',), ('007246B8',)),
    'character-lod': (('00245CE8',), ()),
    'guest-pacer': (('00680FA0',), ()),
    'save-status': (('00721F48', '007222B0'), ()),
    'audio-tick': (('00680FA0',), ()),
    'job-wait': (('00682068', '006820B0', '00682538', '0068EFC0', '0071EFE8', '0071F648', '0071F6F0'), ()),
    'job-dispatch-trace': (('00682100', '00682538', '00682648', '00682900', '007E56E0'), ()),
    'slot-copy': (('00682648', '00C07078'), ()),
    'bulk-fill': (('00C11EA8', '00682648'), ()),
    'job-list-wait': (('004771A0', '00477258'), ()),
    'producer-profile': (('00680FA0', '006869F0'), ()),
    'vp-upload': (('0072C368',), ()),
    # The view update calls the projection builder 00689550 with the angle the
    # hook returns; 00684420, which builds the frustum from the result, changed
    # but is downstream of the hook.
    'field-of-view': (('00684CB0',), ('00689550',)),
    # The hook's inserted TOC-7BF8 / -7FD4 lookup reaches the same projection
    # slot in 01.36 (table E59A34, slot 1440770; data map).
    'field-of-view-visor': (('0013E830',), ()),
    'menu-input': (('002E0DD8', '0031B9C0', '002F69D8', '00301C18'), ()),
    'menu-pages': (('00319C68',), ()),
    'menu-material': (('002F1538',), ()),
    'menu-lifetime': (('00317300',), ()),
}

# Targets a patch only reads, from a companion source (scripts/patch.py
# --caller-source / --memmove-source): the raw lifted module, not the chain.
READS = {
    'bulk-fill': ('00682648',),
    'slot-copy': ('00C07078',),
}

# Targets that changed in 01.36, ported by hand: 01.00 address -> 01.36
# counterpart. Lines that match apart from addresses supply the address
# pairs; the rest is reviewed, and the patch module accepts the resulting
# body digest explicitly.
HAND = {
    # The main loop: one block reads the frame clock through a single call
    # instead of two, and the stack frame is 0x10 smaller. The pacing branch
    # and the common frame boundary are unchanged.
    'guest-pacer': {'00680FA0': '0068CDD8'},
    'audio-tick': {'00680FA0': '0068CDD8'},
    'producer-profile': {'00680FA0': '0068CDD8'},
    'vp-upload': {'0072C368': '00738E50'},
    'menu-input': {'0031B9C0': '00323E50', '002F69D8': '002FE308'},
    'menu-pages': {'00319C68': '003220C0'},
    'menu-lifetime': {'00317300': '0031F360'},
    # The save worker: instruction scheduling only.
    'save-status': {'007222B0': '0072EA00'},
}

# The build's patch order (port/CMakeLists.txt); a later patch sees the
# module as earlier ones left it.
ORDER = (
    'local-dispatch', 'field-of-view-visor',
    'guest-pacer', 'job-wait', 'vp-upload', 'job-dispatch-trace', 'slot-copy', 'producer-profile',
    'save-status', 'audio-tick', 'teammate-name', 'texture-fade', 'field-of-view', 'movie-poll',
    'startup-splash',
    'bulk-fill', 'menu-input', 'title-prompt', 'job-list-wait',
    'menu-pages', 'menu-material', 'menu-lifetime', 'character-lod',
)

# Patches the 01.36 lift does not need, with the function that shows why.
UNNEEDED = {
    'local-dispatch': ('000296A0', 'the lifter emits the 0x29788 jump table as a local switch',
                       lambda body: body.count('switch ((uint32_t)ctx->ctr)') == 1
                       and body.count('case 0x') == 9),
}

PORTABLE = {'identical', 'relocated'}


def index(root: Path) -> dict[str, str]:
    modules = {}
    for path in sorted(root.glob('ppu_recomp_*.cpp')):
        text = path.read_bytes().replace(b'\r\n', b'\n').decode('latin1')
        for match in re.finditer(r'^void func_([0-9A-F]{8})\(ppu_context\* ctx\) \{', text, re.M):
            modules[match.group(1)] = path.name
    return modules


def read(root: Path, module: str) -> str:
    return (root / module).read_bytes().replace(b'\r\n', b'\n').decode('latin1')


def body(source: str, name: str) -> str:
    start, end = port.bounds(source, name)
    text = source[start:end]
    if not text.isascii():
        raise ValueError(f'func_{name}: non-ASCII lifted text')
    return text


def pairs(old: str, new: str, name: str) -> list[tuple[str, str]]:
    old_parts, new_parts = port.TOKEN.split(old), port.TOKEN.split(new)
    if old_parts != new_parts:
        raise ValueError(f'func_{name}: bodies differ outside address tokens')
    return list(zip(port.TOKEN.findall(old), port.TOKEN.findall(new)))


def stubs(root: Path) -> dict[str, str]:
    """Import stub address -> NID."""
    found = {}
    for path in sorted(root.glob('ppu_recomp_*.cpp')):
        text = path.read_bytes().decode('latin1')
        found.update(re.findall(r'void func_([0-9A-F]{8})\(ppu_context\* ctx\) \{\r?\n'
                                r'\s+ps3_hle_call\((0x[0-9A-F]+)u, ctx\); return;', text))
    return found


def aligned_pairs(old: str, new: str, same_function, same_entry, verified) -> tuple[list[tuple[str, str]], int]:
    """Address pairs from the lines that match apart from address tokens, and
    the number of lines that do not (a hand-audited target). A line whose call
    targets are not counterparts counts as changed, and so does one whose
    pairs contradict others: lines with calls, checked against the function
    map, are taken first, then the rest only where consistent with them."""
    old_lines, new_lines = old.split('\n'), new.split('\n')
    shape = lambda line: port.TOKEN.sub('#', line)  # noqa: E731
    matcher = difflib.SequenceMatcher(None, [shape(x) for x in old_lines],
                                      [shape(x) for x in new_lines], autojunk=False)
    candidates, changed = [], 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != 'equal':
            changed += max(i2 - i1, j2 - j1)
            continue
        for a, b in zip(old_lines[i1:i2], new_lines[j1:j2]):
            line = list(zip(port.TOKEN.findall(a), port.TOKEN.findall(b)))
            small = [(x, y) for x, y in line if x != y and x.startswith('0x') and int(x, 16) < 0x10000]
            if all(same_function(x[5:], y[5:]) for x, y in line if x.startswith('func_')) \
                    and same_entry(a, b) and all(p in verified for p in small):
                candidates.append(line)
            else:
                changed += 1
    forward, inverse = dict(verified), {b: a for a, b in verified}
    found = []
    for calls in (True, False):
        for line in candidates:
            if any(x.startswith('func_') for x, _ in line) != calls:
                continue
            if all(forward.get(x, y) == y and inverse.get(y, x) == x for x, y in line):
                forward.update(line)
                inverse.update((y, x) for x, y in line)
                found.extend(line)
            else:
                changed += 1
    return found, changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--old-lift', type=Path, required=True)
    parser.add_argument('--new-lift', type=Path, required=True)
    parser.add_argument('--map', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=ROOT / 'patches' / 'port_0136.json')
    parser.add_argument('--review', type=Path, help="write each hand-ported target's difference from 01.00 here")
    parser.add_argument('--old-elf', type=Path, required=True)
    parser.add_argument('--new-elf', type=Path, required=True)
    parser.add_argument('--data-map', type=Path, required=True, help='output of version_data_map.py')
    args = parser.parse_args()
    data = json.loads(args.data_map.read_text())
    old_image, new_image = Image(args.old_elf), Image(args.new_elf)
    old_toc, new_toc = int(data['old_toc'], 16), int(data['new_toc'], 16)

    def entries(old_body: str, new_body: str):
        """A check that two aligned lines load the same TOC entries: each
        entry's value must be a data-map pair (hand-ported targets only)."""
        def base(text, image, toc):
            found = BASE.search(text)
            return image.word(toc + int(found.group(1), 16)) if found else None
        bases = base(old_body, old_image, old_toc), base(new_body, new_image, new_toc)

        def check(old_line: str, new_line: str) -> bool:
            for (old_reg, old_off), (new_reg, new_off) in zip(LOAD.findall(old_line), LOAD.findall(new_line)):
                if old_reg != new_reg:
                    return False
                if old_reg == '2':
                    old_entry, new_entry = old_toc + int(old_off, 16), new_toc + int(new_off, 16)
                elif None in bases:
                    return False
                else:
                    old_entry, new_entry = bases[0] + int(old_off, 16), bases[1] + int(new_off, 16)
                old_value, new_value = old_image.word(old_entry), new_image.word(new_entry)
                if old_value is None or data['map'].get(f'{old_value:08X}') != f'{new_value:08X}':
                    return False
            return True
        return check

    inverse_data = {}
    for old_key, new_key in data['map'].items():
        inverse_data.setdefault(new_key, set()).add(old_key)

    def entry_pairs(old_body: str, new_body: str) -> list[tuple[str, str]]:
        """Translate every TOC load of a hand-ported body by the data it names:
        the 01.00 offset, in the same table, whose entry holds the mapped data."""
        def base(text, image, toc):
            found = BASE.search(text)
            return image.word(toc + int(found.group(1), 16)) if found else None
        old_base, new_base = base(old_body, old_image, old_toc), base(new_body, new_image, new_toc)
        out = []
        for register, offset in set(LOAD.findall(new_body)):
            new_table, old_table = (new_toc, old_toc) if register == '2' else (new_base, old_base)
            if new_table is None or old_table is None:
                continue
            new_value = new_image.word(new_table + int(offset, 16))
            olds = inverse_data.get(f'{new_value:08X}', ()) if new_value is not None else ()
            matches = [o for o in range(-0x8000, 0x8000, 4)
                       if f'{old_image.word(old_table + o) or 0:08X}' in olds]
            if len(matches) == 1 and (matches[0] < 0) == offset.startswith('-'):
                out.append((f'0x{abs(matches[0]):X}', offset.lstrip('-')))
        return out

    fmap = {e['old']: e for e in json.loads(args.map.read_text())}
    old_modules, new_modules = index(args.old_lift), index(args.new_lift)
    defined = set(new_modules)
    header = (args.new_lift / 'ppu_recomp.h').read_text(encoding='latin1')
    declared = set(re.findall(r'\bfunc_([0-9A-F]{8})\b', header))

    old_stubs, new_stubs = stubs(args.old_lift), stubs(args.new_lift)

    def same_function(old: str, new: str) -> bool:
        if old in old_stubs or new in new_stubs:
            return old_stubs.get(old) == new_stubs.get(new)
        hand = {pair for targets in HAND.values() for pair in targets.items()}
        return fmap.get(old, {}).get('new') == new or (old, new) in hand

    def counterpart(old: str, purpose: str) -> dict:
        entry = fmap.get(old)
        if not entry or entry['status'] not in PORTABLE or not entry['new']:
            status = entry['status'] if entry else 'unmapped'
            raise ValueError(f'{purpose} func_{old} is {status} in {VERSION}; port it by hand')
        return entry

    table = {'version': VERSION, 'elf_sha256': ELF_SHA256,
             'generator': 'scripts/version_port.py', 'patches': {}}
    for name, (old, reason, check) in UNNEEDED.items():
        entry = fmap[old]
        new_body = body(read(args.new_lift, new_modules[entry['new']]), entry['new'])
        if not check(new_body):
            raise ValueError(f'{name}: func_{entry["new"]} no longer shows: {reason}')
        table['patches'][name] = {'unneeded': {
            'function': entry['new'], 'sha256': port.digest(new_body), 'reason': reason}}

    missing = (set(PORTS) | set(HAND)) - set(ORDER)
    if missing:
        raise ValueError(f'add {", ".join(sorted(missing))} to ORDER')
    # Each module as the build sees it, in both versions: earlier patches
    # already applied.
    current: dict[str, str] = {}
    old_current: dict[str, str] = {}

    def module_text(module_name: str) -> str:
        return current.setdefault(module_name, read(args.new_lift, module_name))

    def old_module_text(module_name: str) -> str:
        return old_current.setdefault(module_name, read(args.old_lift, module_name))

    # A hand-ported function's address pairs, from its first port. A later
    # patch on the same function sees it instrumented by earlier patches, which
    # is not re-aligned: their inserted lines would pair by shape alone.
    hand_pairs: dict[tuple[str, str], tuple[list[tuple[str, str]], int]] = {}

    for name in (n for n in ORDER if n in PORTS):
        targets, evidence = PORTS[name]
        functions, forward, inverse = {}, {}, {}
        reads = READS.get(name, ())
        for old in targets:
            hand = HAND.get(name, {}).get(old)
            entry = {'new': hand, 'status': 'changed'} if hand else counterpart(old, f'{name} target')
            if old in reads:
                old_body = body(read(args.old_lift, old_modules[old]), old)
                new_body = body(read(args.new_lift, new_modules[entry['new']]), entry['new'])
            else:
                old_body = body(old_module_text(old_modules[old]), old)
                new_body = body(module_text(new_modules[entry['new']]), entry['new'])
            if hand and (old, hand) in hand_pairs:
                first, changed_lines = hand_pairs[old, hand]
                found = sorted(port.with_constants(dict(first)).items())
            elif hand:
                verified = entry_pairs(old_body, new_body)
                found, changed_lines = aligned_pairs(old_body, new_body, same_function,
                                                     entries(old_body, new_body), set(verified))
                found += verified
            else:
                found, changed_lines = pairs(old_body, new_body, old), 0
            for a, b in found:
                if forward.setdefault(a, b) != b or inverse.setdefault(b, a) != a:
                    raise ValueError(f'{name}: address {a} -> {b} is not one-to-one across targets')
            if hand and (old, hand) not in hand_pairs:
                # A 01.36-only token that equals a 01.00 address would be
                # mapped on the way back. Give it a marked stand-in.
                paired = {b for _, b in found}
                for token in sorted(set(port.TOKEN.findall(new_body)) - paired):
                    if forward.get(token, token) != token:
                        stand_in = '0xF0136' + token[2:].upper() if token.startswith('0x') else None
                        if not stand_in or stand_in in forward or stand_in in old_body:
                            raise ValueError(f'{name}: 01.36-only {token} collides with a 01.00 address')
                        found.append((stand_in, token))
                        forward[stand_in] = token
                        inverse[token] = stand_in
                hand_pairs[old, hand] = (found, changed_lines)
            changed = sorted({(a, b) for a, b in found if a != b})
            mapping, reverse = dict(changed), {b: a for a, b in changed}
            ported = port.substitute(new_body, reverse)
            if port.substitute(ported, mapping) != new_body:
                lines = zip(port.substitute(ported, mapping).split('\n'), new_body.split('\n'))
                bad = next((a, b) for a, b in lines if a != b)
                raise ValueError(f'{name}: func_{entry["new"]} does not survive the address round trip: '
                                 f'{bad[1].strip()!r} comes back as {bad[0].strip()!r}')
            if not hand and ported != old_body:
                raise ValueError(f'{name}: func_{entry["new"]} differs from 01.00 beyond addresses')
            record = {'new': entry['new'], 'module': new_modules[entry['new']],
                      'status': entry['status'], 'old_sha256': port.digest(ported),
                      'new_sha256': port.digest(new_body), 'pairs': [list(p) for p in changed]}
            if old in reads:
                record['read'] = True
            if hand:
                # Audited by hand: the patch module lists old_sha256 as an
                # accepted body; these lines differ from 01.00 beyond addresses.
                record['changed_lines'] = changed_lines
                print(f'{name}: hand-ported func_{entry["new"]}: {changed_lines} changed line(s), '
                      f'ported digest {record["old_sha256"]}')
                if args.review:
                    args.review.mkdir(parents=True, exist_ok=True)
                    (args.review / f'{name}-{old}.diff').write_text('\n'.join(difflib.unified_diff(
                        old_body.split('\n'), ported.split('\n'), f'01.00 func_{old}',
                        f'01.36 func_{entry["new"]} in 01.00 addresses', lineterm='')) + '\n')
                    (args.review / f'{name}-{old}.ported.txt').write_text(ported, encoding='ascii')
            functions[old] = record
        record = {'functions': functions}
        if evidence:
            record['evidence'] = {old: {'new': counterpart(old, f'{name} evidence')['new'],
                                        'status': fmap[old]['status']} for old in evidence}
        table['patches'][name] = record

        # Run the audited transform through the port on each 01.36 module.
        module = importlib.import_module('patches.patch_' + name.replace('-', '_'))
        new_reads = tuple(read(args.new_lift, functions[old]['module']) for old in reads)
        for module_name in sorted({f['module'] for f in functions.values() if not f.get('read')}):
            source = module_text(module_name)
            loaded = {'patches': {name: record}}
            original_load, port.load = port.load, lambda version: loaded
            try:
                result = port.apply(name, VERSION, source, module.patch, module=module_name, reads=new_reads)
            finally:
                port.load = original_load
            if result == source:
                raise ValueError(f'{name}: no change on {module_name}')
            current[module_name] = result
            stale = {a for f in functions.values() for a, b in f['pairs'] if a != b and a.startswith('0x')}
            left = (set(port.TOKEN.findall(result)) - set(port.TOKEN.findall(source))) & stale
            if left:
                raise ValueError(f'{name}: inserted code on {module_name} keeps 01.00 address(es) '
                                 f'{", ".join(sorted(left))}')
            names = re.compile(r'\b(?:func|loc)_[0-9A-F]{8}\b')
            introduced = set(names.findall(result)) - set(names.findall(source))
            for token in sorted(introduced):
                if not token.startswith('func_') or token[5:] not in defined | declared:
                    raise ValueError(f'{name}: ported code names {token}, absent from {VERSION}')
        # The same patch on the 01.00 chain, for later patches' 01.00 bodies.
        old_reads = tuple(read(args.old_lift, old_modules[old]) for old in reads)
        groups: dict[str, list[str]] = {}
        for old in targets:
            if old not in reads:
                groups.setdefault(old_modules[old], []).append(old)
        for module_name, present in groups.items():
            split = {'addresses': tuple(present)} if len(groups) > 1 else {}
            old_current[module_name] = module.patch(old_module_text(module_name), *old_reads, **split)
        print(f'{name}: {len(functions)} function(s), '
              f'{sum(len(f["pairs"]) for f in functions.values())} address pair(s)')

    args.output.write_text(json.dumps(table, indent=1) + '\n', encoding='utf-8', newline='\n')
    print(f'wrote {args.output}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
