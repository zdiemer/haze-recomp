"""Compare Haze's game clock with wall time at a frame cap, in real-time play.

  diagnose.py game-clock <stem> --scene later --cap 60 [--seconds 150] [--exe EXE] [--shared-root DIR]

Loads a benchmark checkpoint with timedemo-run on the real clock (the
frame-locked clock is disabled), uncapped, because menu presses are counted in
game polls. Once gameplay starts it writes the cap into the run's private
graphics.ini, presses F6 to apply it live (30 also restores the game's own
30 Hz wait), and samples from outside the process every 0.25 s: the frame
tick's accumulated game time (double at guest 0x1515318) and frame counter
(u32 at guest 0x12B9C18). Then it closes the game.

Report: achieved frames per second, and game time over wall time overall and
in 10-second windows. Spans where game time stops (death, pause, loading)
are reported and excluded. Systems driven by elapsed time keep the ratio at
1.0 at any rate; this does not detect systems that count frames.
Output: local/game-clock/<stem>.csv and <stem>.json.
"""
import argparse, csv, ctypes, json, shutil, struct, subprocess, sys, time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GAME_TIME, FRAME_COUNT, VM_SIZE = 0x1515318, 0x12B9C18, 0x100010000


def summarize(rows, settle=5.0):
    """rows: (wall_s, game_time, frames). Returns the report dict."""
    rows = [r for r in rows if r[0] >= settle]
    if len(rows) < 3:
        raise ValueError('too few samples')
    advanced = moving = frozen = 0.0
    for a, b in zip(rows, rows[1:]):
        if b[1] == a[1]:
            frozen += b[0] - a[0]
        else:
            advanced += b[1] - a[1]; moving += b[0] - a[0]
    windows, i = [], 0
    for i in range(len(rows)):
        j = next((k for k in range(i, len(rows)) if rows[k][0] - rows[i][0] >= 10), None)
        if j is None:
            break
        span = rows[i:j + 1]
        if all(x[1] != y[1] for x, y in zip(span, span[1:])):
            windows.append((span[-1][1] - span[0][1]) / (span[-1][0] - span[0][0]))
    wall = rows[-1][0] - rows[0][0]
    return {'wall_s': round(wall, 2), 'fps': round((rows[-1][2] - rows[0][2]) / wall, 2),
            'game_over_wall': round(advanced / moving, 4) if moving else None,
            'window_min': round(min(windows), 4) if windows else None,
            'window_max': round(max(windows), 4) if windows else None,
            'frozen_s': round(frozen, 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('stem'); parser.add_argument('--scene', default='later')
    parser.add_argument('--cap', type=int, required=True, help='frame limit; 0 is unlimited')
    parser.add_argument('--seconds', type=float, default=150)
    parser.add_argument('--exe', default=str(ROOT / 'build' / 'haze' / 'HazeRecomp.exe'))
    parser.add_argument('--shared-root')
    args = parser.parse_args()
    out = ROOT / 'local' / 'game-clock'; out.mkdir(parents=True, exist_ok=True)
    ini = out / f'{args.stem}.ini'
    shutil.copy(ROOT / 'config' / 'benchmarks' / 'timedemo.ini', ini)
    command = [sys.executable, str(ROOT / 'scripts' / 'diagnose.py'), 'timedemo-run', args.stem, '--scene', args.scene,
               '--exe', args.exe, '--attempts', '1', '--timeout', str(int(args.seconds) + 400),
               '--env', 'HAZE_BENCHMARK_CLOCK_US=', '--env', f'HAZE_GRAPHICS_CONFIG={ini}']
    if args.shared_root:
        command += ['--shared-root', args.shared_root]
    harness = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log = ROOT / 'local' / 'timedemo' / 'runs' / args.stem / 'boot.stderr.log'
    k32 = ctypes.WinDLL('kernel32', use_last_error=True); u32 = ctypes.WinDLL('user32', use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k32.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    k32.VirtualQueryEx.restype = ctypes.c_size_t

    def image(pid):
        h = k32.OpenProcess(0x1000, False, pid)
        if not h: return ''
        buf = ctypes.create_unicode_buffer(520); n = wintypes.DWORD(520)
        k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)); k32.CloseHandle(h)
        return buf.value

    def game():
        hits = []
        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(h, _):
            pid = wintypes.DWORD(); u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if u32.IsWindowVisible(h) and Path(image(pid.value)).resolve() == Path(args.exe).resolve():
                hits.append((h, pid.value))
            return True
        u32.EnumWindows(visit, 0)
        return hits[0] if hits else (None, None)

    try:
        deadline = time.time() + 600
        while not (log.exists() and any(m in log.read_text(errors='replace')
                                        for m in ('[haze-img40-face]', 'haze-native-cursor-mode] enabled=1'))):
            if time.time() > deadline or harness.poll() is not None:
                raise SystemExit('gameplay never started')
            time.sleep(1)
        time.sleep(3)
        hwnd, pid = game()
        if not pid:
            raise SystemExit('game window not found')
        lines = [f'frame_limit = {args.cap}' if l.startswith('frame_limit') else l for l in ini.read_text().splitlines()]
        ini.write_text('\n'.join(lines) + '\n')
        u32.PostMessageW(hwnd, 0x0100, 0x75, 1); u32.PostMessageW(hwnd, 0x0101, 0x75, 0xC0000001)  # F6
        time.sleep(2)
        proc = k32.OpenProcess(0x0410, False, pid)

        class MBI(ctypes.Structure):
            _fields_ = [('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p), ('AllocationProtect', wintypes.DWORD),
                        ('PartitionId', wintypes.WORD), ('RegionSize', ctypes.c_size_t), ('State', wintypes.DWORD),
                        ('Protect', wintypes.DWORD), ('Type', wintypes.DWORD)]
        sizes, address, mbi = {}, 0, MBI()
        while address < 1 << 47 and k32.VirtualQueryEx(proc, ctypes.c_void_p(address), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            if mbi.State != 0x10000 and mbi.AllocationBase:
                sizes[mbi.AllocationBase] = sizes.get(mbi.AllocationBase, 0) + mbi.RegionSize
            address = (mbi.BaseAddress or 0) + mbi.RegionSize
        base = next((b for b, s in sizes.items() if s == VM_SIZE), None)
        if base is None:
            raise SystemExit('guest memory reservation not found')

        def read(offset, size):
            buf, got = ctypes.create_string_buffer(size), ctypes.c_size_t()
            return buf.raw if k32.ReadProcessMemory(proc, ctypes.c_void_p(base + offset), buf, size, ctypes.byref(got)) else None
        rows, start = [], time.perf_counter()
        while time.perf_counter() - start < args.seconds:
            g, f = read(GAME_TIME, 8), read(FRAME_COUNT, 4)
            if g and f:
                rows.append((time.perf_counter() - start, struct.unpack('>d', g)[0], struct.unpack('>I', f)[0]))
            time.sleep(.25)
        u32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    finally:
        try:
            harness.wait(120)
        except subprocess.TimeoutExpired:
            harness.kill()
    with open(out / f'{args.stem}.csv', 'w', newline='') as f:
        w = csv.writer(f); w.writerow(['wall_s', 'game_time', 'frames']); w.writerows(rows)
    report = dict(summarize(rows), scene=args.scene, cap=args.cap, exe=args.exe)
    (out / f'{args.stem}.json').write_text(json.dumps(report, indent=1))
    print(json.dumps(report))


if __name__ == '__main__':
    sys.exit(main())
