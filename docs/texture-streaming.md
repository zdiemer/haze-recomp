# Texture streaming

Haze keeps a low-resolution copy of each streamed texture resident and loads
the full-resolution texture when the texture is drawn. After a checkpoint
loads, and whenever a new texture comes into view, the game blends from the
low-resolution copy to the full-resolution one with a mip-level fade. That
fade made textures look blurry for a few seconds (#213).

## How the streamer works

The streamer tick `006A6BE8` runs once per main-loop pass:

- Textures drawn by visible models are queued for loading. There are four
  queue slots, at most two loads start per tick and at most three finish
  (`006A2FF0` queues a load, `006A6220` services the queue). A finished load
  stores the full-resolution texture's handle in the texture record (`+1C`).
- A full-resolution texture that has not been drawn for 40 ticks is unloaded.
- Each record keeps a displayed mip offset (`+40`) and moves it toward the
  current level's offset: 0 for full resolution, 4 for the resident copy
  (table `00CA2B6C`). The remainder becomes the texture's minimum mip level
  (`007246B8`, descriptor `+20`, 4.8 fixed point), which the renderer applies
  as the sampler's `MinLOD`.
- The original game sharpened by one frame's time per tick, so one mip per
  second. A texture therefore stayed up to four mips blurred for four seconds
  after its full-resolution data had already loaded.

## Change

`scripts/patches/patch_texture_fade.py` replaces only the sharpening step:
the offset now goes straight to the full-resolution value once that texture
has loaded. Coarsening, the queue, the load timing and the eviction are
unchanged.

The fade did not hide incomplete data. The streamer creates the full-resolution
texture only after its load finishes. A temporary renderer check hashed each
texture's exact byte range (top level and mip chain) at its first draw and
again 2, 8, 30 and 120 frames later. Of the 159 full-resolution loads in that
run, one showed a change, found at its first re-check 135 frames after its
first draw. The other changes it found were in textures that were not
full-resolution loads, and they occur the same way whether or not the fade is
present. A fade could not hide a partial load in any case: the coarsest mips
come last in a texture's data. Reading the file on PC takes about 0.1 ms per
texture, so the queue limits above, not I/O, set the load rate.

## Measurements

Later-combat checkpoint, frame-locked benchmark (`timedemo-run --scene
later`), with a temporary probe of the streamer records:

- Original: all 129 textures in use had loaded 3 s after the first load
  finished. The fade still covered 81 textures at that point (1.5 mips
  average) and ended about 7.5 s after the first load.
- Patched: no texture was ever drawn with a raised minimum mip level.
- Captured frames during the fade from black showed finer detail on the
  ground, wood and foliage in the patched build. Brightness-normalized edge
  energy in those regions was 3-23% higher 2.0-2.5 s after the first load.
  Later frames differ in animation and are not comparable.

Textures that come into view later still load a few ticks after their first
draw. During those ticks they show the resident copy, then switch to full
resolution without a fade.
