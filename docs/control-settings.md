# Controls settings

Work in progress for #23, stacked on the native settings infrastructure in
#58. **Settings > Control Setup** opens the PC Control Setup page. The pause menu references
the same retail page; running that route during gameplay remains an acceptance
check.

The page lists keyboard movement, mouse look, all sixteen emulated controller
buttons, controller movement/look axes, mouse sensitivity and inversion,
controller deadzones and trigger threshold, controller look inversion,
vibration and its intensity, prompt family and an optional SDL mapping file.
Action names describe Haze's Default layout. **Game control options** opens
the original page for its controller layouts, toggle aim/crouch and other game
preferences, discarding unapplied PC edits. Those game preferences can further
change the actions or inversion associated with the emulated buttons and sticks.

## Editing

Select a binding, release held inputs, then press a key, mouse button or
controller input. Review the captured input before staging it. Controller
button rows accept buttons, axis directions and hats; movement/look rows
capture full axes. **Unbind** stages None. Escape or Cancel leaves the old
binding in place. Losing focus cancels capture and its review dialog; losing
the selected controller cancels an active controller capture.

Duplicate sources offer **Keep both**, **Replace others** or **Cancel**.
Replace others unbinds the conflicting actions. Keyboard comparisons ignore
case; controller comparisons resolve named and raw sources through the active
controller's SDL mapping. Buttons, hat directions, inverted axes and split
axis ranges are compared by their physical source. A movement/look axis overlaps
either direction of that axis. Warnings reflect the current controller; another
device can have a different mapping. Unmapped devices use their raw sources.
If Select, Back or Defaults share a physical input, menu recovery uses the
standard navigation bindings. If a custom SDL mapping aliases those standard
buttons too, recovery uses separate raw buttons and labels them accordingly.

**Apply** validates and saves to the same input.ini selected at startup, then
reloads the actual input mapper immediately. **Back** discards unapplied edits;
**Defaults** stages the shipped defaults and also requires Apply. The writer
preserves unrelated sections, comments and unknown settings, rejects duplicate
managed keys/sections, checks for edits made elsewhere, and writes and flushes a
temporary sibling before replacing the destination. A failed write leaves the
previous settings active. Reopen Controls after an external edit conflict.

The page displays the selected controller's name and explains unrecognized
devices. SDL mapping files use the gamecontrollerdb text format; relative paths
are resolved beside input.ini. A basic format/readability check precedes Apply.
New mappings load immediately, but clearing or replacing a file requires a
restart to discard mappings SDL has already loaded. Raw input bindings remain
available for devices with no SDL gamepad mapping.

Launch options still apply: `HAZE_INPUT=keyboard` disables the controller
backend and capture; `HAZE_INPUT=controller` disables gameplay keyboard/mouse
input. Relaunch in automatic input mode to use both. These overrides do not
change the saved bindings.

## Input and prompts

Keyboard names include A-Z, 0-9, Space, Enter, Tab, Shift, Ctrl, Alt, arrows,
Backspace, Delete, Insert, Home, End, PageUp, PageDown, F2-F12 except F6/F7,
Num0-Num9, NumMultiply, NumAdd, NumSubtract, NumDecimal, NumDivide, Semicolon,
Equals, Comma, Minus, Period, Slash, Grave, LeftBracket, Backslash,
RightBracket, Apostrophe, Mouse1-Mouse5, WheelUp and WheelDown. One table in
`port/haze_input_key.h` defines these names for parsing, display and prompts.

Numpad keys bind separately from the main-row digits and symbols. Windows
reports numpad digits only while Num Lock is on; otherwise they arrive as Home,
End, arrows, Insert and Delete and act as those bindings. Numpad Enter is
Enter. Punctuation names are Windows virtual keys named after the US layout;
another layout may put them on different physical keys or characters.

WheelUp and WheelDown are separate one-report pulses while gameplay owns the
mouse. Scrolling during capture binds a wheel direction. A wheel direction that
no action uses keeps the original Circle (switch weapon) pulse, so older
input.ini files keep their wheel behavior. Menus still use the wheel for
scrolling.

Prompts use the Kenney PNG for each key. Keys without one, such as numpad
digits, get a generated keycap label instead of a blank prompt.

Screenshot is a PC action rather than a game button: F12 by default on the
keyboard and unbound on controllers (`misc1` is the Share/Capture button on
controllers that have one). A press saves the presented window image, after
aspect fitting and before the performance overlay and notices, to
`Pictures\Haze Recomp` (`HAZE_SCREENSHOT_DIR` overrides the folder). The copy
reaches the CPU through a fence a frame later and a worker thread encodes the
PNG, so the render thread does not wait; at most two screenshots save at once,
and a press while one is being captured waits for it. A two-line notice shows
the result for four seconds. For scripted runs with the window in the
background, `HAZE_SCREENSHOT_TRIGGER=<file>` takes a screenshot each time that
file appears, and deletes it.

F1 controls mouse capture, F6 reloads graphics settings, and F7 cycles the
performance overlay. These cannot be bound: capture explains the reservation,
and an INI binding to them is logged and disabled.
Escape is reserved for pause during gameplay, Back in menus, and cancelling a
binding capture. An existing INI binding to Escape is logged and only acts on
startup screens. Enter confirms in menus regardless of its gameplay binding.
These menu actions override conflicting button and movement bindings; Space
keeps its default gameplay jump binding. Held Enter/Escape input is suppressed
until release when entering or leaving a menu.

Controller names describe physical positions: south/east/west/north, shoulders,
stick presses, menu buttons, d-pad directions and named SDL axes. Raw sources
use zero-based indices: `raw:b0`, `raw:h0.1` (up; masks 2/4/8 mean right/down/left),
`raw:+a0`, `raw:-a0`, or full `raw:a0`. A negative axis source reverses the axis.
Unrecognized raw controls use a generic controller glyph and a numbered label.

Rows preview their binding with the installed Kenney PNGs. Applied bindings and
device activity also update the normal game prompt atlas. Controller style can
be automatic, Xbox, PlayStation or Switch. Mouse sensitivity spans 0.01-10
degrees per device count; movement/look deadzones and trigger threshold span
0-0.94. Mouse look uses raw motion, independently of stick deadzones. A
dedicated thread reads it as the mouse reports it, so every camera update gets
the movement since the last one at any frame rate; the game window's own
thread waits on the frame limit between presents.
Periscope views such as the beach mortar use the same mouse sensitivity and
inversion, slowed while zoomed in by as much as the game slows the stick.
Vibration intensity spans 0-1.

The PC page retains arrow/Enter/Escape navigation. If controller Confirm, Back
or Defaults is unbound, duplicated with another of those actions, or bound to
an axis, the page uses standard face buttons for navigation and shows those
recovery prompts. Unrecognized devices use buttons 1/2/3. Missing movement
axes similarly retain a settings-only left-stick fallback. Gameplay bindings
are unaffected by this fallback. Applying new bindings requires neutral input
before navigation resumes. The host mapper suppresses gameplay input while
the PC page or capture dialog owns it.

## Motion (shake)

Haze asks the player to shake the SIXAXIS to put out fire, throw a grenade back
or win a knife struggle. The runtime now reports sensor-mode support, so the
game turns its motion input on (`cellPadInfoSensorMode`/`cellPadSetSensorMode`;
before #272 both were unresolved, the game saw "unsupported" and no shake ever
registered). The PC sends SIXAXIS data two ways:

- **Shake** binding: hold it to send a hard 5 Hz shake. `V` on the keyboard;
  unbound on controllers, where any button, axis direction or hat can be bound.
- **Controller motion sensors** (`Motion=1`, the default): a controller with an
  accelerometer, such as a DualShock 4, DualSense or Switch Pro controller,
  reports its own motion and the game reads a physical shake as the original
  did. Its gyro supplies the SIXAXIS yaw word. `Motion=0` ignores the sensors.

A held Shake binding takes precedence over the sensors. Values follow the DS3:
512 is zero on each axis, about 113 counts are one g, and a pad lying flat
reads Y=399. Without a source the runtime reports that rest pose. The game's
prompt atlas has no SIXAXIS glyph, so a shake prompt does not show the bound
key.

## Vibration

The game's `cellPadSetActDirect` motor requests are routed to the selected SDL
controller instead of the SDK's XInput path, so PlayStation, Switch and Steam
virtual pads receive them too. The large motor keeps its 0-255 strength; the
small on/off motor runs at full strength. `RumbleIntensity` scales both and
`Rumble=0` turns vibration off. Effects follow the most recently used
controller and stop on the previous one. They also stop when the controller
disconnects, when another window or a PC overlay page takes input, and on
exit. Requests are refreshed briefly, so motors also stop by themselves if the
window thread stalls. Controllers without motors are ignored.

## Validation and remaining acceptance

Keyboard capture waits for supported keys and mouse buttons to be released;
unsupported lock keys do not hold it in the release step. A regression keeps
Num Lock, Caps Lock and Scroll Lock reported down while releasing a held W,
then verifies that a new binding can be previewed and staged. The previous
all-key scan failed this check.

The same failure reproduced in the combined `bb85443` game: the focused pause
Controls dialog remained at "Release held inputs" after a posted P key. A
concurrent key-state query reported only Num Lock (`0x90`) held. The owned
process exited normally without changing its copied profile. This observation
is separate from verification of the corrected build.

The native build and complete input test runner passed against SDK `8660186`.
Tests exercise the actual settings writer, provider, Win32 procedure, SDL
virtual controllers, host input mapper and Kenney PNG renderer. Coverage
includes keyboard/mouse parsing, controller button/axis/hat capture, neutral
gates, conflict choices, defaults, Apply/reopen, immediate controller remapping,
focus loss, disconnect, raw unmapped devices, prompt families, locked writes,
external edits and preservation of unrelated INI data. The actual Win32 page is
rendered in the harness at 1080p and 4K owner sizes. The existing shared-page
suite also covers other sizes and asynchronous Audio saves.

Native run `local/runs/controls-native-1` opened PC Controls through the game
and changed sensitivity from 0.10 to 0.11. The saved INI and immediate mapper
reload matched. Holding the file against replacement made a subsequent 0.12
Apply fail with its saved hash unchanged. Unrelated prompt/startup settings
were preserved. Native run `controls-native-2` opened **Game control options**,
captured the original Control Setup page with its layout/toggle options, then
reopened PC Controls. Both owned processes exited normally with code 0.

Those native probes used diagnostic pad input and posted window messages;
Windows refused foreground activation. They do not establish physical capture,
visible native-window interaction, gameplay input isolation or immediate
gameplay effects. Harness focus is injected. Remaining checks include physical
keyboard/mouse/controller binding and hotplug, main and pause navigation,
gameplay use after Apply, full-process restart persistence of new bindings,
Alt-Tab/cancel behavior, controller-only recovery and DPI readability.

The physical alias checks passed with actual SDL virtual devices, including
named/raw face buttons, hats, full/directional/inverted axes, axis-to-button and
button-to-axis mappings, mapping reloads, and unmapped hardware. The Win32 UI
fixture captured a named binding conflicting with a stored raw source, replaced
the old action, applied it, and verified the mapper output. The full input suite
and native build passed in `local/controls-physical-alias-tests3.log` and
`local/controls-physical-alias-build2.log`. A custom mapping with duplicate
standard face buttons also verified the distinct raw-button recovery path.

Local evidence: `local/controls-release-tests.log`,
`local/controls-release-build.log`, `local/controls-page.bmp`,
`local/controls-capture.bmp`, `local/controls-conflict.bmp`, and
`local/controls-4k.bmp`. Runtime captures and game assets are not committed.
