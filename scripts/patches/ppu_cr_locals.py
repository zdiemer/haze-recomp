"""Keep each lifted PPU function's condition register in a local.

The lifter models every compare as a read-modify-write of ctx->cr in memory.
Guest stores go through the shared guest memory mapping, which the compiler
must assume can alias the context, so each update stays a load and a store:
a serial chain through memory that branches wait on, and the hottest
instructions in sampled main-thread code. A local copy breaks the chain and
lets the compiler drop field updates nothing reads.

The local is loaded at entry and written back wherever another function can
observe the context: before every line that passes ctx to a call (lifted
calls, the trampoline drain, indirect calls, syscalls, HLE imports), before
every return and at the end of the body. It is reloaded after such lines,
since the callee may have changed the register.
"""
import re

FUNCTION = re.compile(r'^void (func_[0-9A-F]{8})\(ppu_context\* ctx\) \{\n(.*?)^\}\n', re.S | re.M)
CR = re.compile(r'\bctx->cr\b')
ESCAPE = re.compile(r'\bctx\b(?!\s*->)')
LABEL = re.compile(r'^(\s*(?:default|case [^:]+|[A-Za-z_]\w*)\s*:(?!:)\s*)(.*)$')
GOTO = re.compile(r'\bgoto ([A-Za-z_]\w*);')
RETURN = re.compile(r'\breturn;')
LOCAL = '_cr'
STORE = f'ctx->cr = {LOCAL}; '
LOAD = f' {LOCAL} = ctx->cr;'


def transform_body(body):
    if not CR.search(body):
        return body, False
    lines = []
    for line in body.split('\n'):
        if ESCAPE.search(line):
            # A line that passes ctx works on ctx->cr itself: stored before,
            # it is current for reads, writes, calls and returns on the line,
            # and reloaded after, also before a jump taken after the call.
            label = LABEL.match(line)
            head, rest = (label.group(1), label.group(2)) if label else (line[:len(line) - len(line.lstrip())],
                                                                       line.lstrip())
            rest = GOTO.sub(lambda m: '{' + LOAD + ' goto ' + m.group(1) + '; }', rest)
            line = head + STORE + rest + LOAD
        else:
            line = RETURN.sub('{ ' + STORE + 'return; }', CR.sub(LOCAL, line))
        lines.append(line)
    text = '\n'.join(lines)
    return f'        uint32_t {LOCAL} = ctx->cr;\n' + text + f'        ctx->cr = {LOCAL};\n', True


def patch(source):
    """Returns the module and the number of functions changed."""
    changed = 0

    def one(match):
        nonlocal changed
        body, did = transform_body(match.group(2))
        changed += did
        return f'void {match.group(1)}(ppu_context* ctx) {{\n{body}}}\n'

    if re.search(r'\b' + LOCAL + r'\b', source):
        raise ValueError(f'{LOCAL} already appears in the lifted module')
    return FUNCTION.sub(one, source), changed
