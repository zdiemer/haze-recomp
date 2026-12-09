"""Rename lifted-function references in source files to another application version.

Uses version_map.py output. Mechanical matches (identical/relocated/ambiguous)
are renamed in place. Changed functions are renamed to a suggested counterpart
(version_counterparts.py) and every line holding one gets a TODO marker so it
is re-audited; functions with no counterpart are left alone and reported.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from version_counterparts import called_from_matched, counterparts

NAME = re.compile(r"\bfunc_([0-9A-F]{8})\b")
MARK = "TODO(01.36): re-audit changed guest function"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("function_map", type=Path)
    ap.add_argument("new_functions", type=Path)
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--old-elf", type=Path, required=True)
    ap.add_argument("--new-elf", type=Path, required=True)
    args = ap.parse_args()
    rows = json.loads(args.function_map.read_text())
    by_old = {r["old"]: r for r in rows}
    new_starts = [int(f["start"], 16) for f in json.loads(args.new_functions.read_text())]

    wanted = set()
    for f in args.files:
        wanted.update(NAME.findall(f.read_text(encoding="utf-8")))
    changed = [int(a, 16) for a in wanted if by_old.get(a, {}).get("status") == "changed"]
    guesses = counterparts(rows, new_starts, changed)
    votes = called_from_matched(rows, args.old_elf, args.new_elf, changed)

    rename, flagged, missing = {}, set(), []
    for a in sorted(wanted):
        r = by_old.get(a)
        if r is None:
            missing.append(f"func_{a} (not an OPD function start)")
        elif r["status"] != "changed":
            rename[a] = r["new"]
        else:
            new, kind, _ = guesses[int(a, 16)]
            called = votes.get(int(a, 16))
            if called:
                # Direct calls from same-layout callers outrank neighbour placement.
                new = called.most_common(1)[0][0]
            if new is None:
                missing.append(f"func_{a} (changed, no counterpart)")
            else:
                rename[a] = f"{new:08X}"
                flagged.add(a)

    for f in args.files:
        raw = f.read_bytes()
        text = raw.decode("utf-8")
        eol = "\r\n" if "\r\n" in text else "\n"
        lines = text.split(eol)
        out = []
        for line in lines:
            olds = NAME.findall(line)
            hit_flag = any(a in flagged for a in olds)
            line = NAME.sub(lambda m: f"func_{rename.get(m.group(1), m.group(1))}", line)
            if hit_flag and MARK not in line:
                notes = ", ".join(f"was func_{a}" for a in olds if a in flagged)
                comment = "#" if f.suffix in (".txt", ".cmake", ".py") or f.name == "CMakeLists.txt" else "//"
                line = f"{line}  {comment} {MARK} ({notes})"
            out.append(line)
        new_text = eol.join(out)
        if new_text != text:
            print(f"{f}: updated")
            if not args.dry_run:
                f.write_bytes(new_text.encode("utf-8"))
    print(f"renamed {len(rename) - len(flagged)} mechanical, {len(flagged)} changed-with-counterpart (flagged)")
    for m in missing:
        print(f"UNRESOLVED {m}")


if __name__ == "__main__":
    main()
