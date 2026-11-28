"""Fuse image 41's pose-sampling subtree into one host function (spu_fuse.py).

Image 41 is the animation job the simulation forks twelve ways each frame and
waits for. 0x9868 samples one animation into a pose: per track it binary
searches the key times (0x8640) and decodes keys through two seven-way format
switches (0x7450 key times, 0x8ED8 values). The subtree has no DMA, channel
or stop operations. The jump-table targets below are the image's tables at
LS 0x74B4 and 0x8F2C.
"""
import hashlib
from .spu_fuse import fuse

IMAGE_DIGEST = '3418cb5caed4c1668ab0bc099c41b75961d389d822c7d2a3d4f711468feae909'
PREFIX = 'spu_0040_at_00F21800_spu_func_'
ROOT = 0x9868
TABLES = {
    0x7450: (0x74D0, 0x7528),
    0x8ED8: (0x8F48, 0x9324, 0x92A4, 0x9224, 0x91A8, 0x90D0, 0x8FB0),
}


def patch(source):
    if hashlib.sha256(source.encode()).hexdigest() != IMAGE_DIGEST:
        raise ValueError('Image-41 source changed; re-audit the fused subtree and its jump tables')
    return fuse(source, PREFIX, ROOT, TABLES, 'haze_fused_00009868')[0]
