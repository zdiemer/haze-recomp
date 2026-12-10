"""Record how 01.00-audited guest patches apply to the 01.36 lift.

For each ported patch, every target function must be identical or relocated
in the function map (scripts/version_map.py), and its two lifted bodies must
differ only in address tokens (see patches/port.py). The address pairs must be
one-to-one across all of the patch's targets, so mapping the patched text back
cannot confuse two addresses. The result is checked by running each patch
through port-in, the audited transform and port-out on the 01.36 module.

Evidence functions are ones a patch's inserted code relies on without
patching (for example, functions whose structure offsets justify a field the
patch reads); they must be identical or relocated, which keeps their constant
operands, including structure offsets, unchanged.

Usage:
  python scripts/version_port.py --old-lift <01.00 generated/ppu> \\
      --new-lift <01.36 generated/ppu> --map <function-map.json>
"""
from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from patches import port  # noqa: E402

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
}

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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--old-lift', type=Path, required=True)
    parser.add_argument('--new-lift', type=Path, required=True)
    parser.add_argument('--map', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=ROOT / 'patches' / 'port_0136.json')
    args = parser.parse_args()

    fmap = {e['old']: e for e in json.loads(args.map.read_text())}
    old_modules, new_modules = index(args.old_lift), index(args.new_lift)
    defined = set(new_modules)
    header = (args.new_lift / 'ppu_recomp.h').read_text(encoding='latin1')
    declared = set(re.findall(r'\bfunc_([0-9A-F]{8})\b', header))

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

    for name, (targets, evidence) in PORTS.items():
        functions, forward, inverse = {}, {}, {}
        for old in targets:
            entry = counterpart(old, f'{name} target')
            old_body = body(read(args.old_lift, old_modules[old]), old)
            new_body = body(read(args.new_lift, new_modules[entry['new']]), entry['new'])
            for a, b in pairs(old_body, new_body, old):
                if forward.setdefault(a, b) != b or inverse.setdefault(b, a) != a:
                    raise ValueError(f'{name}: address {a} -> {b} is not one-to-one across targets')
            changed = sorted({(a, b) for a, b in pairs(old_body, new_body, old) if a != b})
            record = {'new': entry['new'], 'module': new_modules[entry['new']],
                      'status': entry['status'], 'old_sha256': port.digest(old_body),
                      'new_sha256': port.digest(new_body), 'pairs': [list(p) for p in changed]}
            mapping = dict(changed)
            assert port.substitute(old_body, mapping) == new_body
            assert port.substitute(new_body, {b: a for a, b in changed}) == old_body
            functions[old] = record
        record = {'functions': functions}
        if evidence:
            record['evidence'] = {old: {'new': counterpart(old, f'{name} evidence')['new'],
                                        'status': fmap[old]['status']} for old in evidence}
        table['patches'][name] = record

        # Run the audited transform through the port on each 01.36 module.
        module = importlib.import_module('patches.patch_' + name.replace('-', '_'))
        for module_name in sorted({f['module'] for f in functions.values()}):
            source = read(args.new_lift, module_name)
            loaded = {'patches': {name: record}}
            original_load, port.load = port.load, lambda version: loaded
            try:
                result = port.apply(name, VERSION, source, module.patch)
            finally:
                port.load = original_load
            if result == source:
                raise ValueError(f'{name}: no change on {module_name}')
            names = re.compile(r'\b(?:func|loc)_[0-9A-F]{8}\b')
            introduced = set(names.findall(result)) - set(names.findall(source))
            for token in sorted(introduced):
                if not token.startswith('func_') or token[5:] not in defined | declared:
                    raise ValueError(f'{name}: ported code names {token}, absent from {VERSION}')
        print(f'{name}: {len(functions)} function(s), '
              f'{sum(len(f["pairs"]) for f in functions.values())} address pair(s)')

    args.output.write_text(json.dumps(table, indent=1) + '\n', encoding='utf-8', newline='\n')
    print(f'wrote {args.output}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
