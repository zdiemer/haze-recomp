# Scene checks: visual regressions and frame-rate timing

Two diagnostics run real game scenes from the committed benchmark checkpoints
(`config/benchmarks/scenes`). Both need a prepared checkout (game disc and
firmware) and an interactive desktop. The game window stays behind other
windows. Neither runs in CI. Their asset-free parts (image decoding and
comparison, the timing report) do: `tests/test_visual_check.py` and
`tests/test_game_clock.py`.

## Visual regressions (`diagnose.py visual-check`)

```powershell
python scripts/diagnose.py visual-check run <name> [--exe <exe>] [--scenes deck] [--cases 16x9,scaled,ultrawide,stretch,pitch] [--env K=V] [--shared-root <checkout>]
python scripts/diagnose.py visual-check compare local/visual/reference local/visual/<name>
python scripts/diagnose.py visual-check accept [--variant] local/visual/<name> local/visual/reference
```

`run` plays each scene once per case on the frame-locked benchmark clock
(`docs/benchmark-clock.md`). The GPU queue is drained at every frame boundary
(`HAZE_BENCHMARK_SYNC_GPU=1`), and `HAZE_BENCHMARK_SCREENSHOTS` saves the
presented window at gameplay frame 900 (standing, after the scene's intro
effect) and 1080 (camera mid-sweep). The default scene is `deck`; `later`
diverges between runs within seconds (combat), so it is too variable to compare. Images go to `local/visual/<name>/<scene>-<case>-<frame>.png`,
with `meta.json` recording the commit, the executable's SHA-256, the frames
and each case's settings. Each case runs on the benchmark profile
(`config/benchmarks/timedemo.ini`: FXAA, 16x anisotropy, 8192 shadows,
sharpening 0.15) in a window, so the result doesn't depend on the monitor:

| Case | Window | Rendering | Covers |
|---|---|---|---|
| `16x9` | 1280x720 | 1280x720 | lighting, shadows, depth order, HUD composition |
| `scaled` | 1280x720 | 640x360 (render scale 50%) | render/output separation (#5) |
| `ultrawide` | 1720x720 | 1280x720, fitted with bars | aspect fit (#6) |
| `stretch` | 1720x720 | 1280x720, stretched | aspect stretch (#6) |
| `pitch` | 1280x720 | 1280x720; the sweep tilts about 28° | shadows and depth while looking up or down (#8) |

Captures drain the GPU at every frame and save PNGs, so a visual-check run's
frame times aren't performance measurements; don't run one alongside a
`timedemo-ab` comparison.

The screenshots are the presented window, after scaling, so they check output
composition. They don't check desktop placement; window lifecycle checks
are in `docs/graphics-settings.md`.

`compare` reduces both images to averages of 4x4 pixels, so an edge that
moved by a pixel mostly cancels, then splits them into tiles of 32x32 original
pixels and takes each tile's mean absolute difference (0–255, the largest of
R, G and B). A tile fails above mean 6. An image fails if more than 10% of its
tiles fail, or if its overall mean exceeds 3. The `scaled` case allows 30% and
mean 6: at 50% render scale, a sub-pixel difference in camera position between
runs is magnified, so that case catches size and framing errors, not subtle
lighting. These limits leave room for the characters and effects that still
move between runs (the benchmark clock keeps frames identical only at the very
start). `--mask x,y,w,h` (fractions of the image) excludes a region;
`--tile-mean`, `--max-tiles`, `--mean` and `--scale` override the limits.

Runs of the deck scene settle into one of a few outcomes (characters in
slightly different places). `accept --variant` adds a reviewed run beside the
references as `<image>~2.png` and so on; each image is compared with its
closest variant. Two variants were enough below. Each failing image
gets a `.diff.png` (the difference amplified 4x, failing tiles outlined in red),
and `report.json` records every result with both runs' metadata. The exit status
is 1 if any image failed or was missing.

References are local (`local/visual/reference` by convention), because they are
images of the game. They never update by themselves: `accept` copies a run you
have reviewed and records where it came from. Record a reference with the build
you trust, and compare candidates against it on the same machine and driver.

### Validation (2026-12-06, RTX 5080)

Four known-good runs of the same build (`ref1`, `good2`, `good3`, `good4`)
and two injected regressions, all on the deck scene. Reference: `ref1` and
`good2` as variants.

| Run | Images | Result | Largest failing-tile fraction |
|---|---|---|---|
| `good3` | 10 | all pass | 4.9% (`16x9-900`); `scaled-900` 12.7% of 30% |
| `good4` | 10 | all pass | 7.4% (`pitch-900`) |
| Shadow depth comparison off (`RSX_SHADOW_COMPARE_FILE` = 0) | 4 | 2 fail | 23.8% (`pitch-900`), 10.3% (`16x9-900`) |
| Exposure 0.5 (`RSX_EXPOSURE=0.5`) | 2 | both fail | 99.8% |

Comparing every known-good run against the other three gave the same
picture: outside `scaled`, no image passed 7.7% of tiles. The shadow regression
is the subtle one: in the standing 16x9 view it lands near the limit (one image
fails, one passes), so the `pitch` case is what makes it fail clearly. The first
version of the rule (per-pixel tiles above mean 12, more than 3% failing,
frames from 600) failed known-good runs; frame 600 falls in the deck's intro
effect, whose timing varies, and was dropped.

## Shadows and close-range depth over camera pitch (#8)

The reports behind #8 came from this carrier-deck scene: shadows changing as
the camera tilted, a large vertical shadow boundary, and close barrels and
soldiers drawn in the wrong layer. Depth clipping was fixed first. The
shadow sampler's depth comparison, the lead left open afterwards, is
implemented now (`RSX_SHADOW_COMPARE_FILE` = 0 turns it off for diagnosis).

Coverage on 2026-12-06:
- The deck scene with the camera tilting ±30° (`HAZE_BENCHMARK_SWEEP_AXIS=pitch`):
  nine captures across the sweep at 2048 and at 8192 shadow resolution, the
  D3D12 debug layer on, rendering 1280x720.
- The `pitch`, `16x9` and `scaled` visual-check cases above, which also hold
  near characters, railings and barrels.

Result: no vertical shadow boundary, no shadow that changes with the camera's
tilt, and no close object drawn in the wrong layer. 2048 and 8192 look
equivalent apart from edge sharpness. The debug layer reported no errors in
either run, only two existing warning types: 820 (a clear value that doesn't
match the one given at creation) and 679 (a pixel shader that writes a render
target slot left unbound). The prior case doesn't reproduce.

Not covered: walking up to props, other levels and times of day, and
interactive play. The deck's lighting makes shadows soft. The `pitch` case is
the regression guard: turning the depth comparison off makes it fail.

## Frame-rate timing (`diagnose.py game-clock`)

```powershell
python scripts/diagnose.py game-clock <stem> --scene later --cap 60 [--seconds 150] [--shared-root <checkout>]
```

Haze's frame tick derives each frame's step from `sys_time_get_system_time`
(`docs/benchmark-clock.md`). `game-clock` loads a checkpoint on the real clock,
uncapped, because menu presses are counted in game polls. When gameplay
starts it writes the cap into the run's private `graphics.ini` and applies it
live with F6. A cap of 30 also restores the game's own 30 Hz wait; above 30 or
unlimited, the native pacer replaces it. Every 0.25 s it then reads the frame
tick's accumulated game time and frame counter from outside the process.
It reports achieved frames per second, and game time over wall time overall
and in 10-second windows. Spans where game time stops (a death, a pause,
loading) are reported and excluded.

### Results (2026-12-06, RTX 5080, 145 s per run after the cap applied)

| Scene | Cap | Achieved FPS | Game time / wall time | 10 s windows | Game time stopped |
|---|---|---|---|---|---|
| `later` (combat) | 30, game's own wait | 29.9 | 0.997 | 0.978–1.021 | 19.0 s (player killed) |
| `later` | 60 | 59.7 | 1.000 | 0.980–1.020 | none |
| `later` | 120 | 117.4 | 0.998 | 0.979–1.005 | 6.0 s (player killed) |
| `later` | unlimited | 131.1 | 1.000 | 0.987–1.013 | none |
| `mine` (vehicle start) | 30, game's own wait | 30.0 | 1.000 | 0.998–1.002 | none |
| `mine` | 60 | 60.0 | 1.000 | 0.999–1.001 | none |
| `mine` | unlimited | 290.6 | 1.000 | 0.999–1.002 | none |

The player stood still throughout. In combat they can be killed, and the death
sequence stops game time; those spans are excluded. The windows vary more in
combat because their 0.25 s samples bracket frames of uneven length.

One frame-count dependence showed up. The stopped spans coincide with
stretches of very few draws: 581 frames at 30 FPS (19.4 s) and 755 frames at
120 FPS (6.4 s). That fits the death sequence and checkpoint reload, but the
screen wasn't captured, so it's unconfirmed. Similar frame counts with a
threefold difference in wall time mean the sequence advances per frame rather
than per second. It finishes sooner at higher frame rates; gameplay timing is
unaffected because game time is stopped throughout.

**What this shows:** at every cap the game clock advances at real time, so
anything driven by the frame tick's elapsed time runs at the same speed from 30
to about 290 FPS. A cap of 30 runs at 30 with the game's own wait, unchanged.
Above 30 the native pacer reaches the requested cap (59.7 of 60, 117.4 of 120).

**Not covered** (needs scripted or interactive play):
- Systems that count frames instead of time: firing and reload cadence,
  physics, animation blending, particle lifetimes, scripted sequences and
  cutscenes. A stationary player triggers few of them.
- Audio and video synchronization, movement and aiming speed, campaign
  transitions, save/load.
- Co-op timing, because no native multiplayer scenario is supported.

The default stays at 30 FPS, and the Video page still marks gameplay above 30
as experimental.
