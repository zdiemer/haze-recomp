"""Apply 01.00-audited guest patches to another application version's lift.

A ported function is one whose 01.36 lift is the 01.00 lift with only code
and data addresses changed (branch targets, call targets, return addresses,
TOC and minimal-TOC values). `scripts/version_port.py` records, per patch,
each target function's 01.36 name, the SHA-256 of both bodies and the address
pairs that turn one into the other, after checking that the pairs map the
whole body exactly in both directions.

Applying a patch on 01.36 then runs the audited 01.00 transform unchanged:

1. port_in: check each target's 01.36 body against its recorded hash and
   rewrite it to the 01.00 body (the patch's own digest check runs on that).
2. The patch.
3. port_out: map the patched regions back to 01.36 addresses. The text
   between the regions must come through the patch unchanged.

Code the patch inserts is mapped too, so its 01.00 labels and call targets
become the 01.36 ones. Anything else the patch depends on (structure offsets,
data the native side reads) is recorded as evidence by the generator and
reviewed by hand; this module only moves addresses.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

DEFAULT_VERSION = '01.00'
VERSIONS = {'01.00': None, '01.36': 'port_0136.json'}

# Address-bearing tokens in the lifted text. Suffixes such as ULL stay outside.
TOKEN = re.compile(r'\b(?:func|loc)_[0-9A-F]{8}\b|\b0x[0-9A-Fa-f]+')

# Transforms that do not read the lifted PPU code.
VERSION_INDEPENDENT = frozenset({'savedata'})


def entry(name: str) -> str:
    return f'void func_{name}(ppu_context* ctx) {{'


def bounds(source: str, name: str) -> tuple[int, int]:
    """The span the patches treat as a function: its definition up to the next."""
    head = entry(name)
    if source.count(head) != 1:
        raise ValueError(f'expected exactly one func_{name} definition')
    start = source.index(head)
    end = source.find('\nvoid ', start + len(head))
    return start, len(source) if end < 0 else end


def digest(text: str) -> str:
    return hashlib.sha256(text.encode('ascii')).hexdigest()


def substitute(text: str, mapping: dict[str, str]) -> str:
    return TOKEN.sub(lambda m: mapping.get(m.group(0), m.group(0)), text)


def load(version: str) -> dict | None:
    if version not in VERSIONS:
        raise ValueError(f'unknown application version {version}; known: {", ".join(VERSIONS)}')
    table = VERSIONS[version]
    if table is None:
        return None
    return json.loads((Path(__file__).with_name(table)).read_text(encoding='utf-8'))


class Port:
    """Port-in and port-out of one patch's target functions in one module."""

    def __init__(self, functions: dict[str, dict]):
        self.functions = functions

    def port_in(self, source: str) -> tuple[str, list[str]]:
        """Return the source with every present target in its 01.00 form, and
        the 01.00 names of the targets found. A target that is present but
        does not match its recorded 01.36 body fails closed."""
        spans = []
        for old, record in self.functions.items():
            head = entry(record['new'])
            if head not in source:
                continue
            start, end = bounds(source, record['new'])
            spans.append((start, end, old, record))
        if not spans:
            raise ValueError('no ported target function in this module')
        spans.sort()
        out, cursor, found = [], 0, []
        for start, end, old, record in spans:
            body = source[start:end]
            if digest(body) != record['new_sha256']:
                raise ValueError(f'func_{record["new"]} (01.00 func_{old}) changed; '
                                 're-run version_port.py and re-audit')
            inverse = {new: old_token for old_token, new in record['pairs']}
            original = substitute(body, inverse)
            if digest(original) != record['old_sha256']:
                raise ValueError(f'func_{record["new"]}: address map did not restore the audited body')
            out.extend((source[cursor:start], original))
            cursor = end
            found.append(old)
        out.append(source[cursor:])
        return ''.join(out), found

    def port_out(self, ported: str, patched: str, found: list[str]) -> str:
        """Map the patched target regions back to the new version's addresses.

        `ported` is port_in's output and `patched` the patch's output. Text
        between target regions must be unchanged; adjacent regions merge."""
        spans = sorted(bounds(ported, old) for old in found)
        merged: list[list[int]] = []
        for start, end in spans:
            if merged and start <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        gaps = [ported[:merged[0][0]]]
        gaps += [ported[a[1]:b[0]] for a, b in zip(merged, merged[1:])]
        gaps.append(ported[merged[-1][1]:])
        if not patched.startswith(gaps[0]) or not patched.endswith(gaps[-1]):
            raise ValueError('patch changed text outside its ported functions')
        forward: dict[str, str] = {}
        for old in found:
            for old_token, new in self.functions[old]['pairs']:
                if forward.setdefault(old_token, new) != new:
                    raise ValueError(f'conflicting address map for {old_token}')
        out, cursor = [gaps[0]], len(gaps[0])
        tail_start = len(patched) - len(gaps[-1])
        for gap in gaps[1:-1]:
            position = patched.find(gap, cursor, tail_start)
            if position < 0 or patched.find(gap, position + 1, tail_start) >= 0:
                raise ValueError('could not place unchanged text between ported functions')
            out.extend((substitute(patched[cursor:position], forward), gap))
            cursor = position + len(gap)
        out.extend((substitute(patched[cursor:tail_start], forward), gaps[-1]))
        return ''.join(out)


def supports(name: str, version: str) -> bool:
    """Whether the audited transform runs for this version."""
    table = load(version)
    if table is None or name in VERSION_INDEPENDENT:
        return True
    return 'functions' in table['patches'].get(name, {})


def apply(name: str, version: str, source: str, transform) -> str:
    """Run `transform` (the audited patch) on `source` for `version`.

    Returns the source unchanged, with a note, when the patch has no port to
    this version: such builds lack that behaviour until it is ported."""
    table = load(version)
    if table is None or name in VERSION_INDEPENDENT:
        return transform(source)
    record = table['patches'].get(name)
    if record is None:
        print(f'{name}: not ported to {version}; module left unpatched')
        return source
    if 'unneeded' in record:
        check = record['unneeded']
        start, end = bounds(source, check['function'])
        if digest(source[start:end]) != check['sha256']:
            raise ValueError(f'{name}: func_{check["function"]} changed; re-audit')
        print(f'{name}: not needed on {version}: {check["reason"]}')
        return source
    port = Port(record['functions'])
    ported, found = port.port_in(source)
    missing = sorted(set(record['functions']) - set(found))
    if missing:
        raise ValueError(f'{name}: ported targets missing from this module: {", ".join(missing)}')
    return port.port_out(ported, transform(ported), found)
