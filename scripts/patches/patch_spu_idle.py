"""Add an opt-in host wait to Haze's exact empty-queue retry, in a build copy.

The generated/game-derived sources stay ignored and unchanged. Fail closed if
the audited caller changes: the queue call must still precede the same retry.
"""
import hashlib

ENTRY = 'void spu_0028_at_00EC7980_spu_func_00003378(spu_context* ctx) {'
DIGEST = 'e01f6d66d75b40b67e111fee425e55cb9b2009afa107da051a96d43a558379f7'
IMAGE_DIGEST = '8b5ca983a0b11d05e61763adb21742f68556ccf58e6610ebc7333d6db0ed5c1a'
RETRY = 'if (ctx->gpr[3]._u32[0] != 0) goto loc_00003378;'
# Application 01.36's image 29, renamed to the 01.00 image by
# scripts/patches/port.py: the same loop at 0x3360 with other registers
# (port/haze_spu_idle.c), and the queue pop at 0x3B40 with the same results.
IMAGE_DIGEST_0136 = 'f9fe0ad8a1235f7dbd5d6915ff5833a0d38249379eb6f0688c4ea7986465774a'
DIGEST_0136 = '45c70a35c056b51de87b06feb776afb483ca2185408d3ba263f5e6581f7ca85a'
VERSIONS = {
    IMAGE_DIGEST: ('00003378', DIGEST),
    IMAGE_DIGEST_0136: ('00003360', DIGEST_0136),
}


def patch(source):
    version = VERSIONS.get(hashlib.sha256(source.encode()).hexdigest())
    if version is None:
        raise ValueError('Haze SPU image changed; audit queue implementation before enabling the native wait patch')
    address, digest = version
    entry, retry = ENTRY.replace('00003378', address), RETRY.replace('00003378', address)
    begin = source.index(entry)
    end = source.index('\nvoid ', begin + len(entry))
    body = source[begin:end]
    if hashlib.sha256(body.encode()).hexdigest() != digest:
        raise ValueError('Haze SPU idle caller changed; audit before enabling the native wait patch')
    # The second retry follows a different operation and must remain untouched.
    body = body.replace(entry, entry + '\n        extern void haze_spu_idle_wait(spu_context*);', 1)
    body = body.replace(retry,
        f'if (ctx->gpr[3]._u32[0] != 0) {{ haze_spu_idle_wait(ctx); goto loc_{address}; }}', 1)
    return source[:begin] + body + source[end:]
