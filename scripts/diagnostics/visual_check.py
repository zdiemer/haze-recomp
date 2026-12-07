"""Scene visual regression checks against locally approved reference images.

  diagnose.py visual-check run <name> [--exe EXE] [--scenes deck,later] [--cases 16x9,scaled] [--env K=V]
  diagnose.py visual-check compare <reference dir> <actual dir> [--report DIR]
  diagnose.py visual-check accept <actual dir> <reference dir> [--variant]

`run` plays each benchmark scene once per case on the frame-locked clock with
the GPU drained at every frame boundary, and saves the presented window at
fixed gameplay frames: one while the player stands still after the intro
effect, one during the camera sweep. Output:
local/visual/<name>/<scene>-<case>-<frame>.png plus meta.json (build, effective
settings). The images come from the local game, so references stay local too
(default local/visual/reference); nothing here is committed. `accept` copies a
reviewed run over the references (--variant adds it beside them); nothing
updates them automatically.

`compare` checks every reference image that has an actual counterpart. Both
images are reduced to averages of 4x4 pixels (--scale), so an edge that moved
by a pixel mostly cancels, and split into tiles of 32x32 original pixels. A
tile fails when its mean absolute difference (0..255, max over RGB) exceeds
--tile-mean. A pair fails when more than --max-tiles of its tiles fail, or its
overall mean exceeds --mean. Explicit options override the per-case limits in
CASE_LIMITS. A reference may hold accepted variants (name~2.png...) for scenes
whose runs settle into one of a few outcomes; the closest variant decides.
The defaults allow the small, local differences left by animated characters
and effects while failing changes to lighting, shadows, composition or
framing. Masks (--mask x,y,w,h in fractions of the image) exclude regions.
Failures write <name>.diff.png: the amplified difference with failing tiles
marked.
Exit status 1 means at least one pair failed or was missing.
"""
import argparse, hashlib, json, os, shutil, struct, subprocess, sys, time, zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SETTLE, SWEEP = 900, 360
FRAMES = (900, 1080)  # standing after the intro effect, then mid-sweep
# Limits per case where run-to-run noise differs: at 50% render scale a sub-pixel
# difference in camera position is magnified, so that case checks size and framing.
LIMITS = {'tile': 32, 'scale': 4, 'tile_mean': 6.0, 'max_tiles': 0.10, 'mean': 3.0}
CASE_LIMITS = {'scaled': {'max_tiles': 0.30, 'mean': 6.0}}
CASES = {
    # name: environment over the benchmark profile (render 2560x1440, FXAA,
    # 8192 shadows). Windowed, so captures don't depend on the monitor.
    '16x9': {'RSX_WINDOW_MODE': 'windowed', 'RSX_WINDOW_SIZE': '1280x720',
             'RSX_RENDER_RESOLUTION': '1280x720'},
    'scaled': {'RSX_WINDOW_MODE': 'windowed', 'RSX_WINDOW_SIZE': '1280x720',
               'RSX_RENDER_RESOLUTION': '1280x720', 'HAZE_RENDER_SCALE': '50'},
    'ultrawide': {'RSX_WINDOW_MODE': 'windowed', 'RSX_WINDOW_SIZE': '1720x720',
                  'RSX_RENDER_RESOLUTION': '1280x720'},
    'stretch': {'RSX_WINDOW_MODE': 'windowed', 'RSX_WINDOW_SIZE': '1720x720',
                'RSX_RENDER_RESOLUTION': '1280x720', 'RSX_ASPECT_RATIO': 'stretch'},
    # The third capture looks about 28 degrees up or down (shadows, depth).
    'pitch': {'RSX_WINDOW_MODE': 'windowed', 'RSX_WINDOW_SIZE': '1280x720',
              'RSX_RENDER_RESOLUTION': '1280x720', 'HAZE_BENCHMARK_SWEEP_AXIS': 'pitch'},
}


# --- PNG (8-bit RGB/RGBA, non-interlaced) ------------------------------------

def read_png(path):
    data = Path(path).read_bytes()
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError(f'{path}: not a PNG')
    at, idat, width = 8, [], None
    while at < len(data):
        size, kind = struct.unpack('>I4s', data[at:at + 8])
        body = data[at + 8:at + 8 + size]
        if kind == b'IHDR':
            width, height, depth, color, _, _, interlace = struct.unpack('>IIBBBBB', body)
            if depth != 8 or color not in (2, 6) or interlace:
                raise ValueError(f'{path}: unsupported PNG (depth {depth}, color {color}, interlace {interlace})')
            channels = 3 if color == 2 else 4
        elif kind == b'IDAT':
            idat.append(body)
        elif kind == b'IEND':
            break
        at += 12 + size
    raw = zlib.decompress(b''.join(idat))
    stride = width * channels
    out, previous = bytearray(), bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind, row = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        if kind == 1:
            for i in range(channels, stride): row[i] = (row[i] + row[i - channels]) & 255
        elif kind == 2:
            for i in range(stride): row[i] = (row[i] + previous[i]) & 255
        elif kind == 3:
            for i in range(stride):
                left = row[i - channels] if i >= channels else 0
                row[i] = (row[i] + ((left + previous[i]) >> 1)) & 255
        elif kind == 4:
            for i in range(stride):
                a = row[i - channels] if i >= channels else 0
                b, c = previous[i], previous[i - channels] if i >= channels else 0
                p = a + b - c; pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif kind:
            raise ValueError(f'{path}: bad filter {kind}')
        previous = row
        out += row if channels == 3 else bytes(v for i, v in enumerate(row) if i % 4 != 3)
    return width, height, bytes(out)


def write_png(path, width, height, rgb):
    rows = b''.join(b'\x00' + rgb[y * width * 3:(y + 1) * width * 3] for y in range(height))
    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body) & 0xFFFFFFFF)
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
                           + chunk(b'IDAT', zlib.compress(rows, 6)) + chunk(b'IEND', b''))


# --- comparison ---------------------------------------------------------------

def parse_mask(text):
    x, y, w, h = (float(v) for v in text.split(','))
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x + 1e-9 and 0 < h <= 1 - y + 1e-9):
        raise argparse.ArgumentTypeError(f'mask {text!r} must be x,y,w,h fractions inside the image')
    return x, y, w, h


def downsample(image, f):
    """Box-average f x f blocks (drops a partial edge row/column)."""
    w, h, p = image
    if f <= 1:
        return image
    W, H = w // f, h // f
    out = bytearray(W * H * 3)
    for Y in range(H):
        for X in range(W):
            for c in range(3):
                acc = 0
                for y in range(Y * f, Y * f + f):
                    o = 3 * (y * w + X * f) + c
                    acc += sum(p[o:o + 3 * f:3])
                out[3 * (Y * W + X) + c] = acc // (f * f)
    return W, H, bytes(out)


def compare_images(reference, actual, tile=32, scale=4, tile_mean=6.0, max_tiles=0.10, mean=3.0, masks=()):
    """Returns (result dict, per-pixel difference bytes, failing tile list), all at
    full size. The difference is taken between scale x scale averages, so a
    sub-pixel shift of an edge mostly cancels while lighting changes remain."""
    (w, h, a), (w2, h2, b) = reference, actual
    if (w, h) != (w2, h2):
        return {'passed': False, 'reason': f'size {w2}x{h2} differs from reference {w}x{h}'}, None, []
    if scale > 1:
        result, small, failing = compare_images(downsample(reference, scale), downsample(actual, scale),
                                                max(1, tile // scale), 1, tile_mean, max_tiles, mean, masks)
        result['limits'].update(tile=tile, scale=scale)
        sw = w // scale
        diff = bytearray(w * h)
        for y in range(min(h, (h // scale) * scale)):
            row = small[(y // scale) * sw:(y // scale + 1) * sw]
            diff[y * w:y * w + sw * scale] = bytes(d for d in row for _ in range(scale))
        return result, diff, [(tx * scale, ty * scale, m) for tx, ty, m in failing]
    masked = bytearray(w * h)
    for x0, y0, mw, mh in masks:
        for y in range(int(y0 * h), min(h, int((y0 + mh) * h + .5))):
            masked[y * w + int(x0 * w):y * w + min(w, int((x0 + mw) * w + .5))] = b'\x01' * (min(w, int((x0 + mw) * w + .5)) - int(x0 * w))
    diff = bytearray(w * h)
    for i in range(w * h):
        if not masked[i]:
            j = 3 * i
            diff[i] = max(abs(a[j] - b[j]), abs(a[j + 1] - b[j + 1]), abs(a[j + 2] - b[j + 2]))
    tiles, failing, total, counted = 0, [], 0, 0
    for ty in range(0, h, tile):
        for tx in range(0, w, tile):
            s = n = 0
            for y in range(ty, min(h, ty + tile)):
                row = y * w
                for x in range(tx, min(w, tx + tile)):
                    if not masked[row + x]:
                        s += diff[row + x]; n += 1
            if not n:
                continue
            tiles += 1; total += s; counted += n
            if s / n > tile_mean:
                failing.append((tx, ty, round(s / n, 1)))
    overall = total / counted if counted else 0.0
    fraction = len(failing) / tiles if tiles else 0.0
    passed = fraction <= max_tiles and overall <= mean
    result = {'passed': passed, 'mean': round(overall, 3), 'failing_tiles': len(failing), 'tiles': tiles,
              'failing_fraction': round(fraction, 4), 'limits': {'tile': tile, 'scale': 1, 'tile_mean': tile_mean,
              'max_tiles': max_tiles, 'mean': mean, 'masks': [list(m) for m in masks]}}
    if not passed:
        result['reason'] = (f'{len(failing)} of {tiles} tiles ({fraction:.1%}) above mean {tile_mean}'
                            if fraction > max_tiles else f'overall mean {overall:.2f} above {mean}')
    return result, diff, failing


def diff_image(width, height, diff, failing, tile):
    rgb = bytearray(width * height * 3)
    for i, d in enumerate(diff):
        v = min(255, d * 4); rgb[3 * i:3 * i + 3] = bytes((v, v, v))
    for tx, ty, _ in failing:  # outline failing tiles in red
        for x in range(tx, min(width, tx + tile)):
            for y in (ty, min(height, ty + tile) - 1):
                rgb[3 * (y * width + x):3 * (y * width + x) + 3] = b'\xff\x00\x00'
        for y in range(ty, min(height, ty + tile)):
            for x in (tx, min(width, tx + tile) - 1):
                rgb[3 * (y * width + x):3 * (y * width + x) + 3] = b'\xff\x00\x00'
    return bytes(rgb)


def variant_groups(folder):
    """{image name: [reference files]}: name.png plus accepted variants name~N.png."""
    groups = {}
    for path in sorted(Path(folder).glob('*.png')):
        stem = path.stem.split('~')[0]
        groups.setdefault(stem + '.png', []).append(path)
    return groups


def image_limits(name, overrides):
    """Limits for one image: defaults, then its case's, then explicit options."""
    parts = Path(name).stem.split('-')
    limits = dict(LIMITS, **CASE_LIMITS.get(parts[1] if len(parts) > 2 else '', {}))
    limits.update({k: v for k, v in overrides.items() if v is not None})
    return limits


def compare_dirs(reference, actual, report, **overrides):
    results, ok = {}, True
    groups = variant_groups(reference)
    if not groups:
        raise SystemExit(f'no reference images in {reference}')
    Path(report).mkdir(parents=True, exist_ok=True)
    for name, variants in groups.items():
        act = Path(actual) / name
        if not act.exists():
            results[name] = {'passed': False, 'reason': 'missing from the actual run'}; ok = False
            continue
        d = read_png(act)
        best = None
        limits = image_limits(name, overrides)
        for variant in variants:  # the closest accepted variant decides
            r = read_png(variant)
            result, diff, failing = compare_images(r, d, **limits)
            score = (not result['passed'], result.get('failing_fraction', 1), result.get('mean', 1e9))
            if best is None or score < best[0]:
                best = (score, r, result, diff, failing, variant.name)
        _, r, result, diff, failing, matched = best
        result['reference'] = matched; result['variants'] = len(variants)
        ref = Path(name)
        results[name] = result
        if not result['passed']:
            ok = False
            if diff is not None:
                write_png(Path(report) / (ref.stem + '.diff.png'), r[0], r[1],
                          diff_image(r[0], r[1], diff, failing, limits['tile']))
        print(f"{'pass' if result['passed'] else 'FAIL'} {name} (closest of {len(variants)}: {matched}): "
              + (result.get('reason') or f"mean {result['mean']}, {result['failing_tiles']}/{result['tiles']} tiles"))
    meta = {}
    for side, folder in (('reference', reference), ('actual', actual)):
        m = Path(folder) / 'meta.json'
        if m.exists(): meta[side] = json.loads(m.read_text())
    (Path(report) / 'report.json').write_text(json.dumps({'passed': ok, 'results': results, 'meta': meta}, indent=1))
    return ok


# --- capture ------------------------------------------------------------------

def run(args):
    out = ROOT / 'local' / 'visual' / args.name
    if out.exists():
        raise SystemExit(f'{out} exists')
    out.mkdir(parents=True)
    exe = Path(args.exe).resolve()
    meta = {'exe': str(exe), 'exe_sha256': hashlib.sha256(exe.read_bytes()).hexdigest(), 'frames': FRAMES,
            'settle': SETTLE, 'sweep': SWEEP, 'profile': 'config/benchmarks/timedemo.ini', 'runs': {},
            'commit': subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()}
    failed = False
    for scene in args.scenes.split(','):
        for case in args.cases.split(','):
            stem = f'visual-{args.name}-{scene}-{case}'
            shots = out / f'.{scene}-{case}'; shots.mkdir()
            env = dict(CASES[case], HAZE_BENCHMARK_SYNC_GPU='1', HAZE_SCREENSHOT_DIR=str(shots),
                       HAZE_BENCHMARK_SCREENSHOTS=','.join(map(str, FRAMES)))
            env.update(item.split('=', 1) for item in args.env)
            command = [sys.executable, str(ROOT / 'scripts' / 'diagnose.py'), 'timedemo-run', stem, '--scene', scene,
                       '--exe', str(exe), '--settle', str(SETTLE), '--sweep', str(SWEEP), '--attempts', '2']
            if args.shared_root:
                command += ['--shared-root', args.shared_root]
            for key, value in env.items():
                command += ['--env', f'{key}={value}']
            print(f'{scene} {case}: running', flush=True)
            done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
            images = sorted(shots.glob('*.png'), key=lambda p: p.stat().st_mtime)
            meta['runs'][f'{scene}-{case}'] = {'environment': env, 'status': done.returncode, 'images': len(images)}
            if done.returncode or len(images) != len(FRAMES):
                failed = True
                print(f'{scene} {case}: run status {done.returncode}, {len(images)} images\n{done.stdout[-1500:]}{done.stderr[-1500:]}')
            for frame, image in zip(FRAMES, images):
                image.replace(out / f'{scene}-{case}-{frame}.png')
            shutil.rmtree(shots, ignore_errors=True)
            if not args.keep_runs:  # the timedemo reports are not needed here
                for item in (ROOT / 'local' / 'timedemo' / 'out').glob(stem + '-*'):
                    item.unlink()
    (out / 'meta.json').write_text(json.dumps(meta, indent=1))
    print(f'images in {out}')
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='action', required=True)
    r = sub.add_parser('run'); r.add_argument('name')
    r.add_argument('--exe', default=str(ROOT / 'build' / 'haze' / 'HazeRecomp.exe'))
    r.add_argument('--scenes', default='deck'); r.add_argument('--cases', default=','.join(CASES))
    r.add_argument('--shared-root'); r.add_argument('--keep-runs', action='store_true')
    r.add_argument('--env', action='append', default=[], metavar='KEY=VALUE',
                   help='extra game environment for every case (experiments, injected regressions)')
    c = sub.add_parser('compare'); c.add_argument('reference'); c.add_argument('actual')
    c.add_argument('--report', help='default: <actual>/report')
    c.add_argument('--tile-mean', type=float, help=f"failing tile mean (default {LIMITS['tile_mean']})")
    c.add_argument('--max-tiles', type=float, help=f"failing tile fraction allowed (default {LIMITS['max_tiles']}; scaled {CASE_LIMITS['scaled']['max_tiles']})")
    c.add_argument('--mean', type=float, help=f"overall mean allowed (default {LIMITS['mean']}; scaled {CASE_LIMITS['scaled']['mean']})")
    c.add_argument('--scale', type=int, help=f"compare averages of NxN pixels (default {LIMITS['scale']}; 1 is per pixel)")
    c.add_argument('--mask', type=parse_mask, action='append', default=[])
    a = sub.add_parser('accept'); a.add_argument('actual'); a.add_argument('reference')
    a.add_argument('--variant', action='store_true',
                   help='add the images as another accepted variant instead of replacing the references')
    args = parser.parse_args()
    if args.action == 'run':
        for case in args.cases.split(','):
            if case not in CASES: parser.error(f'unknown case {case}; choose from {", ".join(CASES)}')
        return run(args)
    if args.action == 'compare':
        ok = compare_dirs(args.reference, args.actual, args.report or Path(args.actual) / 'report',
                          tile_mean=args.tile_mean, max_tiles=args.max_tiles, mean=args.mean, scale=args.scale,
                          masks=tuple(args.mask))
        return 0 if ok else 1
    src, dst = Path(args.actual), Path(args.reference)
    images = sorted(src.glob('*.png'))
    if not images or not (src / 'meta.json').exists():
        raise SystemExit(f'{src} is not a completed run')
    dst.mkdir(parents=True, exist_ok=True)
    meta = json.loads((src / 'meta.json').read_text())
    meta['accepted_from'] = str(src.resolve()); meta['accepted_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    if args.variant:
        groups = variant_groups(dst)
        for image in images:
            n = len(groups.get(image.name, []))
            shutil.copy2(image, dst / (image.name if not n else f'{image.stem}~{n + 1}.png'))
        history = json.loads((dst / 'meta.json').read_text()) if (dst / 'meta.json').exists() else {}
        history.setdefault('variants', []).append(meta)
        (dst / 'meta.json').write_text(json.dumps(history, indent=1))
        print(f'{len(images)} images added as variants in {dst}')
        return 0
    for old in dst.glob('*.png'): old.unlink()
    for image in images: shutil.copy2(image, dst / image.name)
    (dst / 'meta.json').write_text(json.dumps(meta, indent=1))
    print(f'{len(images)} reference images replaced in {dst}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
