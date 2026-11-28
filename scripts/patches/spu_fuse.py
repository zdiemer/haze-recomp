"""Fuse a closed lifted SPU call subtree into one host function.

The lifter emits one C function per SPU entry point and moves between them
through the trampoline loop: a tail jump returns to spu_drain_call, a call
nests a drain frame, and a jump table goes through spu_indirect_branch's
address lookup. A subtree whose functions only reach each other pays that
protocol on every hop (image 41's pose sampling makes ~30k hops per job).

fuse() turns every function reachable from ROOT into a label of one function.
Registers live in a local copy of the register file, tail jumps become gotos,
calls push a continuation number that the shared return block checks against
the link register, and listed jump tables become switches. Operations are
copied unchanged, so the result computes the same values with the same
helpers. Anything the subtree cannot express (a call or branch leaving it, a
stop, halt or channel operation) is rejected at build time; a return to an
unexpected link or an unlisted jump-table target faults at run time.
"""
import re

LS_MASK = 0x3FFFF
DEPTH = 32


def functions(source, prefix):
    pattern = r'^void ' + re.escape(prefix) + r'([0-9A-F]{8})\(spu_context\* ctx\) \{\n(.*?)^\}\n'
    return {int(m.group(1), 16): m for m in re.finditer(pattern, source, re.S | re.M)}


def members(lifted, prefix, root, tables):
    seen, stack = {root}, [root]
    while stack:
        current = stack.pop()
        body = lifted[current].group(2)
        targets = {int(x, 16) for x in re.findall(re.escape(prefix) + r'([0-9A-F]{8})', body)}
        for address in targets | set(tables.get(current, ())):
            if address not in lifted:
                raise ValueError(f'{current:X}: reference to unknown function {address:X}')
            if address not in seen:
                seen.add(address)
                stack.append(address)
    return seen


def fuse(source, prefix, root, tables, name):
    """Return (patched source, fused function count, call site count).

    tables maps the address of each function that ends in a jump-table branch
    to the complete list of that table's targets.
    """
    lifted = functions(source, prefix)
    if root not in lifted:
        raise ValueError(f'root {root:X} is not a lifted function')
    fused = members(lifted, prefix, root, tables)
    p = re.escape(prefix)
    tail = re.compile(r'\{ ctx->pc = 0x([0-9A-F]+); g_spu_trampoline_fn = ' + p + r'([0-9A-F]{8}); return; \}')
    call = re.compile(r'ctx->gpr\[0\] = spu_link\(0x([0-9A-F]+)\); \{ int32_t _si = \(int32_t\)ctx->image_id; '
                      r'ctx->host_depth\+\+; ' + p + r'([0-9A-F]{8})\(ctx\); spu_drain_call\(ctx, 0x([0-9A-F]+)\); '
                      r'ctx->host_depth--; spu_img_restore\(ctx, _si\); \}')
    branch = re.compile(r'ctx->pc = ctx->gpr\[(\d+)\]\._u32\[0\]; g_spu_trampoline_fn = spu_indirect_branch; return;')
    links = []
    body = []
    for address in sorted(fused):
        body.append(f'L_{address:08X}:')

        def on_tail(m):
            target = int(m.group(2), 16)
            if int(m.group(1), 16) != target:
                raise ValueError(f'{address:X}: tail jump pc does not match its function')
            return f'goto L_{target:08X};'

        def on_call(m):
            link, target, drain = (int(m.group(i), 16) for i in (1, 2, 3))
            if link != drain:
                raise ValueError(f'{address:X}: call drains to a different return address')
            links.append(link)
            k = len(links) - 1
            return (f'R[0] = spu_link(0x{link:X}); if (sp == DEPTH) goto FAULT; '
                    f'RS[sp++] = {k}; goto L_{target:08X}; C_{k}:;')

        def on_branch(m):
            if address not in tables:
                raise ValueError(f'{address:X}: jump-table branch without listed targets')
            cases = ' '.join(f'case 0x{t:X}: goto L_{t:08X};' for t in tables[address])
            return (f'{{ fault_pc = R[{m.group(1)}]._u32[0] & 0x{LS_MASK:X}u; '
                    f'switch (fault_pc) {{ {cases} default: goto FAULT; }} }}')

        for line in lifted[address].group(2).split('\n'):
            if not line.strip() or line.strip() == '/* nop */;' or 'branch hint' in line:
                continue
            line = branch.sub(on_branch, tail.sub(on_tail, call.sub(on_call, line)))
            line = line.replace('SPU_RET(ctx);', 'goto RET;')
            line = re.sub(r'\bloc_([0-9A-F]{8})\b', lambda m: f'F{address:08X}_loc_{m.group(1)}', line)
            line = line.replace('ctx->gpr[', 'R[')
            for unsupported in ('ctx->pc', 'return', 'g_spu_trampoline_fn', 'spu_drain_call', 'host_depth',
                                'image_id', 'spu_indirect_branch', 'SPU_RET', 'spu_halt', 'spu_stop',
                                'spu_wrch', 'spu_rdch', 'spu_rchcnt', prefix):
                if unsupported in line:
                    raise ValueError(f'{address:X}: cannot fuse: {line.strip()}')
            body.append(line)
        body.append('        goto FAULT;')
    returns = ' '.join(f'case {k}: if (t != 0x{link & LS_MASK:X}u) goto FAULT; goto C_{k};'
                       for k, link in enumerate(links))
    function = '\n'.join([
        f'static void {name}(spu_context* ctx) {{',
        f'    enum {{ DEPTH = {DEPTH} }};',
        '    u128 R[128];',
        '    unsigned char RS[DEPTH];',
        '    unsigned sp = 0;',
        '    uint32_t t = 0, fault_pc = 0;',
        '    memcpy(R, ctx->gpr, sizeof R);',
        f'    goto L_{root:08X};',
        *body,
        'RET:',
        '    if (sp == 0) {',
        '        memcpy(ctx->gpr, R, sizeof R);',
        '        SPU_RET(ctx);',
        '    }',
        f'    t = R[0]._u32[0] & 0x{LS_MASK:X}u;',
        f'    switch (RS[--sp]) {{ {returns} }}',
        'FAULT:',
        '    memcpy(ctx->gpr, R, sizeof R);',
        f'    haze_spu_fused_fault(ctx, 0x{root:X}u, fault_pc, t, sp);',
        '}',
    ])
    entry = lifted[root]
    original = f'{name}_original'
    replacement = (f'#ifdef HAZE_SPU_FUSE_VALIDATE\n'
                   f'static void {original}(spu_context* ctx) {{\n{entry.group(2)}}}\n'
                   f'#endif\n\n'
                   f'void {prefix}{root:08X}(spu_context* ctx) {{\n'
                   f'#ifdef HAZE_SPU_FUSE_VALIDATE\n'
                   f'    haze_spu_fused_validate(ctx, {original}, {name}, 0x{root:X}u);\n'
                   f'#else\n'
                   f'    {name}(ctx);\n'
                   f'#endif\n'
                   f'}}\n')
    declarations = ('#include <string.h>\n#include "haze_spu_fuse.h"\n'
                    f'static void {name}(spu_context* ctx);\n')
    anchor = '#include "spu_helpers.h"\n'
    table = 'static const spu_func_entry spu_function_table[]'
    if source.count(anchor) != 1 or source.count(table) != 1:
        raise ValueError('lifted image layout changed')
    source = source[:entry.start()] + replacement + source[entry.end():]
    source = source.replace(anchor, anchor + declarations, 1)
    source = source.replace(table, function + '\n\n' + table, 1)
    return source, len(fused), len(links)
