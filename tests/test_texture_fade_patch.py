"""Audit the texture fade patch: one sharpening step changes, nothing else."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from patches.patch_texture_fade import patch, ENTRY, STEP, SNAP
from patches.patch_guest_pacer import patch as pacing
from patches.patch_save_status import patch as saves

source = Path(sys.argv[1]).read_bytes().replace(b'\r\n', b'\n').decode('latin1')
for base in (source, saves(pacing(source))):
    modified = patch(base)
    start = modified.index(ENTRY)
    body = modified[start:modified.index('\nvoid ', start + len(ENTRY))]
    assert body.count(SNAP) == 1 and STEP not in body
    assert modified[:start] + body.replace(SNAP, STEP, 1) + modified[start + len(body):] == base
    # Coarsening, the in-range snap and the min-LOD write keep the original translation.
    assert 'ctx->fpr[0] = ppu_fp_single(ppu_fadd(ctx->fpr[31], ctx->fpr[13]));' in body
    assert 'ctx->fpr[1] = ppu_fp_single(ppu_fsub(ctx->fpr[1], ctx->fpr[12]));' in body
    assert 'ctx->lr = 0x006A7380; func_007246B8(ctx);' in body
for rejected in (patch(source), source.replace(ENTRY, ENTRY + '\n        /* nop */;', 1), source + '\n' + ENTRY + '\n}\n'):
    try:
        patch(rejected)
    except ValueError:
        pass
    else:
        raise AssertionError('Accepted an unaudited texture streamer tick')
print('Texture fade guard, single sharpening step and unchanged coarsening path pass.')
