"""Fuse a loop region of lifted SPU functions into one host function.

The lifter emits one C function per SPU branch target and moves between them
through the trampoline loop: each function sets ctx->pc and the thread's
trampoline pointer and returns to spu_drain_call, which polls interrupts and
calls the next one. A tight guest loop spread over a few such functions pays
that hop on every iteration, and keeps every register in ctx->gpr memory.

fuse_region() makes every listed function a label of one host function.
Jumps between members become gotos, the registers the region uses live in
locals, and a jump to any other function writes them back and leaves through
the trampoline as before. Operations are copied unchanged, so the result
computes the same values with the same helpers. Each member's public entry
runs the region only when haze_spu_region_ready() allows it (no interrupts
enabled, no diagnostic hooks); otherwise its original body runs. Members must
not call, return, branch indirectly or touch channels; the build rejects them.
"""
import re

REJECT = ('spu_drain_call', 'SPU_RET', 'spu_indirect_branch', 'spu_link', 'host_depth', 'image_id',
          'spu_wrch', 'spu_rdch', 'spu_rchcnt', 'spu_stop', 'spu_halt', 'spu_sync', 'return')


def functions(source, prefix):
    pattern = r'^void ' + re.escape(prefix) + r'([0-9A-F]{8})\(spu_context\* ctx\) \{\n(.*?)^\}\n'
    return {int(m.group(1), 16): m for m in re.finditer(pattern, source, re.S | re.M)}


def fuse_region(source, prefix, members, name, native=None):
    """Return the source with members fused into static function name.

    native optionally routes one member's entries to host code instead:
    {'entry': address, 'function': C function returning an exit code,
     'exits': {code: target address}, 'dead': initializer of the four-word
     mask of registers it may leave stale}. Any other code falls back to the
    fused region.
    """
    lifted = functions(source, prefix)
    members = sorted(members)
    for address in members:
        if address not in lifted:
            raise ValueError(f'{name}: {address:X} is not a lifted function')
    index = {address: k for k, address in enumerate(members)}
    p = re.escape(prefix)
    tail = re.compile(r'\{ ctx->pc = 0x([0-9A-F]+); g_spu_trampoline_fn = ' + p + r'([0-9A-F]{8}); return; \}')
    registers = sorted({int(r) for address in members
                        for r in re.findall(r'ctx->gpr\[(\d+)\]', lifted[address].group(2))})
    writeback = ' '.join(f'ctx->gpr[{r}] = g{r};' for r in registers)
    body = []
    for address in members:
        body.append(f'L_{address:08X}:')

        def on_tail(m):
            target = int(m.group(2), 16)
            if int(m.group(1), 16) != target:
                raise ValueError(f'{name}: {address:X} tail jump pc does not match its function')
            if target in index:
                return f'goto L_{target:08X};'
            return (f'{{ {writeback} ctx->pc = 0x{target:X}; '
                    f'g_spu_trampoline_fn = {prefix}{target:08X}; return; }}')

        for line in lifted[address].group(2).split('\n'):
            if not line.strip() or line.strip() == '/* nop */;' or 'branch hint' in line:
                continue
            rest = tail.sub('', line)
            if 'ctx->pc' in rest or 'g_spu_trampoline_fn' in rest or any(word in rest for word in REJECT):
                raise ValueError(f'{name}: {address:X} cannot join a region: {line.strip()}')
            line = re.sub(r'ctx->gpr\[(\d+)\]', r'g\1', line)
            line = re.sub(r'\bloc_([0-9A-F]{8})\b', lambda m: f'F{address:08X}_loc_{m.group(1)}', line)
            body.append(tail.sub(on_tail, line))
        # Members end in a tail jump; falling off the end is impossible.
        body.append('        __builtin_unreachable();')
    count = len(members)
    run = '\n'.join([
        f'static void {name}(spu_context* ctx, unsigned entry) {{',
        *(f'    u128 g{r} = ctx->gpr[{r}];' for r in registers),
        '    switch (entry) {',
        *(f'    case {k}: goto L_{address:08X};' for k, address in enumerate(members)),
        '    default: __builtin_unreachable();',
        '    }',
        *body,
        '}',
    ])
    originals = []
    for address in members:
        originals.append(f'static void {name}_original_{address:08X}(spu_context* ctx) {{\n'
                         f'{lifted[address].group(2)}}}\n')
    table_original = ', '.join(f'{name}_original_{a:08X}' for a in members)
    table_public = ', '.join(f'{prefix}{a:08X}' for a in members)
    validator = '\n'.join([
        '#ifdef HAZE_SPU_REGION_VALIDATE',
        f'static void {name}_translated(spu_context* ctx, unsigned entry) {{',
        f'    static void (*const original[{count}])(spu_context*) = {{ {table_original} }};',
        f'    static void (*const public_entry[{count}])(spu_context*) = {{ {table_public} }};',
        '    original[entry](ctx);',
        '    for (;;) {',
        '        unsigned k = 0;',
        f'        while (k < {count} && public_entry[k] != g_spu_trampoline_fn) ++k;',
        f'        if (k == {count}) return;',
        '        g_spu_trampoline_fn = 0;',
        '        original[k](ctx);',
        '    }',
        '}',
        '#endif',
    ])
    native_run = ''
    if native:
        if native['entry'] not in index:
            raise ValueError(f'{name}: native entry {native["entry"]:X} is not a member')
        cases = ''.join(f'    case {code}: ctx->pc = 0x{target:X}; '
                        f'g_spu_trampoline_fn = {prefix}{target:08X}; return;\n'
                        for code, target in native['exits'].items())
        native_run = (f'static void {name}_native(spu_context* ctx, unsigned entry) {{\n'
                      f'    switch ({native["function"]}(ctx)) {{\n{cases}'
                      f'    default: {name}(ctx, entry); return;\n'
                      f'    }}\n}}\n\n')
    for address in members:
        k = index[address]
        run_name, dead = name, 'NULL'
        if native and address == native['entry']:
            run_name, dead = f'{name}_native', f'(const uint32_t[4]){native["dead"]}'
        replacement = (f'void {prefix}{address:08X}(spu_context* ctx) {{\n'
                       f'    if (!haze_spu_region_ready(ctx)) {{ {name}_original_{address:08X}(ctx); return; }}\n'
                       f'#ifdef HAZE_SPU_REGION_VALIDATE\n'
                       f'    haze_spu_region_validate(ctx, {name}_translated, {run_name}, {k}u, 0x{address:X}u, '
                       f'{dead});\n'
                       f'#else\n'
                       f'    {run_name}(ctx, {k}u);\n'
                       f'#endif\n'
                       f'}}\n')
        match = functions(source, prefix)[address]
        source = source[:match.start()] + replacement + source[match.end():]
    anchor = '#include "spu_helpers.h"\n'
    table = 'static const spu_func_entry spu_function_table[]'
    if source.count(anchor) != 1 or source.count(table) != 1:
        raise ValueError('lifted image layout changed')
    declarations = ''.join(f'void {prefix}{a:08X}(spu_context* ctx);\n' for a in members)
    if '#include "haze_spu_region.h"' not in source:
        source = source.replace(anchor, anchor + '#include "haze_spu_region.h"\n', 1)
    forward = ''.join([f'static void {name}(spu_context* ctx, unsigned entry);\n',
                       *([f'static void {name}_native(spu_context* ctx, unsigned entry);\n'] if native else []),
                       *(f'static void {name}_original_{a:08X}(spu_context* ctx);\n' for a in members),
                       '#ifdef HAZE_SPU_REGION_VALIDATE\n',
                       f'static void {name}_translated(spu_context* ctx, unsigned entry);\n',
                       '#endif\n'])
    include = '#include "haze_spu_region.h"\n'
    source = source.replace(include, include + forward, 1)
    source = source.replace(table, declarations + '\n'.join(originals) + '\n' + run + '\n\n' + native_run + validator +
                            '\n\n' + table, 1)
    return source
