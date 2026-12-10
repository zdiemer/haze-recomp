"""Register liveness over one lifted SPU image, for native-replacement contracts.

A host function that replaces lifted SPU code may leave some registers stale
when no later code reads them before writing them (patch_img40_native.py,
haze_img40_native.h). This computes, on the translation itself, which
registers can be read after a given point, so such a contract can be checked
again when the image changes, for example on another application version.

Each lifted function's effect is summarised as GEN | (R & PASS): GEN is read
before written on some path from its entry, PASS reaches a return unwritten
on some path, and R is live where the frame returns. Calls apply the callee's
summary to the live set at the return point, tail jumps continue the caller's
frame with the target's summary. A frame starts at a called function; its
return reaches the continuations of the calls to that function, so R is
solved over valid call paths. A function neither called nor jumped to is a
program entry, which returns to the job runtime under the ABI (ABI_RETURN). An indirect call or
branch other than a call keeps every register live; an indirect call
follows the ABI (ARGUMENTS, ABI_PRESERVED). A stop or halt keeps none: a
job's stops are exits, and the translation returns without continuing. Registers are bits 0-127 of a Python int.

Usage:
  python scripts/spu_liveness.py <image>/spu_recomp.c entry 0x67F0 [0x67E0 ...]
      registers live on entry to each address, given what its frame's
      callers read after it returns
  python scripts/spu_liveness.py <image>/spu_recomp.c after-call 0x49F0
      registers live after each call to the function returns
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ALL = (1 << 128) - 1
# What the job runtime reads when a program entry returns, per the SPU ABI:
# the stack pointer, the result and the callee-saved r80-r127.
ABI_RETURN = (1 << 1) | (1 << 3) | (ALL & ~((1 << 80) - 1))
# An indirect call reaches code the image does not name (atexit handlers,
# the job runtime). Under the ABI the callee reads the stack pointer and the
# arguments its caller set, and preserves only r1 and r80-r127; the
# arguments are taken to be the r3-r74 written since the last label or call.
ARGUMENTS = ((1 << 75) - 1) & ~((1 << 3) - 1)
ABI_PRESERVED = (1 << 1) | (ALL & ~((1 << 80) - 1))
FUNC = re.compile(r'^void (\w+?)_spu_func_([0-9A-F]{8})\(spu_context\* ctx\) \{\n(.*?)^\}\n', re.S | re.M)
REG = re.compile(r'ctx->gpr\[(\d+)\]')
ASSIGN = re.compile(r'^ctx->gpr\[(\d+)\] = (.*);$')
LABEL = re.compile(r'^loc_([0-9A-F]+):')
GOTO = re.compile(r'goto loc_([0-9A-F]+);')
TAIL = re.compile(r'g_spu_trampoline_fn = \w+?_spu_func_([0-9A-F]{8}); return; \}')
CALL = re.compile(r'^ctx->gpr\[0\] = spu_link\((0x[0-9A-Fa-f]+)\); \{.*?\b\w+?_spu_func_([0-9A-F]{8})\(ctx\); spu_drain_call')
INDIRECT_CALL = re.compile(r'^ctx->gpr\[0\] = spu_link\((0x[0-9A-Fa-f]+)\); \{.*spu_indirect_branch\(ctx\); spu_drain_call')
CONDITION = re.compile(r'^if \((.*?)\) (\{.*\}|goto loc_[0-9A-F]+;)$')


def mask(text: str) -> int:
    value = 0
    for register in REG.findall(text):
        value |= 1 << int(register)
    return value


class Statement:
    """One line: registers used and defined, and its control transfers."""
    def __init__(self, text: str):
        self.uses = 0
        self.defines = 0
        self.falls = True          # continues to the next statement
        self.gotos: list[int] = []
        self.tail: int | None = None
        self.call: int | None = None
        self.kind = 'plain'        # plain, return, return-if, unknown, halt, indirect-call
        self.stop = False
        condition = CONDITION.match(text)
        if condition:
            self.uses = mask(condition.group(1))
            body = condition.group(2)
            if body.startswith('goto'):
                self.gotos.append(int(GOTO.search(body).group(1), 16))
            elif TAIL.search(body):
                self.tail = int(TAIL.search(body).group(1), 16)
            elif 'spu_halt' in body or 'HALT' in body:
                pass               # the halted path keeps nothing live
            elif body.startswith('{ SPU_RET(ctx); }'):
                self.uses |= 1
                self.kind = 'return-if'
            else:
                self.kind = 'unknown'
            return
        call = CALL.match(text)
        if call:
            self.call = int(call.group(2), 16)
            self.defines = 1       # r0 = link, before the callee runs
            return
        if INDIRECT_CALL.match(text):
            self.kind = 'indirect-call'
            self.uses = mask(text.split('spu_indirect_branch')[0].split('{', 1)[1])
            self.defines = 1       # the arguments are added by Image
            return
        if text.startswith('SPU_RET('):
            self.uses, self.kind, self.falls = 1, 'return', False
            return
        if text.startswith('SPU_RET_REG('):
            self.uses = 1 << int(re.search(r'SPU_RET_REG\(ctx, (\d+)\)', text).group(1))
            self.kind, self.falls = 'return', False
            return
        if text.startswith('goto '):
            self.gotos.append(int(GOTO.search(text).group(1), 16))
            self.falls = False
            return
        if text.startswith('{') and TAIL.search(text):
            self.tail = int(TAIL.search(text).group(1), 16)
            self.falls = False
            return
        if 'spu_stop(' in text:
            self.kind, self.falls = 'halt', False
            self.stop = True
            return
        if 'spu_halt' in text:
            self.kind, self.falls = 'halt', False
            return
        assign = ASSIGN.match(text)
        if assign:
            self.uses = mask(assign.group(2))
            self.defines = 1 << int(assign.group(1))
            return
        self.uses = mask(text)


class Image:
    def __init__(self, path: Path):
        text = path.read_text(encoding='latin1').replace('\r\n', '\n')
        self.functions: dict[int, tuple[list[Statement], dict[int, int]]] = {}
        for _, address, body in FUNC.findall(text):
            statements, labels = [], {}
            for line in body.split('\n'):
                line = line.strip()
                label = LABEL.match(line)
                if label:
                    labels[int(label.group(1), 16)] = len(statements)
                    line = line[label.end():].strip()
                if not line or line.startswith(('/*', '//')):
                    continue
                statements.append(Statement(line))
            written = 0
            starts = set(labels.values())
            for i, s in enumerate(statements):
                if i in starts:
                    written = 0
                if s.kind == 'indirect-call':
                    s.uses |= written & ARGUMENTS
                written |= s.defines
                if s.call is not None or s.kind == 'indirect-call':
                    written = 0
            self.functions[int(address, 16)] = (statements, labels)
        self.summaries = {address: (0, 0) for address in self.functions}
        self.solve()
        self.after = {address: self.analyse(address) for address in self.functions}
        self.solve_returns()

    def target(self, address: int) -> tuple[int, int]:
        return self.summaries.get(address, (ALL, ALL))

    def analyse(self, address: int) -> list[tuple[int, int]]:
        """(GEN, PASS) before each statement of one function, to a fixpoint."""
        statements, labels = self.functions[address]
        before = [(0, 0)] * (len(statements) + 1)
        before[len(statements)] = (ALL, ALL)    # running off the end: unknown
        changed = True
        while changed:
            changed = False
            for i in range(len(statements) - 1, -1, -1):
                s = statements[i]
                gen, passes = before[i + 1] if s.falls else (0, 0)
                for label in s.gotos:
                    g, p = before[labels[label]] if label in labels else (ALL, ALL)
                    gen, passes = gen | g, passes | p
                if s.tail is not None:
                    g, p = self.target(s.tail)
                    gen, passes = gen | g, passes | p
                if s.kind == 'return':
                    passes = ALL
                elif s.kind == 'return-if':
                    passes = ALL       # either returns or falls through
                elif s.kind == 'unknown':
                    gen, passes = ALL, ALL
                elif s.kind == 'indirect-call':
                    gen, passes = gen & ABI_PRESERVED, passes & ABI_PRESERVED
                if s.call is not None:
                    g, p = self.target(s.call)
                    gen, passes = g | (gen & p), passes & p
                gen = s.uses | (gen & ~s.defines)
                passes &= ~s.defines
                if (gen, passes) != before[i]:
                    before[i] = (gen, passes)
                    changed = True
        return before

    def solve(self) -> None:
        changed = True
        while changed:
            changed = False
            for address in self.functions:
                summary = self.analyse(address)[0]
                if summary != self.summaries[address]:
                    self.summaries[address] = summary
                    changed = True

    def solve_returns(self) -> None:
        """Registers live where each function's frame returns, over valid call paths."""
        tails = {f: {s.tail for s in statements if s.tail is not None}
                 for f, (statements, _) in self.functions.items()}
        reached = set().union(*tails.values())
        self.calls: dict[int, list[tuple[int, int]]] = {}
        for function, (statements, _) in self.functions.items():
            for i, s in enumerate(statements):
                if s.call is not None:
                    self.calls.setdefault(s.call, []).append((function, i))
        frame_of: dict[int, set[int]] = {f: set() for f in self.functions}
        for entry in self.functions:
            todo, seen = [entry], set()
            while todo:
                f = todo.pop()
                if f in seen or f not in self.functions:
                    continue
                seen.add(f)
                frame_of[f].add(entry)
                todo.extend(tails[f])
        entry_live = {e: (ABI_RETURN if e not in self.calls and e not in reached else 0) for e in self.functions}
        self.returns = {f: 0 for f in self.functions}
        changed = True
        while changed:
            changed = False
            for f in self.functions:
                live = 0
                for entry in frame_of[f]:
                    live |= entry_live[entry]
                self.returns[f] = live
            for entry, sites in self.calls.items():
                if entry not in entry_live:
                    continue
                live = entry_live[entry]
                for caller, i in sites:
                    live |= self.after_call(caller, i)
                if live != entry_live[entry]:
                    entry_live[entry] = live
                    changed = True

    def after_call(self, function: int, index: int) -> int:
        """Registers live after the call at `index` returns, on valid call paths."""
        gen, passes = self.after[function][index + 1]
        return gen | (passes & self.returns[function])


def names(value: int) -> str:
    registers = [n for n in range(128) if value >> n & 1]
    spans, start, previous = [], None, None
    for n in registers + [None]:
        if start is None:
            start = previous = n
        elif n != previous + 1:
            spans.append(f'r{start}' if start == previous else f'r{start}-r{previous}')
            start = previous = n
        else:
            previous = n
    return ' '.join(spans) or '-'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('image', type=Path)
    parser.add_argument('mode', choices=('entry', 'after-call'))
    parser.add_argument('addresses', nargs='+', type=lambda text: int(text, 16))
    args = parser.parse_args()
    image = Image(args.image)
    for address in args.addresses:
        if args.mode == 'entry':
            gen, passes = image.target(address)
            returns = image.returns.get(address, ALL)
            print(f'{address:X}: frame returns read {names(returns)}; '
                  f'live on entry {names(gen | (passes & returns))}')
        else:
            sites = image.calls.get(address, [])
            live = 0
            for function, index in sites:
                live |= image.after_call(function, index)
            print(f'after {address:X} ({len(sites)} calls): live {names(live)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
