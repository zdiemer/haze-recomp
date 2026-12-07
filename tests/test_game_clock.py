"""Asset-free check of the game-clock report (scripts/diagnostics/game_clock.py)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'diagnostics'))
from game_clock import summarize

# 60 FPS, game time tracking wall time, with a 4 s freeze (death) in the middle.
rows, game = [], 100.0
for i in range(161):
    wall = i * .25
    if not 20 <= wall < 24 and i:
        game += .25
    rows.append((wall, game, 1000 + int(wall * 60)))
r = summarize(rows)
assert r['fps'] == 60.0 and r['game_over_wall'] == 1.0 and r['frozen_s'] == 4.0, r
assert r['window_min'] == r['window_max'] == 1.0, r
slow = summarize([(i * .25, i * .25 * .5, i * 15) for i in range(161)])  # half-speed simulation
assert slow['game_over_wall'] == .5 and slow['fps'] == 60.0, slow
print('Game clock report: rates, freezes and windows passed.')
