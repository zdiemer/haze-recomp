"""Asset-free checks of the 01.36 patch port (scripts/patches/port.py)."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from patches import port  # noqa: E402
import patch as patch_tool  # noqa: E402

OLD_A = '''void func_00001000(ppu_context* ctx) {
        ctx->gpr[11] = vm_read32(ctx->gpr[30] + -0x7E00);
        if (((ctx->cr >> 0) & 2)) goto loc_00001010;
        ctx->lr = 0x0000100C; func_00009000(ctx); DRAIN_TRAMPOLINE(ctx);
loc_00001010:
        ctx->gpr[3] = ctx->gpr[3] + (int64_t)(0x10);
        return;
}
'''
OTHER = '''void func_00002800(ppu_context* ctx) {
        ctx->lr = 0x0000280C; func_00002000(ctx); DRAIN_TRAMPOLINE(ctx);
        ctx->gpr[3] = 0x10;
        return;
}
'''
NEW_A = (OLD_A.replace('00001000', '00002000').replace('00001010', '00002010')
         .replace('0000100C', '0000200C').replace('00009000', '00009400')
         .replace('-0x7E00', '-0x7E48'))


def sha(text):
    return hashlib.sha256(text.encode('ascii')).hexdigest()


RECORD = {'functions': {'00001000': {
    'new': '00002000', 'old_sha256': sha(OLD_A), 'new_sha256': sha(NEW_A),
    'pairs': [['0x0000100C', '0x0000200C'], ['0x7E00', '0x7E48'],
              ['func_00001000', 'func_00002000'], ['func_00009000', 'func_00009400'],
              ['loc_00001010', 'loc_00002010']]}}}
OLD_MODULE = '#include "ppu_recomp.h"\n\n' + OTHER.replace('00002000', '00001000') + '\n' + OLD_A
NEW_MODULE = '#include "ppu_recomp.h"\n\n' + OTHER + '\n' + NEW_A


def audited(source):
    """A stand-in 01.00 patch: digest guarded, inserts a branch and a wrapper."""
    start, end = port.bounds(source, '00001000')
    body = source[start:end]
    assert sha(body) == sha(OLD_A), 'audited body expected'
    body = body.replace('loc_00001010:\n', 'loc_00001010:\n        if (haze_skip()) goto loc_00001010;\n', 1)
    body = body.replace('func_00001000(', 'haze_original_00001000(', 1)
    wrapper = '\nvoid func_00001000(ppu_context* ctx) {\n    haze_original_00001000(ctx);\n}\n'
    return source[:start] + body + wrapper + source[end:]


def run(source, record=RECORD):
    original = port.load
    port.load = lambda version: {'patches': {'demo': record}}
    try:
        return port.apply('demo', '01.36', source, audited)
    finally:
        port.load = original


def expect_failure(callable_, text):
    try:
        callable_()
    except ValueError as error:
        assert text in str(error), error
    else:
        raise AssertionError(f'expected failure: {text}')


def test_round_trip():
    result = run(NEW_MODULE)
    # The 01.00 patch result, with the patched region moved to 01.36 addresses.
    expected = audited(OLD_MODULE.replace(OTHER.replace('00002000', '00001000'), OTHER))
    expected = expected.replace('loc_00001010', 'loc_00002010').replace('func_00009000', 'func_00009400')
    expected = expected.replace('0x0000100C', '0x0000200C').replace('-0x7E00', '-0x7E48')
    expected = expected.replace('void func_00001000', 'void func_00002000')
    assert result == expected, result
    # The neighbouring 01.36 function, which calls func_00002000, is untouched.
    assert OTHER in result
    assert 'func_00001000' not in result and 'haze_original_00001000' in result


def test_fail_closed():
    changed = NEW_MODULE.replace('-0x7E48', '-0x7E4C')
    expect_failure(lambda: run(changed), 'changed')
    expect_failure(lambda: run(OTHER), 'no ported target')

    def outside(source):
        return audited(source).replace('ppu_recomp.h', 'other.h')
    original = port.load
    port.load = lambda version: {'patches': {'demo': RECORD}}
    try:
        expect_failure(lambda: port.apply('demo', '01.36', NEW_MODULE, outside), 'outside')
        assert port.apply('other', '01.36', NEW_MODULE, outside) == NEW_MODULE
        assert not port.supports('other', '01.36') and port.supports('demo', '01.36')
    finally:
        port.load = original
    assert port.apply('demo', '01.00', OLD_MODULE, audited) == audited(OLD_MODULE)


def test_committed_table():
    table = json.loads((ROOT / 'scripts/patches/port_0136.json').read_text(encoding='utf-8'))
    assert table['version'] == '01.36'
    for name, record in table['patches'].items():
        assert name in patch_tool.PATCHES, name
        if 'unneeded' in record:
            continue
        forward, inverse = {}, {}
        module = (ROOT / 'scripts/patches' / f'patch_{name.replace("-", "_")}.py').read_text(encoding='utf-8')
        for old, function in record['functions'].items():
            assert function['module'].startswith('ppu_recomp_'), function
            if 'changed_lines' in function:
                # A hand-audited body: its patch module must accept it explicitly.
                assert function['old_sha256'] in module, (name, old)
            for a, b in function['pairs']:
                assert port.TOKEN.fullmatch(a) and port.TOKEN.fullmatch(b), (a, b)
                assert forward.setdefault(a, b) == b and inverse.setdefault(b, a) == a, (name, a, b)


def test_versioned_sources():
    """Each port source using HAZE_APP_ADDRESS must receive HAZE_APP_0136."""
    cmake = (ROOT / 'port/CMakeLists.txt').read_text(encoding='utf-8')
    listed = cmake.split('set_property(SOURCE haze_startup_guest.cpp', 1)
    assert len(listed) == 2, 'per-source HAZE_APP_0136 definition missing'
    listed = ('haze_startup_guest.cpp' + listed[1]).split('APPEND PROPERTY', 1)[0].split()
    users = sorted(path.name for path in (ROOT / 'port').glob('*.c*')
                   if '"haze_app_version.h"' in path.read_text(encoding='utf-8', errors='replace'))
    assert users and set(users) <= set(listed), (users, listed)


def test_spu_images():
    """An unported SPU patch leaves the 01.36 image alone; a ported one runs on
    the image under its 01.00 name, and the result carries the 01.36 name."""
    image = 'void spu_0039_at_00F3C880_spu_func_00001000(spu_context* ctx) {\n}\n'
    seen = []

    def transform(source):
        seen.append(source)
        return source + '// patched\n'
    ported = port.SPU_PORTED
    port.SPU_PORTED = {'01.36': ported['01.36'] - {'img32-particles'}}
    try:
        assert port.apply('img32-particles', '01.36', image, transform) == image and not seen
        assert not port.supports('img32-particles', '01.36')
    finally:
        port.SPU_PORTED = ported
    assert port.apply('img40-native', '01.36', image, transform) == image + '// patched\n'
    assert seen == [image.replace('spu_0039_at_00F3C880', 'spu_0039_at_00F1C100')]
    expect_failure(lambda: port.apply('img40-native', '01.36', image + 'spu_0039_at_00F1C100', transform),
                   'already appears')
    assert port.supports('img32-particles', '01.00') and port.supports('img32-particles', '01.36')
    assert port.SPU_PATCHES == set(patch_tool.REGISTRATIONS)
    for line in patch_tool.REGISTRATIONS.values():
        renamed = port.spu_names(line, '01.36')
        assert renamed != line and renamed.split(';')[0] == line.split(';')[0], renamed


if __name__ == '__main__':
    test_round_trip()
    test_fail_closed()
    test_committed_table()
    test_versioned_sources()
    test_spu_images()
    print('patch port: round trip, fail-closed checks, committed 01.36 table and SPU images passed')
