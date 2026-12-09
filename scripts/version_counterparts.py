"""Suggest new-version counterparts for changed functions from their neighbours.

A function with no equivalent body (status "changed" in version_map.py output)
usually still sits between the same neighbours. When the nearest matched
neighbours before and after it moved by the same offset and a new function
starts at old+offset, that function is the counterpart ("bracketed"). When only
one side agrees, the suggestion is weaker ("one-sided"). Counterparts are leads
for re-auditing, never proof of equivalence.
"""
from __future__ import annotations

import argparse
import bisect
import json
from pathlib import Path


def counterparts(rows, new_starts, wanted):
    matched = [(int(r["old"], 16), int(r["new"], 16)) for r in rows if r["new"]]
    olds = [o for o, _ in matched]
    starts = set(new_starts)
    out = {}
    for addr in wanted:
        k = bisect.bisect_left(olds, addr)
        before = matched[k - 1] if k > 0 else None
        after = matched[k] if k < len(matched) and matched[k][0] != addr else (matched[k + 1] if k + 1 < len(matched) else None)
        deltas = [n - o for o, n in (before, after) if (o, n) != (None, None) and o is not None]
        cands = []
        for d in deltas:
            if addr + d in starts and addr + d not in cands:
                cands.append(addr + d)
        if len(deltas) == 2 and deltas[0] == deltas[1] and cands:
            out[addr] = (cands[0], "bracketed", deltas)
        elif cands:
            out[addr] = (cands[0], "one-sided", deltas)
        else:
            out[addr] = (None, "unplaced", deltas)
    return out


def called_from_matched(rows, old_elf: Path, new_elf: Path, wanted):
    """Counterparts via call sites: a direct `bl` to the function from a caller
    whose body matched (same layout) lands, at the same caller offset in the
    new version, on the counterpart. Returns {old: Counter(new_target)}."""
    import struct
    from collections import Counter

    from version_map import load_text

    old_code, old_base = load_text(old_elf)
    new_code, new_base = load_text(new_elf)
    same_layout = [(int(r["old"], 16), int(r["new"], 16), r["size"]) for r in rows
                   if r["status"] in ("identical", "relocated")]
    targets = set(wanted)
    votes = {a: Counter() for a in wanted}
    for o, n, size in same_layout:
        for off in range(0, size, 4):
            w = struct.unpack_from(">I", old_code, o - old_base + off)[0]
            if w >> 26 != 18 or (w & 3) != 1:          # bl only
                continue
            li = w & 0x03FFFFFC
            if li & 0x02000000:
                li -= 0x04000000
            tgt = o + off + li
            if tgt not in targets:
                continue
            w2 = struct.unpack_from(">I", new_code, n - new_base + off)[0]
            if w2 >> 26 != 18 or (w2 & 3) != 1:
                continue
            li2 = w2 & 0x03FFFFFC
            if li2 & 0x02000000:
                li2 -= 0x04000000
            votes[tgt][n + off + li2] += 1
    return votes


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("function_map", type=Path)
    ap.add_argument("new_functions", type=Path, help="new version analysis/EBOOT.functions.json")
    ap.add_argument("addresses", nargs="+", help="old function addresses (hex)")
    ap.add_argument("--old-elf", type=Path, help="enable call-site voting (needs --new-elf)")
    ap.add_argument("--new-elf", type=Path)
    args = ap.parse_args()
    rows = json.loads(args.function_map.read_text())
    new_starts = [int(f["start"], 16) for f in json.loads(args.new_functions.read_text())]
    wanted = [int(a.removeprefix("func_"), 16) for a in args.addresses]
    res = counterparts(rows, new_starts, wanted)
    votes = called_from_matched(rows, args.old_elf, args.new_elf, wanted) if args.old_elf and args.new_elf else {}
    for addr, (new, kind, deltas) in res.items():
        d = ", ".join(f"{x:+#x}" for x in deltas)
        line = f"{addr:08X} -> {new:08X} {kind} ({d})" if new is not None else f"{addr:08X} -> ? {kind} ({d})"
        if votes.get(addr):
            line += "  calls: " + ", ".join(f"{t:08X}x{c}" for t, c in votes[addr].most_common(3))
        print(line)


if __name__ == "__main__":
    main()
