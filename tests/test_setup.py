"""Exercise the shipped PowerShell validators and helper exit/timeout handling."""
from pathlib import Path
import hashlib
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


SECTOR = 2048


def dir_record(name, sector, size, directory=False, multi=False):
    flags = (2 if directory else 0) | (0x80 if multi else 0)
    body = (bytes([0]) + struct.pack('<I', sector) + struct.pack('>I', sector) + struct.pack('<I', size) +
            struct.pack('>I', size) + bytes(7) + bytes([flags, 0, 0]) + struct.pack('<H', 1) + struct.pack('>H', 1) +
            bytes([len(name)]) + name)
    if len(body) % 2 == 0:
        body += b'\0'
    return bytes([len(body) + 1]) + body


def descriptor(kind, root_sector, total, joliet=False):
    d = bytearray(SECTOR)
    d[0] = kind
    d[1:7] = b'CD001\x01'
    d[80:88] = struct.pack('<I', total) + struct.pack('>I', total)
    # Volume set size, volume sequence number and logical block size (7-Zip needs them).
    d[120:132] = (struct.pack('<H', 1) + struct.pack('>H', 1) + struct.pack('<H', 1) + struct.pack('>H', 1) +
                  struct.pack('<H', SECTOR) + struct.pack('>H', SECTOR))
    if joliet:
        d[88:91] = b'%/E'
    d[156:190] = dir_record(b'\0', root_sector, SECTOR, directory=True)
    return bytes(d)


def ps3_image(eboot):
    """A small PS3-style image: region table, ISO 9660 and Joliet trees,
    plain sectors 0-31 and 50-51, encrypted sectors 32-49. big.bin has two
    extents (files over 4 GB on the real disc do)."""
    files = {  # path -> list of (sector, bytes)
        'PS3_DISC.SFB': [(29, b'disc sfb')],
        'PS3_GAME/PARAM.SFO': [(28, sfo({'TITLE_ID': 'BLUS30094', 'VERSION': '01.02', 'APP_VER': '01.00'}))],
        'PS3_GAME/USRDIR/EBOOT.BIN': [(32, eboot)],
        'PS3_GAME/USRDIR/pak/big.bin': [(35, bytes((i * 7) % 251 for i in range(3 * SECTOR))), (40, b'tail' * 250)],
        'PS3_GAME/USRDIR/late.dat': [(50, bytes(range(256)) * 12)],
    }
    total = 52
    image = bytearray(total * SECTOR)
    image[0:24] = struct.pack('>6I', 2, 0, 0, 31, 50, 51)
    for extents in files.values():
        for sector, data in extents:
            image[sector * SECTOR:sector * SECTOR + len(data)] = data
    folders = ['', 'PS3_GAME', 'PS3_GAME/USRDIR', 'PS3_GAME/USRDIR/pak']
    for tree, (first, encode) in enumerate([(20, lambda n: n.upper().encode() + b';1'),
                                            (24, lambda n: n.encode('utf-16-be'))]):
        location = {folder: first + i for i, folder in enumerate(folders)}
        for folder, sector in location.items():
            record = dir_record(b'\0', sector, SECTOR, True) + dir_record(b'\1', sector, SECTOR, True)
            for child in folders:
                if child and child.rpartition('/')[0] == folder:
                    record += dir_record(encode(child.rpartition('/')[2]) if tree else child.rpartition('/')[2].upper().encode(),
                                         location[child], SECTOR, True)
            for path, extents in files.items():
                if path.rpartition('/')[0] == folder:
                    for i, (start, data) in enumerate(extents):
                        record += dir_record(encode(path.rpartition('/')[2]), start, len(data), multi=i + 1 < len(extents))
            image[sector * SECTOR:sector * SECTOR + len(record)] = record
        image[(16 + tree) * SECTOR:(17 + tree) * SECTOR] = descriptor(1 + tree, first, total, joliet=bool(tree))
    image[18 * SECTOR:18 * SECTOR + 7] = b'\xffCD001\x01'
    expected = {path.replace('/', '\\'): hashlib.sha256(b''.join(d for _, d in extents)).hexdigest().upper()
                for path, extents in files.items() if path.startswith('PS3_GAME/')}
    return bytes(image), {path: b''.join(d for _, d in extents) for path, extents in files.items()}, expected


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


    KEY = bytes(range(0x30, 0x40))

    def encrypted_image(self, folder, eboot=b'SCE\0' + bytes(range(256)) * 19):
        """Writes an encrypted image (sectors 32-49 AES-CBC, IV = sector) into
        folder and a raw extraction of it, as 7-Zip produces. Returns the
        image path, original files and expected hashes."""
        folder.mkdir()
        image, files, expected = ps3_image(eboot)
        iso = folder / 'Haze (USA).iso'
        iso.write_bytes(image)
        result = self.run_ps(
            f"$k = [byte[]]@({','.join(map(str, self.KEY))}); $f = [IO.File]::Open('{iso}', 'Open', 'ReadWrite')\n"
            "try { foreach ($s in 32..49) { $aes = [Security.Cryptography.Aes]::Create(); $aes.Mode = 'CBC'; $aes.Padding = 'None'\n"
            "  $iv = New-Object byte[] 16; $iv[15] = $s; $buffer = New-Object byte[] 2048\n"
            "  $f.Position = $s * 2048; [void]$f.Read($buffer, 0, 2048)\n"
            "  $out = $aes.CreateEncryptor($k, $iv).TransformFinalBlock($buffer, 0, 2048)\n"
            "  $f.Position = $s * 2048; $f.Write($out, 0, 2048) } } finally { $f.Dispose() }\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        encrypted = iso.read_bytes()
        # What 7-Zip extracts: the raw, still encrypted sectors.
        disc = folder / 'disc'
        raw = {'PS3_GAME/USRDIR/EBOOT.BIN': (32, len(eboot)), 'PS3_GAME/PARAM.SFO': (28, len(files['PS3_GAME/PARAM.SFO']))}
        for path, (sector, size) in raw.items():
            (disc / path).parent.mkdir(parents=True, exist_ok=True)
            (disc / path).write_bytes(encrypted[sector * SECTOR:sector * SECTOR + size])
        return iso, files, expected

    def expected_table(self, expected):
        return '@{' + '; '.join(f"'{k}' = '{v}'" for k, v in expected.items()) + '}'

    def test_encrypted_image_is_decrypted_with_a_key_file(self):
        # Redump dumps are disc-encrypted (#189, #232). The folder has brackets.
        folder = self.path / '[Games] redump'
        iso, files, expected = self.encrypted_image(folder)
        disc = folder / 'disc'
        self.assertNotEqual((disc / 'PS3_GAME/USRDIR/EBOOT.BIN').read_bytes()[:4], b'SCE\0')
        (folder / 'Haze (USA) (En,Fr,Es).key').write_bytes(self.KEY)  # Redump's binary download
        result = self.run_ps(
            f"$iso = '{iso}'; $disc = '{disc}'\n"
            "if (-not (Test-HazeEncryptedDisc $iso $disc)) { throw 'not detected' }\n"
            f"$k = Select-HazeDiscKey $iso '' '{(folder / 'no-key').as_uri()}'; $k.Source\n"
            f"Expand-HazeEncryptedDisc $iso $disc $k.Key {self.expected_table(expected)}\n"
            "if (Test-HazeEncryptedDisc $iso $disc) { throw 'still encrypted' }\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split()[:4], ['Haze', '(USA)', '(En,Fr,Es).key', str(sum(len(d) for p, d in files.items() if p.startswith('PS3_GAME/')))])
        for path, data in files.items():
            if path.startswith('PS3_GAME/'):
                self.assertEqual((disc / path).read_bytes(), data, path)
        self.assertFalse((disc / 'PS3_DISC.SFB').exists())

    def test_disc_key_sources(self):
        folder = self.path / 'keys'
        iso, _, expected = self.encrypted_image(folder)
        hex_key = self.KEY.hex().upper()
        unreachable = (folder / 'redump unreachable').as_uri()

        def select(entered='', url=unreachable):
            return self.run_ps(f"(Select-HazeDiscKey '{iso}' '{entered}' '{url}').Source")
        # No key anywhere and Redump unreachable: explain the manual route.
        result = select()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('could not download its disc key from redump.org', result.stderr)
        self.assertIn('redump.org/disc/11754', result.stderr)
        # Redump's download (16 bytes, or hex text) is used when nothing local is.
        served = folder / 'served key'
        for body in (self.KEY, hex_key.encode() + b'\n'):
            served.write_bytes(body)
            result = select(url=served.as_uri())
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip().splitlines()[-1], 'redump.org')
        # A page that is not a key, or a wrong key, is refused.
        served.write_bytes(b'<html>maintenance</html>')
        self.assertIn('the response was not a disc key', select(url=served.as_uri()).stderr)
        served.write_bytes(bytes(16))
        self.assertIn('does not match this disc image (tried: redump.org)', select(url=served.as_uri()).stderr)
        # A wrong local key falls back to Redump; a .dkey with the ISO's name wins.
        (folder / 'other.dkey').write_text('00' * 16)
        result = select()
        self.assertIn('does not match this disc image (tried: other.dkey)', result.stderr)
        self.assertIn("Downloading Redump's key failed", result.stderr)
        served.write_bytes(self.KEY)
        self.assertEqual(select(url=served.as_uri()).stdout.strip().splitlines()[-1], 'redump.org')
        (folder / 'Haze (USA).dkey').write_text(hex_key.lower() + '\r\n')
        result = select()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'Haze (USA).dkey')
        # A pasted key (with spaces) is tried first; malformed text is refused.
        result = select(' '.join(hex_key[i:i + 8] for i in range(0, 32, 8)))
        self.assertEqual(result.stdout.strip(), 'the entered disc key', result.stderr)
        self.assertIn('32 hexadecimal characters', select('not a key').stderr)

    def test_decrypted_files_must_match_the_supported_disc(self):
        folder = self.path / 'mismatch'
        iso, _, expected = self.encrypted_image(folder)
        expected['PS3_GAME\\USRDIR\\late.dat'] = '0' * 64
        result = self.run_ps(f"Expand-HazeEncryptedDisc '{iso}' '{folder / 'disc'}' ([byte[]]@({','.join(map(str, self.KEY))})) {self.expected_table(expected)}")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('late.dat does not match the Haze USA disc', result.stderr)
        expected['PS3_GAME\\USRDIR\\missing.dat'] = expected.pop('PS3_GAME\\USRDIR\\late.dat')
        result = self.run_ps(f"Expand-HazeEncryptedDisc '{iso}' '{folder / 'disc'}' ([byte[]]@({','.join(map(str, self.KEY))})) {self.expected_table(expected)}")
        self.assertIn('has no PS3_GAME\\USRDIR\\missing.dat', result.stderr)

    def test_unencrypted_image_is_left_alone(self):
        folder = self.path / 'plain'
        folder.mkdir()
        image, files, _ = ps3_image(b'SCE\0fixture')
        (folder / 'game.iso').write_bytes(image)
        eboot = folder / 'disc/PS3_GAME/USRDIR/EBOOT.BIN'
        eboot.parent.mkdir(parents=True)
        eboot.write_bytes(files['PS3_GAME/USRDIR/EBOOT.BIN'])
        result = self.run_ps(f"if (Test-HazeEncryptedDisc '{folder / 'game.iso'}' '{folder / 'disc'}') {{ throw 'detected' }}")
        self.assertEqual(result.returncode, 0, result.stderr)
        # A disc image without a PS3 region table is never treated as encrypted.
        eboot.write_bytes(b'garbage!')
        (folder / 'game.iso').write_bytes(bytes(4) + image[4:])
        result = self.run_ps(f"if (Test-HazeEncryptedDisc '{folder / 'game.iso'}' '{folder / 'disc'}') {{ throw 'detected' }}")
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
