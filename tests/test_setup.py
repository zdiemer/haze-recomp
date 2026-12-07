"""Exercise the shipped PowerShell validators and helper exit/timeout handling."""
from pathlib import Path
import os
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def sfo(values):
    keys = bytearray()
    data = bytearray()
    entries = bytearray()
    for key, value in values.items():
        raw = value.encode() + b'\0'
        entries += struct.pack('<HHIII', len(keys), 0x0204, len(raw), len(raw), len(data))
        keys += key.encode() + b'\0'
        data += raw
    start = 20 + len(entries)
    return struct.pack('<5I', 0x46535000, 0x101, start, start + len(keys), len(values)) + entries + keys + data


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='haze setup ')
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)

    def run_ps(self, source):
        script = self.path / 'test.ps1'
        common = str(ROOT / 'scripts/setup-common.ps1').replace("'", "''")
        script.write_text(f"$ErrorActionPreference='Stop'\n. '{common}'\n" + source)
        return subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script)],
                              cwd=self.path, capture_output=True, text=True, timeout=30)

    def test_valid_metadata(self):
        (self.path / 'PARAM.SFO').write_bytes(sfo({'TITLE_ID': 'BLUS30094', 'VERSION': '01.02', 'APP_VER': '01.00'}))
        result = self.run_ps("$s=Read-HazeSfo 'PARAM.SFO'; if ($s.TITLE_ID -ne 'BLUS30094') { throw 'wrong metadata' }")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_malformed_and_wrong_region(self):
        for content in (b'encrypted', sfo({'TITLE_ID': 'BLES00000', 'VERSION': '01.02', 'APP_VER': '01.00'}),
                        struct.pack('<5I', 0x46535000, 0, 0xffffffff, 0xffffffff, 0xffffffff)):
            target = self.path / 'PS3_GAME/PARAM.SFO'
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(content)
            result = self.run_ps("Assert-HazeDisc '.'")
            self.assertNotEqual(result.returncode, 0)
            self.assertRegex(result.stderr, 'Unreadable|Unsupported disc|Truncated')

    def test_resigned_eboot_reaches_decryption(self):
        # A re-signed EBOOT.BIN on the supported disc passes the disc check;
        # the decrypted ELF hash decides (#189).
        (self.path / 'PS3_GAME/USRDIR').mkdir(parents=True)
        (self.path / 'PS3_GAME/PARAM.SFO').write_bytes(sfo({'TITLE_ID': 'BLUS30094', 'VERSION': '01.02', 'APP_VER': '01.00'}))
        (self.path / 'PS3_GAME/USRDIR/EBOOT.BIN').write_bytes(b'SCE\0re-signed fixture')
        result = self.run_ps("Assert-HazeDisc '.'; if (Test-HazeOriginalEboot '.') { throw 'fixture matched' }")
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.path / 'PS3_GAME/USRDIR/EBOOT.BIN').unlink()
        result = self.run_ps("Assert-HazeDisc '.'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no PS3_GAME/USRDIR/EBOOT.BIN', result.stderr)

    def test_bad_elf(self):
        (self.path / 'bad.elf').write_bytes(b'\x7fELF' + bytes(128))
        result = self.run_ps("Assert-HazeElf 'bad.elf'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not the supported one', result.stderr)
        result = self.run_ps("Assert-HazeElf 'missing.elf'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('could not decrypt', result.stderr)

    def attempts(self, data, count):
        names = [f'setup-{i:032x}' for i in range(1, count + 1)]
        for name in names:
            (data / name / 'disc').mkdir(parents=True)
            (data / name / 'disc/payload.bin').write_bytes(b'x' * 1024)
        return names

    def test_attempt_cleanup_keeps_configured_and_unrelated(self):
        data = self.path / 'data'
        names = self.attempts(data, 3)
        (data / 'setup-notanattempt').mkdir()
        outside = self.path / 'outside'
        outside.mkdir()
        (outside / 'keep.txt').write_text('outside')
        link = data / f'setup-{0xabc:032x}'
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(outside)], check=True, capture_output=True)
        config = self.path / 'launcher.ini'
        config.write_text(f'[Launcher]\nDiscDirectory={data / names[1] / "disc"}\nFirmware=x\n')
        result = self.run_ps(f"$keep = Get-HazeConfiguredAttempt '{config}' '{data}'\n"
                             f"if ($keep -ne '{data / names[1]}') {{ throw \"configured attempt: $keep\" }}\n"
                             f"$n = Remove-HazeSetupAttempts '{data}' @($keep); if ($n -ne 2) {{ throw \"removed $n\" }}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in data.iterdir()), sorted([names[1], 'setup-notanattempt', link.name]))
        self.assertEqual((outside / 'keep.txt').read_text(), 'outside')

    def test_attempt_cleanup_with_short_and_long_paths(self):
        # The configured disc may be spelled with 8.3 names while the data
        # folder is spelled in full, or the reverse (GitHub's runner temp path).
        import ctypes
        data = self.path / 'data folder'
        names = self.attempts(data, 2)
        buffer = ctypes.create_unicode_buffer(32768)
        if not ctypes.windll.kernel32.GetShortPathNameW(str(data), buffer, 32768) or buffer.value == str(data):
            self.skipTest('8.3 names are disabled on this volume')
        short = buffer.value
        ctypes.windll.kernel32.GetLongPathNameW(str(data), buffer, 32768)
        long = buffer.value
        for configured, given in ((short, long), (long, short)):
            config = self.path / 'launcher.ini'
            config.write_text(f'[Launcher]\nDiscDirectory={configured}\\{names[0]}\\disc\n')
            result = self.run_ps(f"Remove-HazeSetupAttempts '{given}' @(Get-HazeConfiguredAttempt '{config}' '{given}') | Out-Null")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((data / names[0] / 'disc/payload.bin').exists(), (configured, given))

    def test_failed_setup_reports_reason_and_removes_its_files(self):
        install = self.path / '[Games] install'
        data = install / 'local/user-data'
        names = self.attempts(data, 2)
        (install / 'launcher.ini').write_text(f'[Launcher]\nDiscDirectory={data / names[0] / "disc"}\n')
        (self.path / 'game.iso').write_bytes(b'iso fixture')
        (self.path / 'bad.pup').write_bytes(b'NOTAPUP!' + bytes(32))
        local = self.path / 'local app data'
        logs = self.path / 'logs'
        error = logs / 'setup-error.txt'
        logs.mkdir()
        result = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ROOT / 'scripts/setup.ps1'),
                                 '-Iso', str(self.path / 'game.iso'), '-Firmware', str(self.path / 'bad.pup'),
                                 '-InstallDirectory', str(install), '-NoGui', '-LogDirectory', str(logs), '-ErrorFile', str(error)],
                                capture_output=True, text=True, timeout=60, env=dict(os.environ, LOCALAPPDATA=str(local)))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('Invalid firmware', error.read_text())
        # The stale failed attempt and this attempt are gone; the configured one stays.
        self.assertEqual([p.name for p in data.iterdir()], [names[0]])
        self.assertIn('Removed 1 incomplete earlier setup attempt', result.stdout)
        # RPCS3's work folder is removed on failure too.
        self.assertEqual(list((local / 'Haze Recomp/work').iterdir()), [])

    def test_download_hash_checked_before_promotion(self):
        import hashlib
        # Brackets in the destination are literal (Invoke-WebRequest -OutFile
        # treated them as wildcards and failed, #232).
        folder = self.path / '[Games] dl'
        folder.mkdir()
        source = (self.path / 'source.bin')
        source.write_bytes(b'fixture')
        url = source.as_uri()
        good = hashlib.sha256(b'fixture').hexdigest()
        result = self.run_ps(f"Receive-HazeDownload '{url}' '{good}' '{folder / 'tool.7z'}'")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((folder / 'tool.7z').read_bytes(), b'fixture')
        (folder / 'tool.7z').unlink()
        result = self.run_ps(f"Receive-HazeDownload '{url}' '{'0' * 64}' '{folder / 'tool.7z'}'")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((folder / 'tool.7z').exists())

    def test_helper_exit_and_timeout(self):
        # The working directory and logs sit under brackets, which
        # Start-Process -WorkingDirectory/-RedirectStandardOutput rejected (#232).
        folder = self.path / '[Games] helper'
        folder.mkdir()
        for body, timeout, expected in [("'hello'; exit 0", 10, 0), ('exit 7', 10, 1), ('Start-Sleep 20', 1, 1)]:
            (folder / 'child.ps1').write_text(body)
            result = self.run_ps(f"$d = '{folder}'; Invoke-HazeHelper (Get-Process -Id $PID).Path @('-NoProfile','-ExecutionPolicy','Bypass','-File',\"$d/child.ps1\") $d \"$d/helper\" {timeout}")
            self.assertEqual(result.returncode, expected, result.stderr)
            if expected == 0:
                self.assertEqual((folder / 'helper.stdout.log').read_text().strip(), 'hello')
                self.assertEqual((folder / 'helper.exit-code.txt').read_text(), '0')

    def test_already_decrypted_eboot_is_used_directly(self):
        usrdir = self.path / 'PS3_GAME/USRDIR'
        usrdir.mkdir(parents=True)
        (usrdir / 'EBOOT.BIN').write_bytes(b'\x7fELF' + bytes(60))
        result = self.run_ps("if (-not (Copy-HazeDecryptedEboot '.')) { throw 'not copied' }; Get-HazeEbootSummary '.'")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((usrdir / 'EBOOT.ELF').read_bytes(), b'\x7fELF' + bytes(60))
        self.assertIn('EBOOT.BIN: 64 bytes, SHA-256 ', result.stdout)
        self.assertIn('header 7f454c46', result.stdout)
        (usrdir / 'EBOOT.ELF').unlink()
        (usrdir / 'EBOOT.BIN').write_bytes(b'SCE\0' + bytes(60))
        result = self.run_ps("if (Copy-HazeDecryptedEboot '.') { throw 'copied a SELF' }")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((usrdir / 'EBOOT.ELF').exists())


    def test_data_path_length_limit(self):
        # 169 + the 90-character deepest prepared file = 259, the Windows limit.
        ok = 'C:\\' + 'a' * 166
        self.assertEqual(len(ok), 169)
        result = self.run_ps(f"Assert-HazeDataPathLength '{ok}'; Assert-HazeDataPathLength '{ok}\\'")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_ps(f"Assert-HazeDataPathLength '{ok}a'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('too long for Windows', result.stderr)

    def test_setup_work_folder_lifecycle(self):
        local = self.path / 'local app data'
        base = local / 'Haze Recomp/work'
        stale, recent, other = base / 'hz-0000000a', base / 'hz-0000000b', base / 'keep-me'
        for folder in (stale, recent, other):
            folder.mkdir(parents=True)
        attempt = self.path / 'attempt'
        attempt.mkdir()
        result = self.run_ps(
            f"$env:LOCALAPPDATA = '{local}'\n"
            f"(Get-Item -LiteralPath '{stale}').LastWriteTimeUtc = [DateTime]::UtcNow.AddHours(-13)\n"
            "$work = New-HazeSetupWork\n"
            "New-Item -ItemType Directory -Path \"$work/rpcs3/portable/log\" | Out-Null\n"
            "Set-Content -LiteralPath \"$work/rpcs3/portable/log/RPCS3.log\" -Value 'rpcs3 log'\n"
            "$work\n"
            f"Close-HazeSetupWork $work '{attempt}'\n"
            "if (Test-Path -LiteralPath $work) { throw 'work folder left behind' }\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        work = Path(result.stdout.strip().splitlines()[-1])
        self.assertEqual(work.parent, base)
        self.assertRegex(work.name, r'^hz-[0-9a-f]{8}$')
        self.assertFalse(stale.exists())
        self.assertTrue(recent.exists() and other.exists())
        self.assertEqual((attempt / 'RPCS3.log').read_text().strip(), 'rpcs3 log')


if __name__ == '__main__':
    unittest.main()
