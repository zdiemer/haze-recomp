"""Audit both field-of-view patches and execute the patched code in both setting states.

usage: test_field_of_view_patch.py <ppu_recomp_003.cpp> <ppu_recomp_000.cpp> <clang-cl>
"""
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from patches import patch_field_of_view as view
from patches import patch_field_of_view_visor as visor


def audit(module, source, call):
    modified = module.patch(source)
    start = modified.index(module.ENTRY)
    body = modified[start:modified.index('\nvoid ', start + len(module.ENTRY))]
    assert body.count(module.REPLACEMENT) == 1 and body.count(call) == 1
    assert body.index(module.REPLACEMENT) <= body.index(call)
    restored = modified.replace(module.ENTRY + module.DECLARATION, module.ENTRY, 1)
    assert restored.replace(module.REPLACEMENT, module.SITE, 1) == source
    entry = source.index(module.ENTRY)
    edited = source[:entry] + source[entry:].replace(module.SITE, module.SITE + '\n', 1)
    for rejected in (edited, source + '\n' + module.ENTRY + '\n}\n'):
        try:
            module.patch(rejected)
        except ValueError:
            pass
        else:
            raise AssertionError(f'{module.__name__} accepted an unaudited body')


def read(path):
    return Path(path).read_bytes().replace(b'\r\n', b'\n').decode('latin1')


# The view update: only the angle handed to the projection builder changes.
audit(view, read(sys.argv[1]), 'func_00689550(ctx)')
# The visor pass: only its element draw sees the restored projection.
audit(visor, read(sys.argv[2]), 'func_000CF6F8(ctx)')

port = Path(__file__).resolve().parents[1] / 'port'
harness = r'''#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstring>
#include "haze_field_of_view.h"
static uint8_t memory[0x200];
extern "C" uint8_t* vm_base = memory;
#include "haze_field_of_view.cpp"
struct ppu_context { uint64_t gpr[32]{}; double fpr[32]{}; };
static uint32_t vm_read32(uint64_t address) {
    uint32_t v; std::memcpy(&v,memory+address,4); return _byteswap_ulong(v);
}
static void put(uint32_t address,float value) {
    uint32_t bits; std::memcpy(&bits,&value,4); bits=_byteswap_ulong(bits); std::memcpy(memory+address,&bits,4);
}
static float get(uint32_t address) {
    uint32_t bits=vm_read32(address); float value; std::memcpy(&value,&bits,4); return value;
}
static double run(float radians) {
    put(0x54,radians);
    ppu_context state, *ctx=&state; ctx->gpr[29]=0;
    ''' + view.REPLACEMENT + r'''
    return ctx->fpr[1];
}
static double degrees(double radians) { return radians*57.29577951308232; }
// A projection at 0x100 shaped like the game's: diagonal, row 2 ending -1.
static void projection(float p00,float p11,float m23,float m33) {
    std::memset(memory+0x100,0,0x40);
    put(0x100,p00); put(0x114,p11); put(0x128,-1.0f); put(0x12C,m23); put(0x138,-0.17f); put(0x13C,m33);
}
int main() {
    const float sixty=1.0471976f, thirty=0.5235988f;
    assert(run(sixty)==double(sixty));                       // original: untouched
    haze_live_field_of_view=60; assert(std::fabs(run(sixty)-sixty)<1e-6);
    haze_live_field_of_view=90; assert(std::fabs(degrees(run(sixty))-90.0)<1e-4);
    haze_live_field_of_view=75; assert(std::fabs(degrees(run(sixty))-75.0)<1e-4);
    // A zoomed 30 degree view keeps its magnification relative to the normal view.
    const double ratio=std::tan(run(thirty)/2)/std::tan(run(sixty)/2);
    assert(std::fabs(ratio-std::tan(thirty/2.0)/std::tan(sixty/2.0))<1e-5);
    haze_live_field_of_view=50; assert(std::fabs(degrees(run(sixty))-50.0)<1e-4);
    // Degenerate angles pass through rather than producing NaN.
    haze_live_field_of_view=90; assert(run(0.0f)==0.0 && run(-1.0f)==-1.0 && run(3.2f)==double(3.2f));

    // Visor: a 90 degree projection gets the 60 degree scale back, exactly
    // what the game would have built, and nothing else changes.
    projection(0.5625f,1.0f,-1.0f,0.0f);
    haze_field_of_view_visor(0x100);
    assert(std::fabs(get(0x100)-0.974279f)<1e-5 && std::fabs(get(0x114)-1.732051f)<1e-5);
    assert(get(0x128)==-1.0f && get(0x12C)==-1.0f && get(0x138)==-0.17f && get(0x13C)==0.0f);
    // An orthographic matrix in the slot is left alone; so is everything at original.
    projection(2.0f,-2.0f,0.0f,1.0f); haze_field_of_view_visor(0x100);
    assert(get(0x100)==2.0f && get(0x114)==-2.0f);
    haze_live_field_of_view=0; projection(0.5625f,1.0f,-1.0f,0.0f); haze_field_of_view_visor(0x100);
    assert(get(0x100)==0.5625f && get(0x114)==1.0f);
    assert(run(thirty)==double(thirty));
    assert(haze_field_of_view_factor(0)==1.0 && std::fabs(haze_field_of_view_factor(90)-1.7320508)<1e-6);
}
'''
with tempfile.TemporaryDirectory(prefix='haze-field-of-view-') as directory:
    path = Path(directory)
    (path / 'test.cpp').write_text(harness)
    subprocess.run([sys.argv[3], '/nologo', '/std:c++20', '/EHsc', f'/I{port}', 'test.cpp', '/Fe:test.exe'],
                   cwd=path, check=True)
    subprocess.run([str(path / 'test.exe')], cwd=path, check=True)
print('Field-of-view view and visor patch guards, original pass-through, 50/75/90 degree scaling, '
      'zoom ratio and visor restoration pass.')
