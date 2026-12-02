"""Image 32: the audited effects arithmetic plus the particle loop as host code.

The effects batch (image 32) spends most of its time in one loop, 0x9A00 to
its exit at 0x9BC4, which updates an emitter's particles. In heavy combat four
of these jobs run about 2 ms each, and the main thread waits for them. The
loop's entry runs port/haze_img32_particles.c instead; when that declines, the
translated loop runs member by member as before. -SpuNativeValidate builds
compare the two on every sixteenth emitter.
"""
import re

from .patch_job13_native import patch as patch_job13

PREFIX = 'spu_0031_at_00ECEC00_spu_func_'
ENTRY = PREFIX + '00009A00'
EXIT = PREFIX + '00009BC4'


def patch(source):
    source = patch_job13(source)
    anchor = '#include "spu_helpers.h"\n'
    if source.count(anchor) != 1:
        raise ValueError('Image-32 include layout changed')
    source = source.replace(anchor, anchor + '#include "haze_img32_particles.h"\n'
                            '#include "haze_spu_region.h"\n', 1)
    pattern = re.compile(r'^void ' + ENTRY + r'\(spu_context\* ctx\) \{\n(.*?)^\}\n', re.S | re.M)
    bodies = pattern.findall(source)
    if len(bodies) != 1 or source.count('void ' + EXIT + '(spu_context* ctx) {') != 1:
        raise ValueError('Image-32 particle loop not found exactly once')
    replacement = f'''static void img32_translated_00009A00(spu_context* ctx) {{
{bodies[0]}}}

/* The particle loop as translated, member by member, to its exit. */
static void img32_particles_translated(spu_context* ctx, unsigned entry) {{
    (void)entry;
    img32_translated_00009A00(ctx);
    while (g_spu_trampoline_fn != {EXIT}) {{
        void (*next)(spu_context*) = g_spu_trampoline_fn;
        if (next == {ENTRY}) next = img32_translated_00009A00;
        g_spu_trampoline_fn = 0;
        next(ctx);
    }}
}}

static void img32_particles_run(spu_context* ctx, unsigned entry) {{
    if (haze_img32_particles(ctx)) {{
        haze_job13_native_note(HAZE_JOB13_NATIVE_PARTICLES);
        ctx->pc = 0x9BC4;
        g_spu_trampoline_fn = {EXIT};
        return;
    }}
    img32_particles_translated(ctx, entry);
}}

void {ENTRY}(spu_context* ctx) {{
    if (!haze_spu_region_ready(ctx)) {{ img32_translated_00009A00(ctx); return; }}
#ifdef HAZE_SPU_REGION_VALIDATE
    haze_spu_loop_validate(ctx, img32_particles_translated, img32_particles_run, 0u, 0x9A00u,
                           haze_img32_dead, HAZE_IMG32_PARTICLES_STACK);
#else
    img32_particles_run(ctx, 0u);
#endif
}}
'''
    return pattern.sub(lambda _: replacement, source, count=1)
