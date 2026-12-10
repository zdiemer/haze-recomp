"""Route image 41's track key search to host code (port/haze_img41_native.c).

Image 41 is the animation job the simulation forks twelve ways each frame and
waits for. Per animation track, 0x96A8 looks up its position and rotation
tracks and samples each through 0x93A8, which finds the bracketing keys (0x8640 binary searches
the key times through 0x7450's seven-way key-format switch), decodes both key
values through 0x8ED8's seven-way value switch and blends them. The translated
bodies stay as the fallback for active diagnostic hooks.
-SpuNativeValidate builds run both and compare every call.
"""
import hashlib
import re

IMAGE_DIGEST = '3418cb5caed4c1668ab0bc099c41b75961d389d822c7d2a3d4f711468feae909'
PREFIX = 'spu_0040_at_00F21800_spu_func_'
SITES = {
    '00008640': 'haze_img41_key_search',
    '000093A8': 'haze_img41_track_sample',
    '000096A8': 'haze_img41_track_pose',
}
# Application 01.36's image 41, renamed to the 01.00 image by
# scripts/patches/port.py. The 36 functions the kernels replace and reach are
# the 01.00 code 8 bytes later, with the same registers; the key and value
# jump tables hold the 01.00 cases plus 8 and the quaternion lane table is
# unchanged (port/haze_img41_native.c, IMG41_CODE). scripts/spu_liveness.py
# gives the same live registers after each call.
IMAGE_DIGEST_0136 = '5789a32a28b4bcb8fc4f103e1c98211d5de0aff285b95ee8b0512f51643a2666'
SITES_0136 = {'%08X' % (int(address, 16) + 8): native for address, native in SITES.items()}


def patch(source):
    digest = hashlib.sha256(source.encode()).hexdigest()
    if digest not in (IMAGE_DIGEST, IMAGE_DIGEST_0136):
        raise ValueError('Image-41 source changed; re-audit the native key search')
    sites = SITES if digest == IMAGE_DIGEST else SITES_0136
    anchor = '#include "spu_helpers.h"\n'
    if source.count(anchor) != 1:
        raise ValueError('Image-41 include layout changed')
    source = source.replace(anchor, anchor + '#include "haze_img41_native.h"\n', 1)
    for address, native in sites.items():
        pattern = re.compile(r'^void ' + PREFIX + address + r'\(spu_context\* ctx\) \{\n(.*?)^\}\n', re.S | re.M)
        matches = pattern.findall(source)
        if len(matches) != 1:
            raise ValueError(f'Image-41 function {address} not found exactly once')
        original = f'img41_translated_{address}'
        replacement = (f'static void {original}(spu_context* ctx) {{\n{matches[0]}}}\n\n'
                       f'static void img41_native_{address}(spu_context* ctx) {{\n'
                       f'    if (!{native}(ctx)) {original}(ctx);\n'
                       f'}}\n\n'
                       f'void {PREFIX}{address}(spu_context* ctx) {{\n'
                       f'#ifdef HAZE_IMG41_NATIVE_VALIDATE\n'
                       f'    haze_img41_validate(ctx, {original}, img41_native_{address}, 0x{int(address, 16):X}u);\n'
                       f'#else\n'
                       f'    img41_native_{address}(ctx);\n'
                       f'#endif\n'
                       f'}}\n')
        source = pattern.sub(lambda _: replacement, source, count=1)
    return source
