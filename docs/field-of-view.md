# Field of view

Haze's player view is 60° vertically (91.5° horizontally at 16:9). The Video
setting **Field of view** (`field_of_view` in `config/graphics.ini`, override
`HAZE_FIELD_OF_VIEW`) replaces it:

- `original` (default) keeps the game's camera.
- `50`-`90` is the vertical field of view in degrees. The menu offers 65-90
  in steps of 5; 70 is 102° horizontal at 16:9, 80 is 112° and 90 is 121°.

The setting applies live from the Video page or an F6 reload. The world, its
culling and shadows widen; the held weapon and arms, the visor frame and the
visor elements (compass, health and nectar bars) keep the game's look.

## Scaling

Every perspective angle the game builds is scaled through the tangent of its
half-angle: `new = 2 atan(tan(game / 2) * k)` with
`k = tan(setting / 2) / tan(30°)`. The normal 60° view becomes the setting,
and narrower views (weapon zoom, the x2.5 scope) keep their magnification
relative to the wider view. Every widened projection's x/y terms shrink by
exactly `k`, which the two restorations below undo.

## Where the game builds its projections (BLUS30094 01.00)

| Guest code | What it builds | With the setting |
| --- | --- | --- |
| `00684CB0`, view update | Each view object V with `V+4A0 == 1` gets its projection at `V+360` from the angle `V+54`, near `V+4B0` and far `V+4B4` (builder `00689550`); `V+420` = view x projection, which `00684420` turns into the culling frustum | Widened: the only read of `V+54` there is scaled (`scripts/patches/patch_field_of_view.py`). |
| `0013DF58`, visor model | Its own projection from `V+54` with near/far `k_visorClipMinZ`/`k_visorClipMaxZ` | Unchanged, so the visor frame stays put. |
| `0013E830`, visor elements | Pushes the matrices and draws the compass, health and nectar elements (`000CF6F8`) with the current projection, then pops | The current projection (slot `013F78F0`, the matrix-stack table at TOC-`7BF8`) gets the game's x/y scale back for that draw only (`scripts/patches/patch_field_of_view_visor.py`). |

The renderer draws the held weapon and arms with the player's projection
inside a near depth layer: the viewport depth range is `[0, 0.0024]`, the world
`[0.0026, 1]`. The SDK's live renderer multiplies clip x/y of draws whose depth
range ends at or below 1/128 by `k` (`rsx_live_draw_set_near_layer_scale`,
`libs/video/rsx_near_layer.h`), which restores exactly what the game drew. The
2D HUD (ammunition, grenades, objectives, prompts, scope overlay) is
orthographic and unaffected.

## Checks

`tests/test_field_of_view_patch.py` audits both guest patches against the
audited function bodies and runs the scaling, zoom ratio and visor
restoration; `tests/test_haze_graphics.cpp` covers parsing, startup and live
application. Captured in game at 75 and 90 in later combat (hip view, grenade
throw, x2.5 scope) and on the carrier deck at 90 with the camera tilting; the
default setting still matches the deck visual-check references.
