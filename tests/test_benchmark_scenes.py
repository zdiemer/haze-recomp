"""Benchmark scene archives hold only checkpoint save state, never game assets."""
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from diagnostics import capture_scene, run_timedemo


class BenchmarkScenes(unittest.TestCase):
    def test_gameplay_marker(self):
        self.assertTrue(run_timedemo.gameplay_started('x\n[haze-img40-face] host face test running\n'))
        self.assertTrue(run_timedemo.gameplay_started('[haze-native-cursor-mode] enabled=1 qpc=5\n'))
        self.assertFalse(run_timedemo.gameplay_started('[haze-native-cursor-mode] enabled=0 qpc=5\n'))

    def test_archives_contain_only_save_state(self):
        scenes = run_timedemo.scenes()
        self.assertIn('later', scenes)
        for scene in scenes:
            with self.subTest(scene=scene), tarfile.open(run_timedemo.SCENES / f'{scene}.tar.xz') as archive:
                members = archive.getmembers()
                self.assertEqual(sorted(m.name for m in members),
                                 sorted(f'{run_timedemo.PROFILE}/{name}' for name in run_timedemo.STATE_FILES))
                for member in members:
                    self.assertTrue(member.isfile())
                    self.assertLessEqual(member.size, 1 << 20)
                    self.assertEqual(member.mtime, 0)
                self.assertIn(scene, run_timedemo.SCENE_NOTES)

    def test_unpacked_save_takes_icons_from_the_disc(self):
        with tempfile.TemporaryDirectory() as directory:
            disc = Path(directory) / 'disc'
            (disc / 'PS3_GAME').mkdir(parents=True)
            for name in run_timedemo.DISC_FILES:
                (disc / 'PS3_GAME' / name).write_bytes(name.encode())
            run_timedemo.unpack_scene('later', disc, Path(directory) / 'savedata')
            profile = Path(directory) / 'savedata' / run_timedemo.PROFILE
            self.assertEqual(sorted(p.name for p in profile.iterdir()),
                             sorted(run_timedemo.STATE_FILES + run_timedemo.DISC_FILES))
            self.assertEqual((profile / 'SND0.AT3').read_bytes(), b'SND0.AT3')

    def test_input_unbinds_sticks_and_skips_startup(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.ini'
            source.write_text('MoveX=leftx\nMoveY=lefty\nLookX=rightx\nLookY=righty\n'
                              'AutoSkipLogos=0\nAutoSkipAttract=0\n')
            text = run_timedemo.benchmark_input(source, True)
            self.assertNotIn('leftx', text); self.assertNotIn('righty', text)
            self.assertIn('AutoSkipLogos=1', text); self.assertIn('AutoSkipAttract=1', text)
            self.assertIn('AutoSkipLogos=0', run_timedemo.benchmark_input(source, False))
        text = run_timedemo.benchmark_input(ROOT / 'config' / 'input.ini', True)
        for axis in ('MoveX', 'MoveY', 'LookX', 'LookY'):
            self.assertIn(f'{axis}=None', text)

    def test_unknown_scene_is_rejected(self):
        with self.assertRaises(SystemExit):
            run_timedemo.parse_args(['stem', '--scene', '../later'])


class ChapterCapture(unittest.TestCase):
    def deck_save(self, directory):
        disc = Path(directory) / 'disc'
        (disc / 'PS3_GAME').mkdir(parents=True)
        for name in run_timedemo.DISC_FILES:
            (disc / 'PS3_GAME' / name).write_bytes(b'')
        run_timedemo.unpack_scene('deck', disc, Path(directory) / 'savedata')
        return Path(directory) / 'savedata' / run_timedemo.PROFILE

    def test_unlock_sets_every_chapter_on_every_difficulty(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = (self.deck_save(directory) / '_PROFILE.DAT').read_bytes()
        unlocked = capture_scene.unlock_chapters(profile)
        self.assertEqual(len(unlocked), len(profile))
        for difficulty in range(4):
            offset = capture_scene.PROGRESS + 8 * difficulty
            self.assertEqual(unlocked[offset:offset + 8], bytes.fromhex('00007fff0000000f'))
        changed = [i for i in range(len(profile)) if profile[i] != unlocked[i]]
        self.assertTrue(all(capture_scene.PROGRESS <= i < capture_scene.PROGRESS + 32 for i in changed))
        with self.assertRaises(ValueError):
            capture_scene.unlock_chapters(bytes(len(profile)))

    def test_packed_scene_matches_committed_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            save = self.deck_save(directory)
            target = Path(directory) / 'ch01.tar.xz'
            capture_scene.pack_scene(save, target)
            with tarfile.open(target) as packed, \
                    tarfile.open(run_timedemo.SCENES / 'deck.tar.xz') as committed:
                self.assertEqual([m.name for m in packed.getmembers()],
                                 [m.name for m in committed.getmembers()])
                for member in packed.getmembers():
                    self.assertEqual((member.mtime, member.mode, member.uid), (0, 0o644, 0))
                    self.assertEqual(packed.extractfile(member).read(),
                                     committed.extractfile(member.name).read())

    def test_setup_files_name_the_chapter(self):
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = (self.deck_save(directory) / 'CHCKPNTS.SAV').read_bytes()
        self.assertEqual(capture_scene.setup_files(checkpoint)[0], run_timedemo.CHAPTERS[0][1])

    def test_chapter_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            args = capture_scene.parse_args(['all', '--output', directory])
            self.assertEqual(args.chapters, [1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15])
            self.assertEqual(capture_scene.parse_args(['2', '8', '--output', directory]).chapters, [2, 8])
            (Path(directory) / 'ch02.tar.xz').write_bytes(b'')
            for argv in (['0'], ['16'], ['two'], ['7'], ['2']):
                with self.subTest(argv=argv), self.assertRaises(SystemExit):
                    capture_scene.parse_args([*argv, '--output', directory])
            self.assertTrue(capture_scene.parse_args(['2', '--force', '--output', directory]).force)


if __name__ == '__main__':
    unittest.main()
