# Haze Recomp

> [!WARNING]
> Haze Recomp is in active development and may not install or run correctly on
> your PC. Updates can change or break things. If something goes wrong, please
> [open an issue](https://github.com/zdiemer/haze-recomp/issues/new/choose) and attach:
>
> - **Installation problems:** your installer logs
>   (`%LOCALAPPDATA%\Haze Recomp\InstallerLogs`).
> - **Crashes or problems in the game:** a
>   [diagnostics report](docs/executable-launcher.md#diagnostics-reports). Use the
>   **Haze Recomp diagnostics** Start menu shortcut and choose the session where
>   it happened.

Experimental Windows port of **Haze** for PS3, built with
[ps3recomp](https://github.com/sp00nznet/ps3recomp). Targets the USA disc
**BLUS30094**, disc version **01.02**, application version **01.00**.

The Windows installer prepares your ISO, downloads verified firmware from Sony,
and installs a ready-to-play launcher. It uses a per-user MSI internally. See
[installation and upgrades](docs/installing.md) and the
[automated release process](docs/releasing.md).

Menus, opening-scene gameplay, audio output, and checkpoint saves have been
tested. Keyboard/mouse and SDL controller support are implemented. Performance,
rendering, and campaign compatibility are still in development. Full campaign
completion is not validated. Experimental invite-code campaign co-op has passed
two-instance local gameplay, departure and rejoin tests; separate-machine and
home-router validation is pending. Internet play requires a configured service;
see [co-op setup and limitations](docs/co-op.md). Native PAMF movies
play with synchronized video and audio; Escape or the current confirm binding skips them.

## Install

Run `HazeRecomp-<version>-Setup.exe` from [Releases](https://github.com/zdiemer/haze-recomp/releases),
choose your ISO, and click **Install**. The installer downloads the required
RPCS3 helper and Sony firmware, prepares the game, and installs the launcher.
When it finishes, click **Play Haze**. Subsequent launches use **Haze Recomp**
in the Start menu. No separate tools or development environment are needed.

![Haze installer: choose the ISO and installation folder](docs/images/installer.png)

After the installer prepares the game, the launcher is ready to use:

![Haze installer: installation complete with Play Haze](docs/images/installer-complete.png)

The tested image is Redump's decrypted `Haze (USA) (En,Fr,Es).iso`
(8,498,184,192 bytes), BLUS30094, disc version 01.02 / application version 01.00:
the image [Redump](https://redump.info/disc/11754) lists in its decrypted PS3 DAT,
SHA-1 `e0fc57d19cd43665f0d455ab40f6f99383fe774d`. Its **SHA-256** is:

```text
e778fff687b4a122146d23160fe1fefdff14dddb5d5709b257cff76832dc2520
```

Check your image with PowerShell:

```powershell
Get-FileHash -LiteralPath 'D:\PS3\Haze (USA) (En,Fr,Es).iso' -Algorithm SHA256
```

This identifies the tested ISO byte for byte. Setup also checks the disc metadata
(BLUS30094 01.02 / 01.00) and the decrypted game executable, so a dump of the same
disc with a re-signed or already-decrypted `EBOOT.BIN` also works.

The encrypted Redump dump of this disc (same size, still disc-encrypted) also
works if you have its disc key: save the key (a `.key` or `.dkey` file, usually
distributed with the dump) in the same folder as the ISO, or paste its 32
characters into the installer's **Disc key** box. Setup decrypts the image and
checks every game file against the supported disc. No keys are included in
releases or downloaded.

Other regions (including European and Russian releases) and updated or patched
executables are unsupported. Supply your own disc image; none is included in
releases.

If installation fails, the message shows the reason. Each attempt's logs are in
`%LOCALAPPDATA%\Haze Recomp\InstallerLogs`; attach `setup.log` and
`setup-error.txt` from the newest folder to an issue. A failed attempt removes
the files it prepared, and a failed first installation removes the program files
too, so retrying does not use more disk space.

## Build from source

Requires Windows x64, Visual Studio C++ tools with the Windows SDK, Clang,
CMake and Ninja components, Python 3.11+, Git, and 7-Zip. Supply your own
readable (disc-decrypted) game image, RPCS3 executable for EBOOT decryption,
and installed PS3 firmware. Game files and firmware are not included.

Run from the repository root in PowerShell, replacing the example paths:

```powershell
git submodule update --init --recursive
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r external/ps3recomp/requirements.txt

# Extract the disc and decrypt its executable.
.\scripts\extract.ps1 -Iso 'C:\path\to\Haze.iso'
.\scripts\decrypt.ps1 -Rpcs3 'C:\path\to\rpcs3.exe'

# Generate native translations of the game and firmware code.
$env:PS3_DEV_FLASH = 'C:\path\to\dev_flash'
.venv\Scripts\python.exe scripts/haze.py analyze
.venv\Scripts\python.exe scripts/haze.py lift --jobs 4
.venv\Scripts\python.exe scripts/haze.py lift-spu
.venv\Scripts\python.exe scripts/lift_audio_plugins.py
.venv\Scripts\python.exe scripts/lift_firmware.py

.\scripts\build.ps1
# Or double-click build/haze/HazeLauncher.exe after building.
.\scripts\play.ps1
```

**HazeLauncher.exe** starts the game without a scripting console, preserves
save/settings/cache paths and retains session logs. Native dialogs select
missing game or firmware paths. After a failed run, or from the **Haze Recomp
diagnostics** shortcut (`HazeLauncher.exe --diagnostics`), it exports a redacted
diagnostics ZIP to attach to an issue; see the [launcher guide](docs/executable-launcher.md#diagnostics-reports).

Already extracted files belong in `game/disc/PS3_GAME/`, including `PARAM.SFO`
and `USRDIR/EBOOT.BIN`. Decryption produces `USRDIR/EBOOT.ELF`. Set
`PS3_DEV_FLASH` again when launching from a new shell, unless firmware is in
`local/tools/rpcs3/dev_flash`.

The PPU lift is an initial translation; additional function recovery may be
needed before a fresh lift boots or runs correctly.

The executable is `build/haze/HazeRecomp.exe`. Saves live in
`local/state/savedata`, session logs in `local/sessions`, and reusable shaders
in `local/cache/rsx-shaders`. Game assets, generated translations, and build
outputs are ignored by Git. The first launch installs about 4 GB of game data.

Each save is written to a copy and swapped in only once all of its files are
written, so a crash or power loss mid-save leaves the previous save intact.
The save before the latest one is kept next to it with `.bak` added to the
folder name (for example `BLUS30094PROFILEE0080007000.bak`). An interrupted
save is completed or rolled back at the next launch, and a missing or damaged
save is restored from `.bak` automatically. To go back one save by hand, close
the game, rename the current folder away and remove `.bak` from the backup.

## Controls and settings

| Action | Default input |
| --- | --- |
| Move / look | WASD / mouse |
| Fire / zoom | Left / right mouse |
| Reload / use | R / E |
| Jump / crouch | Space / Ctrl |
| Switch weapon | X or mouse wheel |
| Grenade / Nectar or play dead | G / Q |
| Melee | F |
| Menu confirm / back | Enter / Esc (Space / X also work) |
| Open / close pause menu | Esc (in nested menus, goes back one page) |
| Release or recapture mouse | F1 |
| Screenshot | F12 |

Menus also support the pointer: left click selects, right click goes back.
Enter and Esc keep their menu actions regardless of gameplay bindings. Holding
either key across a menu boundary cannot trigger another action. Space remains
jump during gameplay; Enter retains the Start binding outside menus by default.
Bindings accept function, numpad and punctuation keys and separate WheelUp /
WheelDown directions; see [docs/control-settings.md](docs/control-settings.md).
SDL gamepads connect automatically. Game vibration plays on the controller in
use, including PlayStation, Switch and Steam virtual pads, while the game window
has focus. Bindings, mouse sensitivity, controller
options, and startup skipping live in [config/input.ini](config/input.ini)
and reload while running. Action names above assume Haze's default controller
layout; zoom and crouch can be changed from toggle to hold in the game's settings.

**Screenshot** (F12 by default; unbound on controllers, rebindable in Control
Setup) saves the window's current image, as shown, to `Pictures\Haze Recomp`
as a PNG named by date and time. A short notice confirms the file name; it is
not part of the image. Screenshots work during gameplay, menus and movies.

**Settings > Control Setup** opens the PC Control Setup page for bindings, sensitivity,
deadzones, vibration and prompt style. Select a binding to capture an input, review any
conflicts, then **Apply**. **Back** discards edits; **Defaults** requires Apply.
**Game control options** opens the original controller layout and toggle/hold
settings.

**Player Profile** on the main menu shows your current name. Use **Edit profile
name** to type with the keyboard (Enter accepts, Escape cancels), or use **Add
character**, **Delete last character**, and **Clear name** with a controller.
**Apply** saves the name; **Back** discards pending edits. Names use 3–16 ASCII
letters, digits, underscores, or hyphens and must start with a letter. The name
is stored alongside your saves in `player-name.txt`; changing it preserves the
internal profile key, existing save directories, and campaign progression.

The main menu lists **Campaign**, **Multiplayer** and **Settings**, then
**Player Profile**, **Add to Steam** and **Quit to Desktop**. **Add to Steam**
lets you select a local account and confirm registration with the executable
launcher and artwork; close Steam first. The pause menu ends with **Quit to
Main Menu** (the game's own Quit) and **Quit to Desktop**. Quit to Desktop
confirmation defaults to Cancel and waits for active saves and settings before
shutting down.

**Settings > Video Setup** and **Settings > Sound Setup** (also on the pause
menu) open the PC video and sound pages. Changes are staged until **Apply**; **Back** discards
edits. Display changes offer a 15-second **Keep/Revert** confirmation. Render
resolution, render scale and shadow resolution require restarting.

**Render scale** (50–200%) renders at that percentage of the render resolution
and scales the image to the window, for example 75% of an automatic 2560x1440 is
1920x1080. Lower values reduce GPU work at the cost of a softer image; values
above 100% supersample for smoother edges. They don't reduce the game's CPU
work, so they help most when the GPU is the limit. FXAA, sharpening and exposure
apply at the scaled size, before the image is resized to the window, so
sharpening also offsets some of the softness of values below 100%.
Screenshots are taken after resizing, so they match the window whatever the
render scale.

**Graphics card** chooses the GPU that renders Haze: Automatic uses the
high-performance GPU, Power saving prefers integrated graphics, and each
detected GPU is listed by name (a restart applies the change). If the chosen
GPU is missing at launch, Haze uses the automatic choice and says so on screen.
The boot log lists every GPU and reports the one in use, its driver, feature
level, memory and whether it drives the game's display; rendering on a GPU
that doesn't drive the display works, but Windows copies each frame across.

**Variable refresh (tearing)** lets windowed and borderless frames show as
soon as they are ready instead of waiting for Windows' composition, which is
what G-SYNC and FreeSync displays need; on a fixed-refresh display those
frames can tear. Automatic (`tearing = auto`) allows it only when VSync is
Off; On also allows it with Automatic VSync and a frame limit, the usual
setup for a variable-refresh display; Off never allows it. It is never used
with VSync On or in exclusive fullscreen, or where Windows doesn't support
it; the boot log reports which applies.

Sound follows the Windows default output device. Changing the default,
unplugging a headset or resuming from sleep moves it to the current default
within about a second, without restarting; with no output device the game keeps
running silently and picks one up when it appears.

Alternatively, edit [config/graphics.ini](config/graphics.ini), then press **F6** to apply
filtering, FXAA, sharpening, exposure, VSync, variable-refresh, frame-limit, aspect-ratio, character-detail and performance-overlay changes live.
Editing alone does not apply changes; the window title reports the reload result.
Display mode, monitor, window size, render resolution, render scale and shadow
resolution changes made in the file require restarting. If the saved monitor
isn't connected, the game starts on the primary monitor and says so.

The Video page offers **Performance overlay** (Off / Compact / Expanded) and
**Overlay position** (four corners). **F7** cycles modes during gameplay or menus
and saves the preference. Compact is a tiny, single-line presentation FPS counter
with a text shadow. Expanded adds mean presentation interval, guest flips (not
simulation rate), draw packets per guest frame,
cached textures, and process working-set RAM. CPU/GPU timings are marked N/A
because the normal renderer does not expose reliable per-frame measurements.
Launch overrides remain in effect after reloading.

**Character detail** defaults to **Full**: soldiers and other characters keep
their highest-detail models at every distance instead of switching to the
game's lower-detail models a short distance away. **Original** restores the
game's distance-based character detail (`character_detail = original`, or
`HAZE_CHARACTER_DETAIL=original` for one run). Props and level geometry keep
their original detail levels. See [character detail](docs/character-detail.md).

**Field of view** defaults to **Original**, the game's 60° vertical view (91°
horizontal at 16:9). 65-90 widens it, applying live (`field_of_view = 80`, or
`HAZE_FIELD_OF_VIEW=80` for one run): 70 is 102° horizontal at 16:9, 80 is 112°
and 90 is 121°. The held weapon, arms and visor HUD keep the game's look, and
weapon zoom keeps its magnification relative to the wider view. See
[field of view](docs/field-of-view.md).

**Aspect ratio** defaults to **Keep 16:9**: the game's 16:9 image keeps its
proportions in any window shape, with black bars on ultrawide, 16:10, portrait
or resized windows (`aspect_ratio = fit`). **Stretch to fill** fills the window
instead (`aspect_ratio = stretch`, or `RSX_ASPECT_RATIO=stretch` for one run).
Movies follow the same setting, and menu mouse input maps to the image area.

Defaults are borderless with a 30 FPS cap, rendering at the largest 16:9 size
that fits the monitor's desktop resolution. On a GPU with little memory for
that size, automatic render resolution steps down (to 2160p, 1800p, 1440p,
1080p, 900p, then 720p) until Haze's estimated use, including render scale
and shadow size, is within four fifths of the GPU's memory budget; the boot
log says what it chose and why. An explicit render resolution is never
changed, only reported if it looks too large. Budgets change with other
programs' use, and fitting in memory doesn't promise a frame rate. If use
exceeds the budget while playing, a notice suggests lowering render
resolution or render scale.
Override resolution for one run with
`.\scripts\play.ps1 -RenderResolution 1920x1080`.

## Development

Run regression checks with `.\scripts\build.ps1 -Test`, or use
`-RuntimeOnly -Test` for checks without building the game executable.
For a bounded diagnostic run, use `.\scripts\run.ps1 -Seconds 90`;
logs and captures go to `local/runs`.

See the [script guide](scripts/README.md) for diagnostics, microbenchmarks,
build internals and command migrations.

Worktrees can reuse a prepared checkout's SDK, Python environment, generated
translations, and game assets while keeping their own builds and logs:

```powershell
.\scripts\build.ps1 -SharedRoot 'C:\path\to\haze-recomp'
.\scripts\play.ps1 -SharedRoot 'C:\path\to\haze-recomp'
```

Use `-SdkRoot` on the build command to select a separate SDK checkout.
The native build downloads a pinned shared LGPL FFmpeg package for movie
decoding. `-FFmpegRoot` selects an unpacked development package for offline
builds. See [movie playback](docs/movie-playback.md) for formats and validation.

## Experimental browser build

The Wasm64/WebGL2 build supports menus and opening-scene gameplay, but remains
slow and experimental. After preparing the game and translations above, install
Emscripten and run:

```powershell
py -3 scripts/bootstrap-wasm.py
.\scripts\build-wasm.ps1 -Emsdk 'C:\path\to\emsdk'
py -3 scripts/serve-wasm.py --firmware-dir 'C:\path\to\dev_flash'
```

Open <http://127.0.0.1:8085/> in a 64-bit Chromium browser. The build requires
shared memory and about 8 GiB of addressable linear memory; the local server
provides the required isolation headers. Click to enable sound and fullscreen;
F1 releases the mouse. Add `?debug=1` for controls and logs. Browser saves use
IndexedDB, separately from native saves. Browser network play is not implemented.
Native FFmpeg movie playback is not part of the experimental browser build.

Use `scripts/playtest-wasm.py --profile-after 30` with your normal playtest
arguments to record worker CPU profiles. Summarize a run with
`py -3 scripts/diagnose.py browser-cpu local/wasm-tests/<run>`.
The report ranks self samples per worker and shows callers from leaf to root;
`--top`, `--stack-depth`, and `--json` control the output. It also accepts raw
Chromium `.cpuprofile` files. Counts are samples, not elapsed time; idle and wait
functions remain visible, and workers are reported separately.

## License

The port scaffold derives from ps3recomp's MIT-licensed template; see
[LICENSE](LICENSE). Input prompt artwork is by Kenney; its license is included
in [assets/input-prompts](assets/input-prompts).
Native movie decoding dynamically links FFmpeg under LGPLv3. Its license and
documentation are installed under `share/ffmpeg`; the matching shared libraries
remain replaceable beside the executable.
