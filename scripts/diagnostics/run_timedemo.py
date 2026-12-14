"""Run one frame-locked benchmark session on a committed benchmark scene.

Launches the game on a private copy of the scene's checkpoint save, loads it
from the main menu, runs the frame-scheduled camera sweep on the virtual
benchmark clock (docs/benchmark-clock.md), closes the game and keeps the
reports under local/timedemo/out/STEM-*. Compare runs with `diagnose.py
timedemo` or `diagnose.py timedemo-ab`.

Each scene archive in config/benchmarks/scenes holds only the checkpoint's
save state. The save's icons and sound come from the local disc, and the
first run of a scene records a shader cache under local/timedemo/cache so
measured runs do not compile shaders. Needs a prepared checkout and an
interactive desktop. The game starts without taking focus and its window is
kept behind other windows (input comes from the pad file); --foreground shows
it normally and --desktop runs it on a private desktop, out of sight.
"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT/'config'/'benchmarks'/'scenes'
PROFILE = 'BLUS30094PROFILEE0080007000'
STATE_FILES = ('PARAM.SFO', '_PROFILE.DAT', 'CHCKPNTS.SAV')
DISC_FILES = ('ICON0.PNG', 'ICON1.PAM', 'PIC1.PNG', 'SND0.AT3')
# Campaign chapters in Select Chapter order: menu title and the first setup
# file their start checkpoint names. `diagnose.py scene-capture` records chNN.
# Cidade de Deus writes no checkpoint until the player moves on, so it has
# no start scene.
CHAPTERS = (
    ('Mantel Landcarrier', 'landcarrier_start'),
    ('Selva Region', 'crashed_plane_complete'),
    ('Return to the Landcarrier', 'landcarrier_sp2'),
    ('Caridad Quarry', 'quarry_complete'),
    ('Caridad Smelting Plant', 'copperplant_complete'),
    ('Deserted Swamp', 'ravine_sp1_complete'),
    ('Cidade de Deus', None),
    ('Gambou South Beach', 'containership_approach_complete'),
    ('The Falcon', 'containership_complete'),
    ('Las Palmas Sudorosas', 'abandoned_resort_complete'),
    ('Cidade de Deus Defense', 'shantytown_rb_defence'),
    ('Boa Bridge', 'roadbridge_observatory_complete'),
    ('Dientes de Vaca', 'mountain_ascent_complete'),
    ('Mirador del Aguila', 'observatory_complete'),
    ('Landcarrier Assault', 'landcarrier_assault_complete'),
)
SCENE_NOTES = {
    'later': 'later combat, the default',
    'deck': 'the campaign\'s opening carrier deck',
    'mine': 'desert mine, vehicle start',
    **{f'ch{number:02}': f'start of chapter {number}, {title}'
       for number, (title, setup) in enumerate(CHAPTERS, 1) if setup},
}


class NavigationError(RuntimeError):
    """The wall-clock menu presses did not reach gameplay (occasional)."""


def scenes():
    return sorted(path.name[:-len('.tar.xz')] for path in SCENES.glob('*.tar.xz'))


def unpack_scene(scene, disc, target):
    """Write the scene's save into target/PROFILE with the disc's icons."""
    with tarfile.open(SCENES/f'{scene}.tar.xz') as archive:
        members = archive.getmembers()
        names = sorted(member.name for member in members)
        if names != sorted(f'{PROFILE}/{name}' for name in STATE_FILES) or not all(m.isfile() for m in members):
            raise ValueError(f'{scene}: unexpected scene archive contents {names}')
        profile = Path(target)/PROFILE
        profile.mkdir(parents=True)
        for member in members:
            (profile/Path(member.name).name).write_bytes(archive.extractfile(member).read())
    for name in DISC_FILES:
        shutil.copyfile(Path(disc)/'PS3_GAME'/name, profile/name)


def benchmark_input(source, autoskip):
    """Controller input with the sticks unbound; startup screens skip."""
    text = Path(source).read_text()
    if autoskip:
        text = text.replace('AutoSkipLogos=0', 'AutoSkipLogos=1').replace('AutoSkipAttract=0', 'AutoSkipAttract=1')
    for axis, stick in (('MoveX', 'leftx'), ('MoveY', 'lefty'), ('LookX', 'rightx'), ('LookY', 'righty')):
        text = text.replace(f'{axis}={stick}', f'{axis}=None')
    return text


def gameplay_started(log):
    """Whether image 40, the occlusion culler, has run its first face test.

    The host face test notes its first run; its translated fallback and older
    builds report the native cursor mode from inside the same scan.
    """
    return '[haze-img40-face] ' in log or '[haze-native-cursor-mode] enabled=1 ' in log


def press_start(text, pad, wait):
    """Press START on the title between skipped attract demos.

    The title restarts its idle attract demo every few seconds on the
    benchmark clock (menus run far faster than one virtual frame step per
    real frame), and the auto-skip stops each one. START during a restart
    only skips the demo, so press just after a stop and again if a new demo
    starts instead of the profile loading.
    """
    deadline = time.monotonic()+150
    while 'attract stop at' not in text():
        if time.monotonic() > deadline:
            raise NavigationError('attract demo never ran')
        wait(.2)
    for _ in range(8):
        stops, deadline = text().count('attract stop at'), time.monotonic()+10
        while text().count('attract stop at') == stops and time.monotonic() < deadline:
            wait(.1)
        wait(.8)
        starts = text().count('attract start at')
        pad('0x8', 1000); wait(6)
        if text().count('attract start at') == starts:
            return
    raise NavigationError('START kept landing on the attract demo')


def game_env(disc, firmware, private, input_config, pad_file):
    """A quiet, muted session on the private save, install and shader cache."""
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('HAZE_', 'RSX_', 'SPU_', 'GCM_', 'PS3_', 'PAD_', 'LD_FRAME_', 'CELLMARK_'))}
    env.update(PS3_VFS_ROOT=str(disc), PS3_DEV_FLASH=str(firmware), PS3_NET_ONLINE='1', YDKJ_NO_CRI_CTX='1',
               PS3_SAVEDATA_ROOT=str(private/'savedata'), PS3_HDD0_ROOT=str(private/'hdd0'),
               PS3_HLE_TRACE='0', PS3_HLE_UNRESOLVED='fail', PS3_VERBOSE='0', AUDIO_MUTE='1',
               HAZE_INPUT='controller', RSX_LIVE_DRAW='1', RSX_SHADER_CACHE_DIR=str(private/'shader-cache'),
               HAZE_INPUT_CONFIG=str(input_config),
               HAZE_GRAPHICS_CONFIG=str(ROOT/'config'/'benchmarks'/'timedemo.ini'),
               PAD_FILE=str(pad_file), PAD_NO_KEYBOARD='1')
    return env


def close_window(pid, desktop=None):
    """Post WM_CLOSE to the game's window so it writes its reports."""
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.EnumDesktopWindows.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.LPARAM]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        owner = wintypes.DWORD(); user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        title = ctypes.create_unicode_buffer(256); user32.GetWindowTextW(hwnd, title, 256)
        if owner.value == pid and title.value.startswith('Haze Recomp'):
            user32.PostMessageW(hwnd, 0x10, 0, 0)
        return True
    if desktop:
        user32.EnumDesktopWindows(desktop, visit, 0)
    else:
        user32.EnumWindows(visit, 0)


class PrivateDesktop:
    """A desktop of its own for the game, so its window never shows or takes focus.

    The desktop is never switched to: the game renders and runs, but nothing
    reaches the user's screen or input. subprocess cannot name a desktop, so
    this calls CreateProcessW directly."""

    def __init__(self, name):
        from ctypes import wintypes
        self.name = name
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
                                          wintypes.DWORD, ctypes.c_void_p]
        user32.CreateDesktopW.restype = wintypes.HANDLE
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        self.user32 = user32
        self.handle = user32.CreateDesktopW(name, None, None, 0, 0x10000000, None)  # GENERIC_ALL
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def launch(self, command, cwd, env, stdout_path, stderr_path):
        from ctypes import wintypes
        import msvcrt

        class StartupInfo(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('lpReserved', wintypes.LPWSTR), ('lpDesktop', wintypes.LPWSTR),
                        ('lpTitle', wintypes.LPWSTR), ('dwX', wintypes.DWORD), ('dwY', wintypes.DWORD),
                        ('dwXSize', wintypes.DWORD), ('dwYSize', wintypes.DWORD),
                        ('dwXCountChars', wintypes.DWORD), ('dwYCountChars', wintypes.DWORD),
                        ('dwFillAttribute', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
                        ('wShowWindow', wintypes.WORD), ('cbReserved2', wintypes.WORD),
                        ('lpReserved2', ctypes.c_void_p), ('hStdInput', wintypes.HANDLE),
                        ('hStdOutput', wintypes.HANDLE), ('hStdError', wintypes.HANDLE)]

        class ProcessInformation(ctypes.Structure):
            _fields_ = [('hProcess', wintypes.HANDLE), ('hThread', wintypes.HANDLE),
                        ('dwProcessId', wintypes.DWORD), ('dwThreadId', wintypes.DWORD)]

        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                            wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                                            ctypes.POINTER(StartupInfo), ctypes.POINTER(ProcessInformation)]
        files = [open(stdout_path, 'wb'), open(stderr_path, 'wb'), open(os.devnull, 'rb')]
        handles = [msvcrt.get_osfhandle(f.fileno()) for f in files]
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        startup = StartupInfo(cb=ctypes.sizeof(StartupInfo), lpDesktop=self.name, dwFlags=0x100,  # USESTDHANDLES
                              hStdOutput=handles[0], hStdError=handles[1], hStdInput=handles[2])
        info = ProcessInformation()
        block = ctypes.create_unicode_buffer(''.join(f'{k}={v}\0' for k, v in env.items()) + '\0')
        line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
        try:
            if not kernel32.CreateProcessW(None, line, None, None, True,
                                           0x08000000 | 0x00000400,  # CREATE_NO_WINDOW, UNICODE_ENVIRONMENT
                                           ctypes.cast(block, ctypes.c_void_p), str(cwd), ctypes.byref(startup),
                                           ctypes.byref(info)):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            for f in files:
                f.close()
        kernel32.CloseHandle(info.hThread)
        return DesktopProcess(info.hProcess, info.dwProcessId, info.dwThreadId)

    def hold_focus(self, stop, pid):
        """Keep a placeholder window in the foreground of the private desktop.

        Alone on its desktop the game window would be the foreground window,
        and the game treats a focused window differently (host controller and
        pointer input own the menus), unlike a run behind the user's windows.
        Only a game window is moved back: a window of any other process, or
        none, is left alone. Returns how often the game took the foreground."""
        from ctypes import wintypes
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                           wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.PeekMessageW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        user32.DispatchMessageW.argtypes = [ctypes.c_void_p]
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        if not user32.SetThreadDesktop(self.handle):
            raise ctypes.WinError(ctypes.get_last_error())
        # WS_POPUP | WS_VISIBLE, 1x1 pixel, on the private desktop only.
        placeholder = user32.CreateWindowExW(0, 'STATIC', 'haze-timedemo-focus', 0x90000000, 0, 0, 1, 1,
                                             None, None, None, None)
        current_thread = ctypes.windll.kernel32.GetCurrentThreadId()
        message, taken = ctypes.create_string_buffer(64), 0
        while not stop.wait(.1):
            while user32.PeekMessageW(message, None, 0, 0, 1):  # PM_REMOVE
                user32.DispatchMessageW(message)
            foreground = user32.GetForegroundWindow()
            if not foreground or foreground == placeholder:
                continue
            owner = wintypes.DWORD()
            thread = user32.GetWindowThreadProcessId(foreground, ctypes.byref(owner))
            if owner.value != pid or not thread:
                continue
            taken += 1
            user32.AttachThreadInput(current_thread, thread, True)
            user32.SetForegroundWindow(placeholder)
            user32.AttachThreadInput(current_thread, thread, False)
        user32.DestroyWindow(placeholder)
        return taken

    def close(self):
        if self.handle:
            self.user32.CloseDesktop(self.handle)
            self.handle = None


class DesktopProcess:
    """The parts of subprocess.Popen the runner uses, for a CreateProcessW child."""

    def __init__(self, handle, pid, tid):
        from ctypes import wintypes
        self.handle, self.pid, self.tid, self.returncode = handle, pid, tid, None
        self.kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        self.kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        self.kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]

    def wait(self, timeout=None):
        from ctypes import wintypes
        if self.returncode is None:
            if self.kernel32.WaitForSingleObject(self.handle, 0xFFFFFFFF if timeout is None else int(timeout*1000)):
                raise subprocess.TimeoutExpired('game', timeout)
            code = wintypes.DWORD(); self.kernel32.GetExitCodeProcess(self.handle, ctypes.byref(code))
            self.returncode = code.value
        return self.returncode

    def poll(self):
        try:
            return self.wait(0)
        except subprocess.TimeoutExpired:
            return None

    def kill(self):
        self.kernel32.TerminateProcess(self.handle, 1)


def keep_behind(pid, stop):
    """Keep the game's windows at the bottom of the z-order and out of focus.

    The game is a console program, so the launch's show-without-activating
    request does not reach its window, which activates when created. When a
    window of the game has the foreground, give it back to the window that
    had it before. Returns how often that was needed."""
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, wintypes.UINT]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    current_thread = ctypes.windll.kernel32.GetCurrentThreadId()
    bottom, no_move_size_activate, next_window = wintypes.HWND(1), 0x0013, 2
    focused = 0
    previous = user32.GetForegroundWindow()

    def owned(hwnd):
        owner = wintypes.DWORD(); user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        return owner.value == pid

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        # Already last: leave it alone, so the game's window procedure is not
        # sent position changes during the measurement.
        if owned(hwnd) and user32.IsWindowVisible(hwnd) and user32.GetWindow(hwnd, next_window):
            user32.SetWindowPos(hwnd, bottom, 0, 0, 0, 0, no_move_size_activate)
        return True
    while not stop.wait(.25):
        user32.EnumWindows(visit, 0)
        foreground = user32.GetForegroundWindow()
        if not foreground:
            continue
        if not owned(foreground):
            previous = foreground
        elif previous and user32.IsWindow(previous):
            # Sharing the game's input state lets this thread set the
            # foreground, which Windows otherwise refuses a background process.
            focused += 1
            thread = user32.GetWindowThreadProcessId(foreground, None)
            user32.AttachThreadInput(current_thread, thread, True)
            user32.SetForegroundWindow(previous)
            user32.AttachThreadInput(current_thread, thread, False)
    return focused


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('stem', help='output name; local/timedemo/out/STEM-* must not exist yet')
    parser.add_argument('--scene', default='later', help='scene archive name: ' + ', '.join(
        f'{name} ({SCENE_NOTES.get(name, "")})' for name in scenes()))
    parser.add_argument('--exe', type=Path, default=ROOT/'build'/'haze'/'HazeRecomp.exe')
    parser.add_argument('--shared-root', type=Path, default=ROOT,
                        help='prepared checkout with game/disc and local/tools/rpcs3/dev_flash')
    parser.add_argument('--clock-us', type=int, default=6944, help='virtual microseconds per frame')
    parser.add_argument('--settle', type=int, default=600, help='gameplay frames before the sweep')
    parser.add_argument('--sweep', type=int, default=1440, help='camera sweep frames')
    parser.add_argument('--cache', type=Path, help='shader cache seed (default: the scene\'s recorded cache)')
    parser.add_argument('--timeout', type=float, default=900)
    parser.add_argument('--job-trace', action='store_true', help='requires a -ProfileJobs build')
    parser.add_argument('--producer-profile', action='store_true')
    parser.add_argument('--sample', type=float, help='native-sample the producer for this many seconds from sweep start')
    parser.add_argument('--sample-all', action='store_true', help='sample every thread')
    parser.add_argument('--sample-renderer', action='store_true', help='sample the renderer window thread')
    parser.add_argument('--stack-depth', type=int, help='frames per sampled stack (default 24, or 16 with --sample-all; at most 64)')
    parser.add_argument('--keep-intro', action='store_true', help='do not auto-skip logos and attract')
    shown = parser.add_mutually_exclusive_group()
    shown.add_argument('--foreground', action='store_true',
                       help='show the game window normally instead of behind other windows')
    shown.add_argument('--desktop', action='store_true',
                       help='run the game on a private desktop: its window never appears or takes focus '
                            '(e.g. during a screen share). Frame times may differ from a visible window, '
                            'so compare such runs only with each other')
    parser.add_argument('--frames', action='store_true',
                        help='dump a frame before each menu press into local/timedemo/out/STEM-frames')
    parser.add_argument('--attempts', type=int, default=2, help='sessions to try when menu navigation misses')
    parser.add_argument('--env', action='append', default=[], metavar='KEY=VALUE',
                        help='extra environment for a diagnostic build (repeatable)')
    args = parser.parse_args(argv)
    if args.scene not in scenes():
        parser.error(f'unknown scene {args.scene}; choose from {", ".join(scenes())}')
    return args


def run(args):
    out = ROOT/'local'/'timedemo'/'out'; out.mkdir(parents=True, exist_ok=True)
    prefix = out/args.stem
    private = ROOT/'local'/'timedemo'/'private'/args.stem
    workdir = ROOT/'local'/'timedemo'/'runs'/args.stem
    if private.exists() or workdir.exists() or Path(f'{prefix}-meta.json').exists():
        raise SystemExit(f'stem {args.stem} already used')
    assets = args.shared_root.resolve()
    disc = assets/'game'/'disc'
    firmware = os.environ.get('PS3_DEV_FLASH') or str(assets/'local'/'tools'/'rpcs3'/'dev_flash')
    exe = args.exe.resolve()
    if not exe.exists() or not (disc/'PS3_GAME'/'USRDIR'/'EBOOT.ELF').exists():
        raise SystemExit('Needs a built game and a prepared checkout (see README.md).')
    cache_seed = args.cache or ROOT/'local'/'timedemo'/'cache'/args.scene
    warming = args.cache is None and not cache_seed.exists()
    if warming:
        print(f'no recorded shader cache for {args.scene}; this run records one and is not a measurement', flush=True)

    private.mkdir(parents=True); workdir.mkdir(parents=True)
    unpack_scene(args.scene, disc, private/'savedata')
    if warming:
        (private/'shader-cache').mkdir()
    else:
        shutil.copytree(cache_seed, private/'shader-cache')
    # The game writes its installed data; each run starts from the disc copy.
    shutil.copytree(disc/'game', private/'hdd0'/'game')  # /dev_hdd0/game/<title>
    Path(f'{prefix}-input.ini').write_text(benchmark_input(ROOT/'config'/'input.ini', not args.keep_intro))
    timeline = Path(f'{prefix}-timeline.csv')
    env = game_env(disc, firmware, private, f'{prefix}-input.ini', f'{prefix}-pad.txt')
    env.update(RSX_PRESENT_CSV=f'{prefix}-presents.csv',
               HAZE_BENCHMARK_CAMERA_FILE=f'{prefix}-camera.txt', RSX_FRAME_FINGERPRINT_CSV=f'{prefix}-fingerprint.csv',
               HAZE_BENCHMARK_CLOCK_US=str(args.clock_us),
               HAZE_BENCHMARK_TIMELINE=f'{args.settle},{args.sweep},{timeline}')
    for item in args.env:
        key, separator, value = item.partition('=')
        if not separator or not key:
            raise SystemExit(f'--env expects KEY=VALUE, got {item!r}')
        env[key] = value
    if args.producer_profile:
        env['HAZE_PRODUCER_PROFILE_CSV'] = f'{prefix}-producer.csv'
    if args.frames:
        Path(f'{prefix}-frames').mkdir()
        env.update(LD_FRAME_DUMP=f'{prefix}-frames', LD_FRAME_DUMP_EVERY='1000000000',
                   LD_FRAME_DUMP_TRIGGER=str(workdir/'frame.trigger'))
    if args.job_trace:
        env.update(HAZE_JOB_TRACE_CSV=f'{prefix}-jobs.csv', HAZE_JOB_PROFILE_CSV=f'{prefix}-job-profile.csv')
    Path(env['PAD_FILE']).write_text('0 0\n'); Path(env['HAZE_BENCHMARK_CAMERA_FILE']).write_text('0\n')
    Path(f'{prefix}-meta.json').write_text(json.dumps(dict(
        stem=args.stem, scene=args.scene, exe=str(exe), clock_us=args.clock_us, settle=args.settle,
        sweep=args.sweep, cache='recording' if warming else str(cache_seed), started=time.time()), indent=2))

    presses = []

    def qpc():
        value = ctypes.c_longlong(); ctypes.windll.kernel32.QueryPerformanceCounter(ctypes.byref(value))
        return value.value

    def pad(value, polls=100):
        if args.frames:
            (workdir/'frame.trigger').write_text(value); time.sleep(.5)
        presses.append((qpc(), value, polls))
        Path(env['PAD_FILE']).write_text(f'{value} {polls}\n'); time.sleep(.25)

    log, stdout = workdir/'boot.stderr.log', workdir/'boot.stdout.log'
    # The producer is the process's initial thread; keep its id for sampling.
    import _winapi
    create_process = _winapi.CreateProcess; initial = {}

    def remember_initial_thread(*values, **keywords):
        created = create_process(*values, **keywords); initial['tid'] = created[3]; return created
    _winapi.CreateProcess = remember_initial_thread
    startup = subprocess.STARTUPINFO()
    if not args.foreground:
        # The game's first window shows with this instead of activating.
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 4  # SW_SHOWNOACTIVATE
    command = [str(exe), str(disc/'PS3_GAME'/'USRDIR'/'EBOOT.ELF')]
    desktop = None
    try:
        if args.desktop:
            desktop = PrivateDesktop(f'haze-timedemo-{os.getpid()}')
            child = desktop.launch(command, workdir, env, stdout, log)
            initial['tid'] = child.tid
        else:
            child = subprocess.Popen(command, cwd=workdir, env=env, stdout=stdout.open('wb'), stderr=log.open('wb'),
                                     creationflags=subprocess.CREATE_NO_WINDOW, startupinfo=startup)
    finally:
        _winapi.CreateProcess = create_process
    print('pid', child.pid, flush=True)
    behind, stop_behind, focused = None, threading.Event(), []
    if desktop:
        behind = threading.Thread(target=lambda: focused.append(desktop.hold_focus(stop_behind, child.pid)), daemon=True)
        behind.start()
    elif not args.foreground:
        behind = threading.Thread(target=lambda: focused.append(keep_behind(child.pid, stop_behind)), daemon=True)
        behind.start()
    sampler = None
    status = 'incomplete'
    try:
        def text():
            return log.read_text(errors='replace')

        def wait(seconds):
            end = time.monotonic()+seconds
            while time.monotonic() < end:
                if child.poll() is not None:
                    raise RuntimeError(f'game exited {child.returncode}')
                time.sleep(.1)

        # Menu navigation is wall-clock driven. Then: Single Player, Continue
        # Campaign, confirm the load.
        saves = text().count('name="savedata"')
        press_start(text, pad, wait)
        # START reads the profile on two save-data threads; the main menu
        # follows. Its load time varies, so wait for it rather than a fixed time.
        loaded, deadline = time.monotonic(), time.monotonic()+120
        while text().count('name="savedata"') < saves+2:
            if time.monotonic() > deadline:
                raise NavigationError('the profile never loaded')
            wait(.2)
        print(f'profile loaded {time.monotonic()-loaded:.1f} s after START', flush=True)
        wait(8)
        for _ in range(3):
            pad('0x4000', 1000); wait(4)
        # The "Continue from last saved game?" dialog defaults to Cancel; UP
        # selects OK. A press of a few polls is often dropped; 300 moves once.
        wait(3)
        pad('0x10', 300); wait(1.5); pad('0x4000'); wait(.5)
        # Continue Campaign reads the checkpoint on a third save-data thread.
        # A lost UP confirms Cancel and closes the dialog; a lost X leaves it
        # open on OK. Either way X, UP, X recovers (UP from OK is not needed
        # because the first X then confirms).
        for retry in range(4):
            deadline = time.monotonic()+(30 if retry == 3 else 12)
            while text().count('name="savedata"') < saves+3 and time.monotonic() < deadline:
                wait(.2)
            if text().count('name="savedata"') >= saves+3:
                break
            if retry == 3:
                raise NavigationError('Continue Campaign did not load the checkpoint')
            print('the checkpoint did not load; confirming Continue Campaign again', flush=True)
            pad('0x4000', 1000); wait(3); pad('0x10', 300); wait(1.5); pad('0x4000'); wait(.5)
        Path(f'{prefix}-presses.json').write_text(json.dumps(presses))
        deadline = time.monotonic()+240
        while not gameplay_started(text()):
            if time.monotonic() > deadline:
                if args.frames:
                    (workdir/'frame.trigger').write_text('end'); wait(3)
                raise NavigationError('No initial gameplay camera')
            wait(.2)
        sys.path.insert(0, str(ROOT/'scripts'/'diagnostics'))
        from detach_pad_file import detach
        detach(Path(env['PAD_FILE']), stdout, 30)
        print('gameplay reached; waiting for the timeline', flush=True)
        if args.sample:
            # scripts/build_profiler.ps1 builds the stack walker in a checkout's local/.
            stack_library = next((path for path in (ROOT/'local'/'native_stackwalk.dll',
                                                    assets/'local'/'native_stackwalk.dll') if path.exists()),
                                 ROOT/'local'/'native_stackwalk.dll')
            while '[benchmark-camera-mode] token=1 ' not in text():
                if Path(f'{timeline}.done').exists():
                    raise RuntimeError('the sweep finished before its start line reached the log')
                if time.monotonic() > deadline+args.timeout:
                    raise RuntimeError('sweep never started')
                wait(.2)
            sampler = subprocess.Popen(
                [sys.executable, str(ROOT/'scripts'/'diagnose.py'), 'native-cpu', str(child.pid), str(args.sample),
                 *(['--skip-idle'] if args.sample_all else ['--window-thread'] if args.sample_renderer else
                   ['--tid', str(initial['tid'])]),
                 '--scan-every', '1' if args.sample_all else '1000', '--stack-depth', str(args.stack_depth or (16 if args.sample_all else 24)),
                 # All-thread rounds suspend dozens of threads; unwinding each
                 # one every round would cut the round rate several-fold.
                 '--stack-every', '10' if args.sample_all else '1',
                 '--interval-ms', '2' if args.sample_all else '7', '--stack-limit', '2000', '--raw-limit', '400',
                 '--symbol-path', str(exe.parent), '--stack-library', str(stack_library)],
                stdout=Path(f'{prefix}-samples.json').open('wb'), stderr=Path(f'{prefix}-sampler.err').open('wb'),
                creationflags=subprocess.CREATE_NO_WINDOW)
        done = Path(f'{timeline}.done'); deadline = time.monotonic()+args.timeout
        while not done.exists():
            if time.monotonic() > deadline:
                raise RuntimeError('timeline did not finish')
            wait(.5)
        status = 'complete'
    finally:
        if behind:
            stop_behind.set(); behind.join(5)
            if focused and focused[0]:
                print(f'gave focus back from the game {focused[0]} times', flush=True)
        if sampler:
            try:
                sampler.wait(120)
            except subprocess.TimeoutExpired:
                sampler.kill()
        if child.poll() is None:
            close_window(child.pid, desktop.handle if desktop else None)
            try:
                child.wait(30)
            except subprocess.TimeoutExpired:
                child.kill(); child.wait(10)
        if desktop:
            desktop.close()
        for name in ('boot.stderr.log', 'boot.stdout.log'):
            if (workdir/name).exists():
                shutil.copy2(workdir/name, f'{prefix}-{name}')
        if warming and status == 'complete':
            cache_seed.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(private/'shader-cache', cache_seed)
            print(f'recorded shader cache {cache_seed}', flush=True)
        base = (ROOT/'local'/'timedemo').resolve()
        for folder in (private, workdir):
            target = folder.resolve()
            if not target.is_relative_to(base) or folder.is_symlink():
                raise RuntimeError(f'refusing to delete {target}')
            shutil.rmtree(target)
        print('status', status, flush=True)
    return status


def main(argv=None):
    args = parse_args(argv)
    out = ROOT/'local'/'timedemo'/'out'
    for attempt in range(1, args.attempts+1):
        before = set(out.iterdir()) if out.exists() else set()
        try:
            return 0 if run(args) == 'complete' else 1
        except NavigationError as error:
            if attempt == args.attempts:
                raise
            print(f'{error}; retrying ({attempt}/{args.attempts})', flush=True)
            # Only this attempt's reports; other stems may share the prefix.
            for path in set(out.iterdir()) - before:
                if path.name.startswith(f'{args.stem}-'):
                    path.unlink()


if __name__ == '__main__':
    sys.exit(main())
