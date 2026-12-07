"""Asset-free checks for scripts/diagnostics/visual_check.py: PNG decoding of
every filter type and the comparison rules on synthetic scenes."""
import json, struct, subprocess, sys, tempfile, zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts' / 'diagnostics'))
import visual_check as v

W, H = 256, 192


def scene(shift=0, square=(40, 40), dark=None, bright=0):
    """A lit gradient 'scene' with a small moving 'character' and optional
    darkened region (a lost shadow or broken lighting) or global brightness."""
    rgb = bytearray()
    for y in range(H):
        for x in range(W):
            r, g, b = (x + shift) % 256, (y * 4 // 3) % 256, (x + y) // 2 % 256
            if dark and dark[0] <= x < dark[0] + dark[2] and dark[1] <= y < dark[1] + dark[3]:
                r, g, b = r // 3, g // 3, b // 3
            sx, sy = square
            if sx <= x < sx + 8 and sy <= y < sy + 8:
                r, g, b = 255, 255, 0
            rgb += bytes(min(255, c + bright) for c in (r, g, b))
    return W, H, bytes(rgb)


def filtered_png(path, width, height, rgb, alpha):
    """Encode with every PNG filter type in turn, as WIC's adaptive filtering may."""
    channels = 4 if alpha else 3
    pixels = bytearray()
    for i in range(width * height):
        pixels += rgb[3 * i:3 * i + 3] + (bytes([i % 251]) if alpha else b'')
    stride = width * channels
    previous, raw = bytearray(stride), bytearray()
    for y in range(height):
        row = pixels[y * stride:(y + 1) * stride]
        kind = y % 5
        out = bytearray(stride)
        for i in range(stride):
            a = row[i - channels] if i >= channels else 0
            b = previous[i]; c = previous[i - channels] if i >= channels else 0
            if kind == 0: pred = 0
            elif kind == 1: pred = a
            elif kind == 2: pred = b
            elif kind == 3: pred = (a + b) >> 1
            else:
                p = a + b - c; pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else b if pb <= pc else c
            out[i] = (row[i] - pred) & 255
        raw += bytes([kind]) + out; previous = row
    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body) & 0xFFFFFFFF)
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8,
        6 if alpha else 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(bytes(raw))) + chunk(b'IEND', b''))


def main():
    base = scene()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for alpha in (False, True):
            filtered_png(tmp / 'f.png', W, 40, base[2][:W * 40 * 3], alpha)
            assert v.read_png(tmp / 'f.png') == (W, 40, base[2][:W * 40 * 3]), f'filters, alpha={alpha}'
        v.write_png(tmp / 'r.png', *base)
        assert v.read_png(tmp / 'r.png') == base

        same, _, _ = v.compare_images(base, scene())
        assert same['passed'] and same['mean'] == 0
        moved, _, _ = v.compare_images(base, scene(square=(48, 44)))  # a character moved a little
        assert moved['passed'], moved
        brighter, _, _ = v.compare_images(base, scene(bright=20))  # exposure/lighting change
        assert not brighter['passed'] and brighter['failing_fraction'] > .5, brighter
        shadow = (64, 64, 128, 96)
        lost, diff, failing = v.compare_images(base, scene(dark=shadow))  # a quarter of the scene changes
        assert not lost['passed'] and lost['failing_tiles'] >= 12, lost
        masked, _, _ = v.compare_images(base, scene(dark=shadow), masks=((.25, 1 / 3, .5, .5),))
        assert masked['passed'], masked
        shifted, _, _ = v.compare_images(base, scene(shift=12))  # framing moved
        assert not shifted['passed'], shifted
        assert moved['limits']['scale'] == 4 and moved['tiles'] == (W // 32) * (H // 32), moved
        exact, _, _ = v.compare_images(base, scene(square=(48, 44)), scale=1)  # per-pixel comparison
        assert exact['passed'] and exact['limits']['scale'] == 1 and exact['tiles'] == moved['tiles'], exact

        # Per-case limits: the scaled case allows more; explicit options win.
        assert v.image_limits('deck-16x9-900.png', {})['max_tiles'] == v.LIMITS['max_tiles']
        assert v.image_limits('deck-scaled-900.png', {})['max_tiles'] == v.CASE_LIMITS['scaled']['max_tiles']
        assert v.image_limits('deck-scaled-900.png', {'max_tiles': .01, 'mean': None})['max_tiles'] == .01
        assert v.image_limits('deck-scaled-900.png', {'mean': None})['mean'] == v.CASE_LIMITS['scaled']['mean']
        size, _, _ = v.compare_images(base, (W, H - 1, base[2][:W * (H - 1) * 3]))
        assert not size['passed'] and 'size' in size['reason']

        ref, act, report = tmp / 'ref', tmp / 'act', tmp / 'report'
        ref.mkdir(); act.mkdir()
        for name in ('deck-16x9-600', 'deck-16x9-900', 'later-16x9-600'):
            v.write_png(ref / f'{name}.png', *base)
        v.write_png(act / 'deck-16x9-600.png', *scene(square=(46, 40)))
        v.write_png(act / 'deck-16x9-900.png', *scene(dark=shadow))
        (ref / 'meta.json').write_text(json.dumps({'commit': 'reference'}))
        assert not v.compare_dirs(ref, act, report)
        result = json.loads((report / 'report.json').read_text())
        assert result['results']['deck-16x9-600.png']['passed']
        assert not result['results']['deck-16x9-900.png']['passed']
        assert result['results']['later-16x9-600.png']['reason'] == 'missing from the actual run'
        assert result['meta']['reference']['commit'] == 'reference'
        assert (report / 'deck-16x9-900.diff.png').exists() and not (report / 'deck-16x9-600.diff.png').exists()
        w, h, marked = v.read_png(report / 'deck-16x9-900.diff.png')
        assert (w, h) == (W, H) and marked[3 * (64 * W + 64):3 * (64 * W + 64) + 3] == b'\xff\x00\x00'

        # accept refuses an incomplete run and replaces references from a complete one.
        tool = [sys.executable, str(ROOT / 'scripts' / 'diagnose.py'), 'visual-check']
        assert subprocess.run(tool + ['accept', str(act), str(tmp / 'new')], capture_output=True).returncode
        (act / 'meta.json').write_text(json.dumps({'commit': 'candidate'}))
        assert subprocess.run(tool + ['accept', str(act), str(ref)], capture_output=True).returncode == 0
        assert sorted(p.name for p in ref.glob('*.png')) == ['deck-16x9-600.png', 'deck-16x9-900.png']
        assert json.loads((ref / 'meta.json').read_text())['commit'] == 'candidate'
        assert subprocess.run(tool + ['compare', str(ref), str(act)], capture_output=True).returncode == 0

        # Variants: a run matching any accepted variant passes; others still fail.
        other = tmp / 'other'; other.mkdir()
        for name in ('deck-16x9-600', 'deck-16x9-900'):
            v.write_png(other / f'{name}.png', *scene(shift=40))  # the run's other repeatable outcome
        (other / 'meta.json').write_text(json.dumps({'commit': 'outcome-b'}))
        assert not v.compare_dirs(ref, other, tmp / 'r2')
        assert subprocess.run(tool + ['accept', '--variant', str(other), str(ref)], capture_output=True).returncode == 0
        assert sorted(p.name for p in ref.glob('*.png')) == ['deck-16x9-600.png', 'deck-16x9-600~2.png',
                                                             'deck-16x9-900.png', 'deck-16x9-900~2.png']
        assert v.compare_dirs(ref, other, tmp / 'r3') and v.compare_dirs(ref, act, tmp / 'r4')
        r3 = json.loads((tmp / 'r3' / 'report.json').read_text())['results']['deck-16x9-600.png']
        assert r3['reference'] == 'deck-16x9-600~2.png' and r3['variants'] == 2
        v.write_png(other / 'deck-16x9-600.png', *scene(bright=20))
        assert not v.compare_dirs(ref, other, tmp / 'r5')
        assert json.loads((ref / 'meta.json').read_text())['variants'][0]['commit'] == 'outcome-b'
    print('Visual check: PNG filters, tolerance for small motion, failures for lighting, region, framing and size changes, masks, reports, explicit acceptance and outcome variants passed.')


if __name__ == '__main__':
    main()
