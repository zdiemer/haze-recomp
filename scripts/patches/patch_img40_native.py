"""Image 40: native cursor pairs, fused loop regions and a native edge search.

Image 40 is the game's software occlusion culler, one job per frame that the
main thread waits for before submitting the scene. Where little else limits
the frame (Cidade de Deus Defense, Las Palmas Sudorosas) its run time is the
frame time. Its hottest loops step through a few small lifted functions per
iteration; REGIONS lists the ones fused into single host functions
(spu_region.py), NATIVE the region and FUNCTIONS the whole functions that
run as host code instead (port/haze_img40_native.c). -SpuNativeValidate
builds compare each with the translation.
"""
import re

from .patch_native_cursor import patch as patch_cursor
from .spu_region import fuse_region

PREFIX = 'spu_0039_at_00F1C100_spu_func_'
# Each region is a cycle of call-free functions joined by tail jumps (a
# strongly connected component of the image's jump graph), hottest first in
# a Cidade de Deus Defense recording.
REGIONS = {
    # Shared-edge search: for each edge, scan the index list for the same
    # vertex pair in either order (0x6600/0x664C inner loop).
    'haze_img40_edges': (0x64D8, 0x6528, 0x6548, 0x6600, 0x664C, 0x6670, 0x667C, 0x6688, 0x669C,
                         0x66B4, 0x66C8),
    # Polygon clipping, one loop per plane: classify each vertex against the
    # plane and emit the inside ones and the crossings.
    'haze_img40_clip_a': (0x3AB8, 0x3B30, 0x3B58, 0x3B74, 0x3B84, 0x3BA8),
    'haze_img40_clip_b': (0x3C18, 0x3C90, 0x3CB8, 0x3CD4, 0x3CE4, 0x3D08),
    'haze_img40_clip_c': (0x3D78, 0x3DF0, 0x3E1C, 0x3E3C, 0x3E4C, 0x3E70),
    'haze_img40_clip_d': (0x3EE8, 0x3F60, 0x3F8C, 0x3FAC, 0x3FBC, 0x3FE0),
    'haze_img40_clip_e': (0x4050, 0x40C8, 0x40F4, 0x4114, 0x4124, 0x4148),
    'haze_img40_clip_f': (0x4190, 0x419C, 0x41B0, 0x4220),
    'haze_img40_scan': (0x6808, 0x686C, 0x6888, 0x6894, 0x68A0),
    # Span depth test: step the interpolated depth until it passes the buffer.
    'haze_img40_span_test': (0x35B4, 0x35D0),
    # Span depth write: keep the farther of the buffer and the interpolated depth.
    'haze_img40_span_write': (0x5598, 0x55BC, 0x561C, 0x56C0, 0x57B8, 0x57F0, 0x5824),
}


# The edge search runs as host code from its polygon loop head
# (port/haze_img40_native.c). Its two exits read only r1, r18, r27-r52 and
# r80 up (a context-sensitive liveness pass over the image), and the search
# writes none of those but r18.
NATIVE = {
    'haze_img40_edges': {'entry': 0x64D8, 'function': 'haze_img40_edge_search',
                         'exits': {1: 0x67F0, 2: 0x67E0}, 'dead': 'HAZE_IMG40_EDGES_DEAD'},
}


# Whole functions that run as host code from entry to return, with the stack
# depth their translations use below r1 (scratch the validator skips).
FUNCTIONS = {
    # Occludee face test: transform, clip, rasterize and depth-test one face
    # of an object's bounds. Its callees include the clip regions above.
    0x49F0: ('haze_img40_face_test', 'HAZE_IMG40_FACE_STACK'),
    # Occluder polygon: the same transform and clip, then a scan conversion
    # that keeps the larger depth per pixel.
    0x5830: ('haze_img40_occluder', 'HAZE_IMG40_OCCLUDER_STACK'),
}


def replace_function(source, address, native, stack):
    pattern = re.compile(r'^void ' + PREFIX + f'{address:08X}' + r'\(spu_context\* ctx\) \{\n(.*?)^\}\n',
                         re.S | re.M)
    matches = pattern.findall(source)
    if len(matches) != 1:
        raise ValueError(f'Image-40 function {address:X} not found exactly once')
    original = f'img40_translated_{address:08X}'
    replacement = (f'static void {original}(spu_context* ctx) {{\n{matches[0]}}}\n\n'
                   f'void {PREFIX}{address:08X}(spu_context* ctx) {{\n'
                   f'#ifdef HAZE_SPU_REGION_VALIDATE\n'
                   f'    haze_spu_function_validate(ctx, {original}, {native}, 0x{address:X}u, {stack});\n'
                   f'#else\n'
                   f'    if (!{native}(ctx)) {original}(ctx);\n'
                   f'#endif\n'
                   f'}}\n')
    return pattern.sub(lambda _: replacement, source, count=1)


def patch(source):
    source = patch_cursor(source)
    anchor = '#include "spu_helpers.h"\n'
    if source.count(anchor) != 1:
        raise ValueError('Image-40 include layout changed')
    source = source.replace(anchor, anchor + '#include "haze_img40_native.h"\n', 1)
    for name, members in REGIONS.items():
        source = fuse_region(source, PREFIX, members, name, NATIVE.get(name))
    for address, (native, stack) in FUNCTIONS.items():
        source = replace_function(source, address, native, stack)
    return source
