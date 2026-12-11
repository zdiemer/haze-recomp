"""Record benchmark scenes at campaign chapter starts.

Starts the game on a private copy of the deck scene's save with every chapter
unlocked in its profile, picks the chapter from Single Player Campaign >
Select Chapter, waits for gameplay and packs the checkpoint the game wrote
into config/benchmarks/scenes/chNN.tar.xz (see docs/benchmark-clock.md).
`diagnose.py timedemo-run --scene chNN` then loads it with Continue Campaign.
Needs a prepared checkout and an interactive desktop; the game window must
keep focus.
"""
import argparse
import io
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time

from diagnostics import run_timedemo as timedemo
from diagnostics.run_timedemo import CHAPTERS, PROFILE, ROOT, SCENES, NavigationError, gameplay_started

DIFFICULTIES = ('easy', 'normal', 'hard')
# Profile progress: per difficulty a completed-chapter mask and the number of
# chapters reached (UnlockChapter, guest 0016D998). Extra Hard stays locked.
PROGRESS = 0x75
INPUT_MAPPER = b'\0\0\0\x1cplayerInputMapper_consolePS3'


def unlock_chapters(profile):
    """Return the profile with every chapter unlocked on every difficulty."""
    if profile[0x36:0x56] != INPUT_MAPPER:
        raise ValueError('unexpected profile layout')
    unlocked = bytearray(profile)
    for difficulty in range(4):
        struct.pack_into('>II', unlocked, PROGRESS+8*difficulty, (1 << len(CHAPTERS))-1, len(CHAPTERS))
    return bytes(unlocked)


def pack_scene(profile, target):
    """Write the save's state files as a scene archive (mtime 0, sorted as committed)."""
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as staging:
        with tarfile.open(fileobj=staging, mode='w:xz', format=tarfile.PAX_FORMAT) as archive:
            for name in timedemo.STATE_FILES:
                data = (Path(profile)/name).read_bytes()
                member = tarfile.TarInfo(f'{PROFILE}/{name}')
                member.size, member.mode, member.mtime = len(data), 0o644, 0
                archive.addfile(member, io.BytesIO(data))
    os.replace(staging.name, target)


def setup_files(checkpoint):
    """Setup files named in a checkpoint save, in order."""
    names, start = [], 0
    while (start := checkpoint.find(b'data/g5/setup/', start)) != -1:
        end = checkpoint.find(b'.res', start)
        if end == -1:
            break
        names.append(checkpoint[start+len(b'data/g5/setup/'):end].decode(errors='replace'))
        start = end
    return list(dict.fromkeys(names))


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('chapters', nargs='+', help='chapter numbers, or all: ' + ', '.join(
        f'{number} {title}' for number, (title, setup) in enumerate(CHAPTERS, 1) if setup))
    parser.add_argument('--difficulty', choices=DIFFICULTIES, default='normal')
    parser.add_argument('--exe', type=Path, default=ROOT/'build'/'haze'/'HazeRecomp.exe')
    parser.add_argument('--shared-root', type=Path, default=ROOT,
                        help='prepared checkout with game/disc and local/tools/rpcs3/dev_flash')
    parser.add_argument('--output', type=Path, default=SCENES, help='directory for chNN.tar.xz')
    parser.add_argument('--force', action='store_true', help='replace existing scene archives')
    parser.add_argument('--frames', action='store_true',
                        help='keep a frame dump after each menu step in local/timedemo/out/capture-chNN-frames')
    parser.add_argument('--attempts', type=int, default=2, help='sessions to try when menu navigation misses')
    parser.add_argument('--save-timeout', type=float, default=300,
                        help='seconds to wait for gameplay and the start checkpoint after choosing the difficulty')
    args = parser.parse_args(argv)
    if args.chapters == ['all']:
        args.chapters = [number for number, (_, setup) in enumerate(CHAPTERS, 1) if setup]
    else:
        try:
            args.chapters = [int(chapter) for chapter in args.chapters]
        except ValueError:
            parser.error('chapters are numbers or all')
        if not all(1 <= chapter <= len(CHAPTERS) for chapter in args.chapters):
            parser.error(f'chapters run from 1 to {len(CHAPTERS)}')
        for chapter in args.chapters:
            if not CHAPTERS[chapter-1][1]:
                parser.error(f'chapter {chapter} ({CHAPTERS[chapter-1][0]}) saves no checkpoint at its start')
    for chapter in args.chapters:
        if (args.output/f'ch{chapter:02}.tar.xz').exists() and not args.force:
            parser.error(f'ch{chapter:02}.tar.xz exists; pass --force to replace it')
    return args


def capture(args, chapter):
    name = f'ch{chapter:02}'
    base = (ROOT/'local'/'timedemo').resolve()
    private, out = base/'private'/f'capture-{name}', base/'out'
    frames = out/f'capture-{name}-frames'
    if private.exists():
        raise SystemExit(f'{private} exists; remove it after checking it is not in use')
    assets = args.shared_root.resolve()
    disc = assets/'game'/'disc'
    firmware = os.environ.get('PS3_DEV_FLASH') or assets/'local'/'tools'/'rpcs3'/'dev_flash'
    exe = args.exe.resolve()
    if not exe.exists() or not (disc/'PS3_GAME'/'USRDIR'/'EBOOT.ELF').exists():
        raise SystemExit('Needs a built game and a prepared checkout (see README.md).')

    private.mkdir(parents=True); out.mkdir(parents=True, exist_ok=True)
    timedemo.unpack_scene('deck', disc, private/'savedata')
    save = private/'savedata'/PROFILE
    (save/'_PROFILE.DAT').write_bytes(unlock_chapters((save/'_PROFILE.DAT').read_bytes()))
    # The deck checkpoint stays on disk until the chapter's own is written;
    # a zero mtime marks it so the capture can wait for that write.
    os.utime(save/'CHCKPNTS.SAV', (0, 0))
    (private/'shader-cache').mkdir()
    shutil.copytree(disc/'game', private/'hdd0'/'game')  # /dev_hdd0/game/<title>
    (private/'input.ini').write_text(timedemo.benchmark_input(ROOT/'config'/'input.ini', True))
    env = timedemo.game_env(disc, firmware, private, private/'input.ini', private/'pad.txt')
    if args.frames:
        frames.mkdir(exist_ok=True)
        env.update(LD_FRAME_DUMP=str(frames), LD_FRAME_DUMP_EVERY='1000000000',
                   LD_FRAME_DUMP_TRIGGER=str(private/'frame.trigger'))
    (private/'pad.txt').write_text('0 0\n')
    log = private/'boot.stderr.log'
    child = subprocess.Popen([str(exe), str(disc/'PS3_GAME'/'USRDIR'/'EBOOT.ELF')], cwd=private, env=env,
                             stdout=(private/'boot.stdout.log').open('wb'), stderr=log.open('wb'),
                             creationflags=subprocess.CREATE_NO_WINDOW)
    print(name, CHAPTERS[chapter-1][0], 'pid', child.pid, flush=True)
    status = 'incomplete'
    try:
        def wait(seconds):
            end = time.monotonic()+seconds
            while time.monotonic() < end:
                if child.poll() is not None:
                    raise RuntimeError(f'game exited {child.returncode}')
                time.sleep(.1)

        def step(value, polls, seconds, label):
            # Direction holds stay short: menus auto-repeat a long hold.
            (private/'pad.txt').write_text(f'{value} {polls}\n'); wait(seconds)
            if args.frames:
                (private/'frame.trigger').write_text(label)

        def press(seconds, label):
            step('0x4000', 1000, seconds, label)

        def move(button, count):
            for _ in range(count):
                step(button, 100, 1, 'move')

        deadline = time.monotonic()+150
        while 'attract stop at' not in log.read_text(errors='replace'):
            if time.monotonic() > deadline:
                raise NavigationError('attract demo never ran')
            wait(.2)
        # START loads the profile; then Campaign, Single Player Campaign,
        # Select Chapter, the chapter, OK to overwriting the autosave (the
        # dialog defaults to Cancel) and the difficulty (default Normal).
        wait(5); step('0x8', 1000, 30, 'main')
        press(4, 'campaign'); press(4, 'single-player')
        move('0x40', 2); press(4, 'chapters')
        move('0x40', chapter-1); press(2, 'confirm')
        move('0x10', 1); press(4, 'difficulty')
        difficulty = DIFFICULTIES.index(args.difficulty)-1
        move('0x10' if difficulty < 0 else '0x40', abs(difficulty)); press(1, 'loading')
        # Some chapters save their start checkpoint while loading, others
        # only once their intro has played.
        deadline = time.monotonic()+args.save_timeout
        while (not gameplay_started(log.read_text(errors='replace')) or
               (save/'CHCKPNTS.SAV').stat().st_mtime == 0):
            if time.monotonic() > deadline:
                raise NavigationError('no gameplay and checkpoint save after choosing the chapter')
            wait(.5)
        wait(5)
        status = 'complete'
    finally:
        if child.poll() is None:
            timedemo.close_window(child.pid)
            try:
                child.wait(30)
            except subprocess.TimeoutExpired:
                child.kill(); child.wait(10)
        try:
            if status == 'complete':
                checkpoint = (save/'CHCKPNTS.SAV').read_bytes()
                files = setup_files(checkpoint)
                expected = CHAPTERS[chapter-1][1]
                print(name, 'checkpoint setup files:', ', '.join(files), flush=True)
                if (save/'CHCKPNTS.SAV').stat().st_mtime == 0 or files[:1] != [expected]:
                    status = 'wrong checkpoint'
                    raise NavigationError(f'{name}: the checkpoint is not a {expected} start')
                pack_scene(save, args.output/f'{name}.tar.xz')
                print('wrote', args.output/f'{name}.tar.xz', flush=True)
        finally:
            if status != 'complete' and log.exists():
                shutil.copy2(log, out/f'capture-{name}-boot.stderr.log')
            if status == 'wrong checkpoint':
                pack_scene(save, out/f'capture-{name}-rejected.tar.xz')
            target = private.resolve()
            if not target.is_relative_to(base) or private.is_symlink():
                raise RuntimeError(f'refusing to delete {target}')
            shutil.rmtree(target)


def main(argv=None):
    args = parse_args(argv)
    failed = []
    for chapter in args.chapters:
        for attempt in range(1, args.attempts+1):
            try:
                capture(args, chapter)
                break
            except NavigationError as error:
                print(f'{error}; attempt {attempt}/{args.attempts}', flush=True)
        else:
            failed.append(chapter)
    if failed:
        print('failed chapters:', ' '.join(map(str, failed)))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
