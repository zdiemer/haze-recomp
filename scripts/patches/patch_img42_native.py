"""Image 42: the audited triplet copy plus whole functions as host code.

Image 42 runs one long job per frame in some chapters (Return to the
Landcarrier, The Promised Land), and the main thread's job-list poll waits for
it. FUNCTIONS lists the functions that run as host code from entry to return
instead (port/haze_img42_native.c). -SpuNativeValidate builds compare each
with the translation.
"""
import hashlib
import re

from .patch_spu_triplet_copy import IMAGE_DIGEST_0136, patch as patch_triplet

PREFIX = 'spu_0041_at_00F2E380_spu_func_'

# Address: (host function, stack depth its translation uses below r1, whether
# callers read only the preferred word of r3).
FUNCTIONS = {
    # Segment-box overlap test; callers test only r3's preferred word.
    0x4E08: ('haze_img42_segment_box', 'HAZE_IMG42_SEGMENT_BOX_STACK', True),
    # Segment into an object's frame (transpose, offset, two rotations).
    0x4CE8: ('haze_img42_to_local', 'HAZE_IMG42_TO_LOCAL_STACK', False),
    # Record cache lookup, when the record is cached (the translation fetches
    # a missing one).
    0x38D8: ('haze_img42_record_hit', 'HAZE_IMG42_RECORD_HIT_STACK', False),
}
# Application 01.36's image 42 (IMAGE_DIGEST_0136): 0x4E08 and 0x4CE8 are the
# same code and registers 0x28 bytes later, as are their callees elsewhere;
# 0x38D8 has not moved, and the functions it reaches differ only in the
# operand order of adds. Callers read the same registers afterwards
# (scripts/spu_liveness.py).
MOVED_0136 = {0x4E08: 0x4E30, 0x4CE8: 0x4D10}


def replace_function(source, address, native, stack, r3_word):
    pattern = re.compile(r'^void ' + PREFIX + f'{address:08X}' + r'\(spu_context\* ctx\) \{\n(.*?)^\}\n',
                         re.S | re.M)
    matches = pattern.findall(source)
    if len(matches) != 1:
        raise ValueError(f'Image-42 function {address:X} not found exactly once')
    original = f'img42_translated_{address:08X}'
    validate = 'haze_spu_function_validate_word' if r3_word else 'haze_spu_function_validate'
    replacement = (f'static void {original}(spu_context* ctx) {{\n{matches[0]}}}\n\n'
                   f'void {PREFIX}{address:08X}(spu_context* ctx) {{\n'
                   f'#ifdef HAZE_SPU_REGION_VALIDATE\n'
                   f'    {validate}(ctx, {original}, {native}, 0x{address:X}u, {stack});\n'
                   f'#else\n'
                   f'    if (!{native}(ctx)) {original}(ctx);\n'
                   f'#endif\n'
                   f'}}\n')
    return pattern.sub(lambda _: replacement, source, count=1)


def patch(source):
    moved = MOVED_0136 if hashlib.sha256(source.encode()).hexdigest() == IMAGE_DIGEST_0136 else {}
    source = patch_triplet(source)
    anchor = '#include "spu_helpers.h"\n'
    if source.count(anchor) != 1:
        raise ValueError('Image-42 include layout changed')
    source = source.replace(anchor, anchor + '#include "haze_img42_native.h"\n'
                            '#include "haze_spu_region.h"\n', 1)
    for address, (native, stack, r3_word) in FUNCTIONS.items():
        source = replace_function(source, moved.get(address, address), native, stack, r3_word)
    return source
