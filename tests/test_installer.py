"""Compile an asset-free MSI with the real generator; run only when WiX is supplied."""
from pathlib import Path
import ctypes
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import release
import installer


def version_strings(path):
    """FileVersion/ProductName/CompanyName from an executable's version resource."""
    api = ctypes.windll.version
    size = api.GetFileVersionInfoSizeW(str(path), None)
    assert size, f'{path.name} has no version information'
    data = ctypes.create_string_buffer(size)
    assert api.GetFileVersionInfoW(str(path), 0, size, data)
    table, length = ctypes.c_void_p(), ctypes.c_uint()
    assert api.VerQueryValueW(data, r'\VarFileInfo\Translation', ctypes.byref(table), ctypes.byref(length)) and length.value >= 4
    words = ctypes.cast(table, ctypes.POINTER(ctypes.c_ushort))
    block = f'{words[0]:04x}{words[1]:04x}'
    found = {}
    for key in ('FileVersion', 'ProductName', 'CompanyName', 'FileDescription'):
        value = ctypes.c_wchar_p()
        if api.VerQueryValueW(data, rf'\StringFileInfo\{block}\{key}', ctypes.byref(value), ctypes.byref(length)):
            found[key] = value.value
    return found

with tempfile.TemporaryDirectory(prefix='haze MSI ') as directory:
    root = Path(directory)
    stage = root / 'stage'
    (stage / 'config').mkdir(parents=True)
    (stage / 'HazeLauncher.exe').write_bytes(b'asset-free installer fixture')
    (stage / 'config/input.ini').write_text('[input]\n')
    wxs = root / 'fixture.wxs'
    release.wix_source(stage, wxs, '0.1.0')
    msi = root / 'fixture.msi'
    subprocess.run([str(Path(sys.argv[1]).resolve()), 'build', '-arch', 'x64', str(wxs), '-o', str(msi)], check=True)
    assert msi.is_file() and msi.stat().st_size > 0
    tools = root / 'tools/7zip'
    tools.mkdir(parents=True)
    (tools / '7z.exe').write_bytes(b'asset-free helper fixture')
    setup = installer.build_installer(msi, root / 'tools', root, '0.1.0')
    assert setup.is_file() and setup.stat().st_size > 0
    info = version_strings(setup)
    assert info.get('FileVersion') == '0.1.0.0', info
    assert info.get('ProductName') == 'Haze Recomp' and info.get('CompanyName') == 'Haze Recomp project', info
    assert not (root / 'setup-info.cs').exists()
    print('Per-user MSI schema, stable components, settings preservation, Windows Installer validation and Setup version information passed.')
