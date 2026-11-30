"""Guard BLUS30094's job-list polling delay without changing its work checks.

0x477258 polls 0x4771A0 (count the listed job slots whose 0x682510 check is
still false) and sleeps 1 ms between checks. Only that delay call is routed
through the native wait, which can end the sleep early once the guest's own
check would pass. 0x682510's slot semantics are audited by the job-wait patch.
"""
import hashlib

DIGESTS = {
    '00477258': '28a2b5ac1932f2b6fa76c158cf20ad328ee3aa2747a0109d4cc137a6cb5d6068',
    '004771A0': '7761ed4ee3cd3ef9c65d09f7a4eea3bfe497f39894c41716a9db9cb46a160ef1',
}
CALL = 'ctx->lr = 0x004772A0; func_0068EFC0(ctx); DRAIN_TRAMPOLINE(ctx);'
DECLARATION = '        extern void haze_job_list_wait_call(ppu_context*);\n'


def patch(source):
    bodies = {}
    for address, digest in DIGESTS.items():
        entry = f'void func_{address}(ppu_context* ctx) {{'
        begin = source.index(entry)
        end = source.index('\nvoid ', begin + len(entry))
        body = source[begin:end]
        if hashlib.sha256(body.encode('latin1')).hexdigest() != digest:
            raise ValueError(f'Haze job-list wait function {address} changed; re-audit the boundary')
        bodies[address] = body
    body = bodies['00477258']
    assert body.count(CALL) == 1
    changed = body.replace('{\n', '{\n' + DECLARATION, 1)
    changed = changed.replace(CALL, CALL.replace('func_0068EFC0', 'haze_job_list_wait_call'), 1)
    return source.replace(body, changed, 1)
