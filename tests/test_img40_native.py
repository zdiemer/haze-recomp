"""Asset-free check of image 40's native shared-edge search on synthetic polygons.

The C function runs on a synthetic local store: a polygon list (vertex count
then vertex indices per polygon), one flag word per polygon and an output
area. A Python model of the search gives the expected pairs, r18 and exit.
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

POLYGONS = 0x1000   # r30: the first polygon record
FLAGS = 0x2000      # r19: one word per polygon
OUTPUT = 0x3000     # r15: pairs land at +0x2D0 and +0x2D4

HARNESS = r'''
#include "haze_img40_native.h"
#include <stdio.h>
#include <stdlib.h>

SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*);
int g_spu_ls_watch_n = 0;

int main(int argc, char** argv) {
    static spu_context ctx;
    ctx.ls = ctx.ls_store;
    FILE* f = fopen(argv[1], "rb");
    if (!f || fread(ctx.ls, 1, SPU_LS_SIZE, f) != SPU_LS_SIZE) return 3;
    fclose(f);
    for (int r = 0; r < 128; ++r)
        for (int i = 0; i < 4; ++i) ctx.gpr[r]._u32[i] = 0x01010101u * (uint32_t)(r + i);
    unsigned values[8];
    for (int k = 0; k < 8; ++k) values[k] = (unsigned)strtoul(argv[2 + k], 0, 0);
    const int regs[8] = {19, 20, 21, 22, 25, 30, 15, 18};
    for (int k = 0; k < 8; ++k) ctx.gpr[regs[k]]._u32[0] = values[k];
    ctx.gpr[18]._u32[1] = 100;
    int exit = haze_img40_edge_search(&ctx);
    printf("%d %u %u", exit, ctx.gpr[18]._u32[0], ctx.gpr[18]._u32[1]);
    for (uint32_t a = 0; a < 0x400; a += 4) {
        const uint8_t* p = ctx.ls + %OUTPUT% + 0x2D0 + a;
        printf(" %u", (unsigned)p[0] << 24 | (unsigned)p[1] << 16 | (unsigned)p[2] << 8 | p[3]);
    }
    printf("\n");
    return 0;
}
'''


def clang_cl():
    found = shutil.which('clang-cl')
    if found:
        return found
    vswhere = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / \
        'Microsoft Visual Studio/Installer/vswhere.exe'
    if vswhere.is_file():
        vs = subprocess.run([str(vswhere), '-latest', '-property', 'installationPath'],
                            capture_output=True, text=True).stdout.strip()
        candidate = Path(vs) / 'VC/Tools/Llvm/x64/bin/clang-cl.exe'
        if candidate.is_file():
            return str(candidate)
    return None


def build(polygons, flags):
    ls = bytearray(0x40000)
    at = POLYGONS
    starts = []
    for vertices in polygons:
        starts.append(at)
        struct.pack_into('>I', ls, at, len(vertices))
        for k, v in enumerate(vertices):
            struct.pack_into('>I', ls, at + 4 + 4 * k, v)
        at += 4 + 4 * len(vertices)
    for k, flag in enumerate(flags):
        struct.pack_into('>I', ls, FLAGS + 4 * k, flag)
    return bytes(ls), starts


def model(ls, polygons, start, count, flags, found_before):
    """The search, read from the translation: (exit, recorded pairs)."""
    word = lambda a: struct.unpack_from('>I', ls, a)[0]
    pairs, total = [], found_before
    sizes = [len(p) for p in polygons]
    for i in range(start, count):
        if flags[i] != 0 or sizes[i] <= 0:
            continue
        n = sizes[i]
        vertices = polygons[i]
        previous = vertices[-1]
        for j in range(1, n + 1):
            current = vertices[j - 1]
            k, record = 0, POLYGONS
            while True:
                if k == i or flags[k] == 0:
                    # 0x66B4 skips a record of the current polygon's size.
                    record += 4 + 4 * n
                else:
                    m = word(record)
                    last = word(record + 4 * n)   # 0x6548 reads at the current size
                    hit = False
                    if m > 0 and m < 0x80000000:
                        if last == previous and word(record + 4) == current:
                            hit = True
                        elif current == last and word(record + 4) == previous:
                            hit = True
                        else:
                            before = word(record + 4)
                            for t in range(1, m):
                                here = word(record + 4 + 4 * t)
                                if (here == current and before == previous) or (before == current and here == previous):
                                    hit = True
                                    break
                                before = here
                    if hit:
                        if total + 1 > 50:
                            return 2, pairs
                        total += 1
                        pairs.append((previous, current))
                        break
                    record += 4 + 4 * n
                k += 1
                if k == count:
                    break
            previous = current
    return 1, pairs


class Img40Native(unittest.TestCase):
    def run_native(self, temp, exe, ls, values):
        image = temp / 'ls.bin'
        image.write_bytes(ls)
        run = subprocess.run([str(exe), str(image), *map(str, values)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        fields = list(map(int, run.stdout.split()))
        return fields[0], fields[1], fields[2], fields[3:]

    def test_edge_search(self):
        compiler = clang_cl()
        sdk = ROOT / 'external' / 'ps3recomp' / 'runtime' / 'spu'
        if not compiler or not (sdk / 'spu_helpers.h').is_file():
            self.skipTest('clang-cl or the SDK checkout is unavailable')
        # Triangles sharing edges in both orientations, one flagged polygon and
        # one with no shared edge; all the same size, as the search assumes.
        polygons = [(1, 2, 3), (3, 2, 4), (5, 6, 7), (4, 2, 1), (9, 8, 7), (7, 6, 5)]
        flags = [1, 1, 0, 0, 1, 0]
        with tempfile.TemporaryDirectory(prefix='haze-img40-') as name:
            temp = Path(name)
            (temp / 'harness.c').write_text(HARNESS.replace('%OUTPUT%', str(OUTPUT)))
            exe = temp / 'harness.exe'
            built = subprocess.run([compiler, '/nologo', '/TC', '/O2', '/W0', f'/I{sdk}', f'/I{ROOT / "port"}',
                                    str(temp / 'harness.c'), str(ROOT / 'port' / 'haze_img40_native.c'),
                                    f'/Fe{exe}', f'/Fo{temp}\\'], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            ls, starts = build(polygons, flags)
            for start in (0, 2, 3):
                for found_before in (0, 49):
                    with self.subTest(start=start, found_before=found_before):
                        values = (FLAGS, len(polygons), start, starts[start], FLAGS + 4 * start, POLYGONS,
                                  OUTPUT, found_before)
                        exit, r18, lane1, words = self.run_native(temp, exe, ls, values)
                        expected_exit, pairs = model(ls, polygons, start, len(polygons), flags, found_before)
                        self.assertEqual(exit, expected_exit)
                        if exit == 1:
                            self.assertEqual(r18, found_before + len(pairs))
                            self.assertEqual(lane1, 100 + len(pairs))
                        else:
                            self.assertEqual(r18, 0xFFFFFFFF)   # the clgti mask
                        recorded = [(words[2 * k], words[2 * k + 1]) for k in range(len(pairs))]
                        self.assertEqual(recorded, pairs)
                        self.assertEqual(words[2 * len(pairs)], 0)
            # Some edge is actually shared in this layout.
            self.assertTrue(model(ls, polygons, 0, len(polygons), flags, 0)[1])


if __name__ == '__main__':
    unittest.main()
