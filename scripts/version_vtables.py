"""Find a virtual-only function's counterpart through its vtable.

Reads the old vtable (an array of OPD descriptor pointers), maps every slot's
function with version_map.py output, then scans the new data segment for the
vtable whose slots point at those counterparts. The wanted slot in the found
vtable gives the counterpart.
"""
from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path


def segments(elf: Path):
    b = elf.read_bytes()
    e_phoff = struct.unpack_from(">Q", b, 0x20)[0]
    e_phentsize, e_phnum = struct.unpack_from(">HH", b, 0x36)
    segs = []
    for i in range(e_phnum):
        p_type, p_flags, p_offset, p_vaddr, _, p_filesz, _, _ = struct.unpack_from(
            ">IIQQQQQQ", b, e_phoff + i * e_phentsize)
        if p_type == 1 and p_filesz:
            segs.append((p_vaddr, b[p_offset:p_offset + p_filesz], p_flags))
    return segs


def reader(segs):
    def rd(addr):
        for va, data, _ in segs:
            if va <= addr < va + len(data) - 3:
                return struct.unpack_from(">I", data, addr - va)[0]
        return None
    return rd


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("function_map", type=Path)
    ap.add_argument("old_elf", type=Path)
    ap.add_argument("new_elf", type=Path)
    ap.add_argument("vtable", help="old vtable address (hex)")
    ap.add_argument("function", help="old function address (hex) in that vtable")
    ap.add_argument("--slots", type=int, default=48)
    args = ap.parse_args()
    fmap = {int(r["old"], 16): int(r["new"], 16) for r in json.loads(args.function_map.read_text()) if r["new"]}
    old_segs, new_segs = segments(args.old_elf), segments(args.new_elf)
    rd_old, rd_new = reader(old_segs), reader(new_segs)
    vt, fn = int(args.vtable, 16), int(args.function, 16)

    slots = []
    for i in range(args.slots):
        opd = rd_old(vt + 4 * i)
        f = rd_old(opd) if opd else None
        slots.append(f)
        if f is None:
            break
    want_slot = slots.index(fn)
    expected = [fmap.get(f) if f is not None else None for f in slots]
    known = [(i, e) for i, e in enumerate(expected) if e is not None and i != want_slot]
    print(f"old vtable {vt:08X}: {len(slots)} slots, wanted slot {want_slot}, {len(known)} slots mapped")

    best = []
    for va, data, flags in new_segs:
        if flags & 1:
            continue
        for off in range(0, len(data) - 4 * len(slots), 4):
            score = 0
            for i, e in known:
                opd = struct.unpack_from(">I", data, off + 4 * i)[0]
                if rd_new(opd) == e:
                    score += 1
            if score >= max(2, len(known) // 2):
                best.append((score, va + off))
    best.sort(reverse=True)
    for score, addr in best[:3]:
        opd = rd_new(addr + 4 * want_slot)
        print(f"new vtable {addr:08X} matches {score}/{len(known)} slots; slot {want_slot} -> OPD {opd:08X} -> func {rd_new(opd):08X}")


if __name__ == "__main__":
    main()
