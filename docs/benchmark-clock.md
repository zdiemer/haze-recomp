# Frame-locked benchmark clock

A diagnostic mode that runs gameplay on virtual time so a performance
comparison measures the same simulation on every build. It is inert unless the
environment variables below are set; normal launches keep the real clocks.

## Why

Haze derives each frame's simulation step from `sys_time_get_system_time`
(`func_0071F028` → frame tick `func_0068ECD8`). On real time, a faster build
simulates shorter frames and reaches scripted events (for example the later
checkpoint's counterattack) in fewer frames, so a wall-clock benchmark compares
different scenes. Under the benchmark clock every frame simulates exactly one
fixed step, whatever the host speed.

## Variables

| Variable | Meaning |
| --- | --- |
| `HAZE_BENCHMARK_CLOCK_US=<step>` | Virtual guest time advances `<step>` µs per guest frame (6944 for 144 Hz) and is frozen within a frame. `mftb` returns the frame's time plus 1 µs per read on each thread. |
| `HAZE_BENCHMARK_ESCAPE_US`, `HAZE_BENCHMARK_GAMEPLAY_ESCAPE_US` | If no frame boundary arrives for this much real time (default 100000), time resumes at the real rate so loading and timed waits cannot hang. Escapes are logged and recorded. |
| `HAZE_BENCHMARK_TIMELINE=<settle>,<sweep>,<csv>` | Count gameplay frames from the first local-player look update; run the camera sweep for `<sweep>` frames after `<settle>`; then write `<csv>` and `<csv>.done`. Also resets the frame tick's accumulated game time and frame counter at gameplay frame 0. |
| `RSX_FRAME_FINGERPRINT_CSV=<csv>` | Per presented frame: draw count, transform-constant count and a hash of the constants (object matrices). Written at normal shutdown, plus a 60-frame constant trace from gameplay frame 0 in `<csv>.trace.csv`. |
| `HAZE_BENCHMARK_INPUT="<boundary>:<command>;..."` | Write `PAD_FILE` commands at guest frame boundaries instead of wall-clock times. |
| `HAZE_BENCHMARK_SYNC_GPU=1` | Drain the guest FIFO at each gameplay boundary. Removes renderer-lag effects on alignment but serializes producer and renderer; do not use it for timing. |
| `HAZE_BENCHMARK_MEMHASH=<path>` | Hash committed guest pages at gameplay frames 0–8 to locate diverging state between two runs. |
| `HAZE_BENCHMARK_KEEP_HISTORY=1` | Skip the gameplay-start frame-tick reset. |
| `HAZE_BENCHMARK_SCREENSHOTS=<frame>,...` | Save a screenshot (to `HAZE_SCREENSHOT_DIR`) at these gameplay frames, up to 32. With `HAZE_BENCHMARK_SYNC_GPU=1` each is the present that follows the boundary. `diagnose.py visual-check` uses this. |
| `HAZE_BENCHMARK_SWEEP_AXIS=pitch` | Sweep the camera up and down (within the game's pitch limits) instead of left and right. |

Use `PAD_ALWAYS_CHANGE=1` with scripted pad input so every guest poll receives
a packet. A run normally also sets `HAZE_BENCHMARK_CAMERA_FILE` (the camera
audit path), loads a checkpoint save, waits for `<csv>.done`, and closes the
window so the fingerprint is written.

## Running the benchmark

```powershell
python scripts/diagnose.py timedemo-run <stem> --scene later [--exe build\haze\HazeRecomp.exe] [--shared-root <checkout>]
python scripts/diagnose.py timedemo-ab <tag> --control <exe> --candidate <exe> --scene later [--pairs 4]
```

`timedemo-run` starts the game on a private copy of a committed checkpoint,
loads it through the main menu, settles for `--settle` gameplay frames, runs
the camera sweep for `--sweep` frames and closes the game. Reports land in
`local/timedemo/out/<stem>-*`; the private game copy is deleted. It needs a
prepared checkout (`game/disc`, firmware) and an interactive desktop. The game
runs behind other windows: its window activates when created, the run hands
the focus straight back and keeps the window at the bottom (`--foreground`
leaves it in front). `timedemo-ab` runs ABBA pairs on a quiet host and
reports raw and draw-adjusted differences with an exact permutation test.

| Scene | Checkpoint |
| --- | --- |
| `later` | Later combat, the default |
| `deck` | The campaign's opening carrier deck |
| `mine` | Desert mine, vehicle start |
| `ch01`–`ch15` | Start of each campaign chapter except `ch07` (see below) |

`config/benchmarks/scenes/<scene>.tar.xz` holds only the checkpoint's save
state (`PARAM.SFO`, `_PROFILE.DAT`, `CHCKPNTS.SAV`). The save's icons and
sound are copied from the local disc, and no shader cache is committed: the
first run of a scene on a machine records one under `local/timedemo/cache`
and is not a measurement. The graphics profile is
`config/benchmarks/timedemo.ini`. To add a scene, play to a checkpoint, then
pack those three files from the save's profile directory with
`mtime` 0; `tests/test_benchmark_scenes.py` checks the archive contents.

### Chapter scenes

`chNN` scenes start campaign chapter `NN` (1–15, in Select Chapter order) on
Normal. Chapter 7, Cidade de Deus, has none: it writes no checkpoint until the
player moves on. Record or re-record them with:

```powershell
python scripts/diagnose.py scene-capture <chapter>... | all [--difficulty easy|normal|hard] [--exe <exe>] [--shared-root <checkout>] [--force] [--frames]
```

Each capture starts the game on the `deck` save with every chapter unlocked in
the profile (per difficulty, a completed-chapter mask and a chapter count at
offset `0x75`; Extra Hard stays locked). It then chooses Campaign, Single
Player Campaign, Select Chapter, the chapter, OK to overwriting the autosave,
and the difficulty. The game writes the chapter's start checkpoint either
while loading or after the chapter's intro. Once gameplay has started and the
checkpoint is written (`--save-timeout`, default 300 s), the tool closes the
game and packs that save as `chNN.tar.xz`. If the checkpoint's first setup
file is not the chapter's (`CHAPTERS` in `run_timedemo.py`), the capture is
rejected, its save is kept as
`local/timedemo/out/capture-chNN-rejected.tar.xz` and the capture is retried.
`--frames` keeps a frame dump after each menu step under
`local/timedemo/out/capture-chNN-frames` for checking navigation.
Each capture copies the installed game data like a benchmark run (about 4 GB)
and deletes it afterwards.

Menu navigation follows the game's log where it can. On the benchmark clock the
title's idle attract demo restarts every few seconds (menus run far faster than
one virtual frame step per real frame), so START is pressed just after a
skipped demo stops and again if another starts. The menu presses wait for the
profile's two save-data reads, which take 25–35 s after START, and Continue
Campaign must start a third. A session that misses a step is retried
(`--attempts`, default 2); `--frames` dumps a frame before each press.

## Comparing runs

```powershell
python scripts/diagnose.py timedemo <runA> <runB> [--window 600]
```

Each prefix names `<prefix>-timeline.csv` and `<prefix>-fingerprint.csv`. The
report gives sweep frame times (producer boundary intervals), escapes, and the
per-window draw-count agreement with the first run.

## Determinism limits

Measured on the later-combat checkpoint (two runs of one binary):

- Gameplay frames are bit-identical only for the first 2–4 frames. Menus,
  loading and the post-load intro take a variable number of frames because
  loading completes on its own thread; characters enter gameplay with slightly
  different animation state, and the difference grows chaotically.
- Pinning the process to one CPU or draining the GPU at every boundary does
  not change that divergence point. Making it exact needs a quiescence barrier
  over all guest threads at each frame, not attempted.
- With the reset, per-window draw counts stay within about ±4% for ~30 s of
  game time; then the scenes can differ (different events fire).

So the mode removes host-speed effects from the scene, but runs still differ
by a few percent in workload: pair A/B runs, check the draw-count agreement,
and use offline replays for sub-percent effects.
