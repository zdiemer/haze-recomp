# Graphics settings: GPU, presentation and memory

The player-facing settings are described in the README and in
[config/graphics.ini](../config/graphics.ini). This page records how the
port chooses a GPU, presents frames and picks an automatic render resolution,
and how to check them.

## Render GPU (`gpu`, `RSX_GPU`)

- `auto` (default): the first hardware GPU in Windows' high-performance order
  that can run Direct3D 12 feature level 11_0.
- `power-saving`: the first such GPU in minimum-power order, usually
  integrated graphics.
- A GPU name exactly as the boot log's `[gpu] adapter` lines list it.
  Identical cards are told apart as `Name (2)`, `Name (3)`... in
  high-performance order. Case and surrounding spaces don't matter. The
  software renderer (`Microsoft Basic Render Driver`) is never chosen
  automatically but can be named, for testing.

If the named GPU is missing or can't run the renderer, Haze uses the
automatic choice and shows a notice naming the GPU in use. A restart applies
a change. The boot log then reports the GPU in use:

```
[gpu] using NVIDIA GeForce RTX 5080: vendor 10DE device 2C02 driver 32.0.16.1088, feature level 12_2, shader model 6.8, 15977 MB dedicated, 46753 MB shared, 15209 MB budget, hardware, tearing supported
[gpu] the game's display is connected to this GPU
```

Rendering on a GPU that doesn't drive the game's monitor works, but Windows
copies each frame to the GPU that does, which costs some latency and
bandwidth. On a desktop with an RTX 5080 and a Radeon iGPU, the deck scene
ran at about 106 fps on the RTX and 18 fps on the iGPU.

## Variable refresh (`tearing`, `RSX_TEARING`)

Flip-model presents at sync interval 0 normally wait for Windows'
composition in windowed and borderless modes. When Windows supports tearing
(`DXGI_FEATURE_PRESENT_ALLOW_TEARING`), the swap chain is created with
`DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING`, every buffer resize repeats that flag,
and each present decides whether to pass `DXGI_PRESENT_ALLOW_TEARING`:

| `tearing` | Presents with tearing when |
|---|---|
| `auto` (default) | VSync is `off` |
| `on` | the sync interval is 0: VSync `off`, or `auto` with a frame limit |
| `off` | never |

VSync `on` (sync interval 1) and exclusive fullscreen never use the flag.
The default (`auto` with automatic VSync and the 30 FPS cap) therefore
presents as before. The setting applies live. The boot log shows
`[display] tearing supported, policy auto` and a line each time
presentation switches between `with tearing` and `without tearing`.

Checked on 2026-12-06 with the D3D12 debug layer for each row above plus
VSync `on`: no validation errors or failed presents. Exclusive fullscreen and
the on-screen result on a variable-refresh display were not checked.

## Automatic render resolution and GPU memory

Peak dedicated GPU memory in the deck scene (2026-12-06, RTX 5080) grew
linearly with render pixels and shadow-map texels:

| Render size | Shadow map | Peak use |
|---|---|---|
| 1280x720 | 2048 | 1,299 MB |
| 2560x1440 | 2048 | 1,595 MB |
| 3840x2160 | 2048 | 2,126 MB |
| 5120x2880 | 2048 | 2,889 MB |
| 2560x1440 | 8192 | 2,371 MB |

The estimate is 1,200 MB + 120 MB per million render pixels + 13 bytes per
shadow texel, which stays at or above every measured point. Before the
renderer starts, Haze asks the chosen GPU for its memory budget. When render
resolution is Automatic, it keeps the desktop-fitted 16:9 size if the
estimate (after render scale, with the configured shadow size) is within four
fifths of the budget. Otherwise it tries 2160p, 1800p, 1440p, 1080p, 900p and
720p in turn and stops at the first that fits, or at 720p. The boot log
records the decision:

```
[graphics] automatic render resolution 2560x1440 reduced to 1920x1080 (estimated 1503 MB) for the 2000 MB GPU memory budget on NVIDIA GeForce RTX 5080
```

- An explicit render resolution is never changed. If its estimate is above
  four fifths of the budget, the log says so and suggests lowering render
  resolution, render scale or shadow resolution.
- If the budget can't be read, the automatic size is left as it is.
- Budgets change as other programs use the GPU, and a size that fits in
  memory doesn't promise a frame rate.
- While playing, the renderer compares its use with the budget every 128
  presents. The first time use exceeds the budget it logs `[gpu-memory]`
  and shows a notice suggesting a lower render resolution or render scale;
  Windows then moves some resources out of video memory and the frame rate
  can drop.
- The renderer's fixed buffers are created once at startup. If one can't be
  allocated, startup stops with a `[gpu-memory]` message instead of
  crashing. Render targets and textures are created as the game needs them.

## Diagnostics

- `RSX_GPU_BUDGET_MB=<n>` replaces the budget the GPU reports, both for the
  startup choice and the in-game check; `0` makes the budget unavailable.
  Use it to check the low-memory paths on any GPU.
- Peak use per process is visible in Windows' `GPU Process Memory` counters
  (`Dedicated Usage`), which is how the table above was measured.
