"""Map lifted PPU functions between two application versions of Haze.

Matches every function in the old lift to the new one by its body with
relocation-dependent fields masked: branch displacements, addis/addi/ori
immediates, displacements off r2/r30 (TOC and minimal-TOC bases) and the low
half of address pairs formed with addis. Bodies come from the lifter's own
function boundaries (analysis/EBOOT.functions.json), so the map covers the
same functions the generated code defines.

Output JSON (one entry per old function):
  {"old": "00680FA0", "new": "006XXXXX" | null, "size": n,
   "status": "identical" | "relocated" | "ambiguous" | "changed"}

`identical` bodies are byte-equal; `relocated` differ only in masked fields;
`ambiguous` had several equal candidates and was resolved by neighbouring
matches; `changed` has no equivalent and must be re-audited by hand.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import struct
from collections import defaultdict
from pathlib import Path

DFORM = set(range(32, 56)) | {58, 62}
TABLE_BASES = {2, 30}


def load_text(elf: Path):
    b = elf.read_bytes()
    e_phoff = struct.unpack_from(">Q", b, 0x20)[0]
    e_phentsize, e_phnum = struct.unpack_from(">HH", b, 0x36)
    for i in range(e_phnum):
        p_type, p_flags, p_offset, p_vaddr, _, p_filesz, _, _ = struct.unpack_from(
            ">IIQQQQQQ", b, e_phoff + i * e_phentsize)
        if p_type == 1 and p_flags & 1:
            return b[p_offset:p_offset + p_filesz], p_vaddr
    raise ValueError(f"{elf}: no executable segment")


# addis immediates at or below this are upper halves of executable addresses
# (both versions load below 0x01800000); larger ones are constants.
ADDRESS_HI_MAX = 0x0180


def normalize(words: tuple[int, ...]) -> list[int]:
    """Mask only fields that hold code or data addresses, so constant and
    structure-offset changes still count as changes."""
    hi_regs: set[int] = set()
    out = []
    for w in words:
        op = w >> 26
        rd = (w >> 21) & 31
        ra = (w >> 16) & 31
        imm = w & 0xFFFF
        x = w
        address_hi = op == 15 and ra == 0 and imm <= ADDRESS_HI_MAX
        if op == 18:
            x = w & ~0x03FFFFFC
        elif op == 16:
            x = w & ~0x0000FFFC
        elif address_hi:
            x = w & ~0xFFFF
        elif op == 14 and ra != 0 and ra in hi_regs:          # addi rD, rHi, lo
            x = w & ~0xFFFF
        elif op in (24, 25) and rd in hi_regs:                # ori rA, rHi, lo
            x = w & ~0xFFFF
        elif op in DFORM and (ra in TABLE_BASES or ra in hi_regs):
            x = w & ~0xFFFF
        if address_hi or (op == 14 and ra != 0 and ra in hi_regs):
            hi_regs.add(rd)
        elif op in (24, 25) and rd in hi_regs:
            hi_regs.add(ra)
        elif op in (32, 34, 40, 42, 48, 50, 58, 14, 31, 21):
            hi_regs.discard(rd)
        elif op in (24, 25, 28, 29):
            hi_regs.discard(ra)
        elif op == 18 and (w & 1):
            hi_regs -= set(range(0, 13))
        out.append(x)
    return out


def bodies(elf: Path, functions: Path):
    code, base = load_text(elf)
    out = {}
    for f in json.loads(functions.read_text()):
        s, e = int(f["start"], 16), int(f["end"], 16)
        raw = code[s - base:e - base]
        words = struct.unpack(">%dI" % (len(raw) // 4), raw[: len(raw) // 4 * 4])
        norm = hashlib.blake2b(struct.pack(">%dI" % len(words), *normalize(words)), digest_size=12).digest()
        out[s] = (e - s, norm, hashlib.blake2b(raw, digest_size=12).digest())
    return out


def build_map(old_elf, old_functions, new_elf, new_functions):
    old = bodies(old_elf, old_functions)
    new = bodies(new_elf, new_functions)
    by_norm = defaultdict(list)
    for s, (_, norm, _) in new.items():
        by_norm[norm].append(s)
    match, status = {}, {}
    for s, (_, norm, raw) in old.items():
        candidates = by_norm.get(norm, [])
        if len(candidates) == 1:
            match[s] = candidates[0]
            status[s] = "identical" if new[candidates[0]][2] == raw else "relocated"
    anchors = sorted(match)
    for s, (_, norm, raw) in old.items():
        if s in match:
            continue
        candidates = by_norm.get(norm, [])
        if len(candidates) > 1 and anchors:
            k = bisect.bisect_left(anchors, s)
            near = [anchors[i] for i in (k - 1, k) if 0 <= i < len(anchors)]
            expect = [s + (match[a] - a) for a in near]
            best = min(candidates, key=lambda c: min(abs(c - e) for e in expect))
            match[s] = best
            status[s] = "ambiguous"
    rows = []
    for s in sorted(old):
        rows.append({"old": f"{s:08X}", "new": f"{match[s]:08X}" if s in match else None,
                     "size": old[s][0], "status": status.get(s, "changed")})
    return rows, len(new)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("old_elf", type=Path)
    ap.add_argument("old_functions", type=Path)
    ap.add_argument("new_elf", type=Path)
    ap.add_argument("new_functions", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    rows, new_count = build_map(args.old_elf, args.old_functions, args.new_elf, args.new_functions)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rows, indent=0) + "\n", encoding="utf-8")
    counts = defaultdict(int)
    size = defaultdict(int)
    for r in rows:
        counts[r["status"]] += 1
        size[r["status"]] += r["size"]
    total = sum(size.values())
    print(f"old functions {len(rows)}, new functions {new_count}")
    for k in ("identical", "relocated", "ambiguous", "changed"):
        print(f"  {k:<10} {counts[k]:>6}  ({100.0 * size[k] / total:5.1f}% of bytes)")


if __name__ == "__main__":
    main()
