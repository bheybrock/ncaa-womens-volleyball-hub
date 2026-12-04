# Position estimator (S5)

**These are guesses, not measurements.** No public source says where a player really stood, so this tool works out a *likely* court zone for each kill, assist, attack error and service ace.

## Run

```
cd ncaa-volleyball
python3 position_estimator.py run                 # estimate every game in volleyball.db
python3 position_estimator.py report              # writes position_report.html: 10 sampled plays + coverage %
python3 position_estimator.py report --game 6480020 --out my_report.html
```

Results go in the table `play_position_estimates` (created by `migrations/s5_position_estimates.sql`, applied automatically). One row per player action: zone 1-6, front/back row, likely role, a confidence from 0 to 1, and notes.

Zones: 1 = right back (server), 2 = right front, 3 = middle front, 4 = left front, 5 = left back, 6 = middle back.

## How it works (plain version)

1. Volleyball players rotate one spot clockwise every time a team **wins the serve back** (a "side-out"). Because the data lists every point and who won it, we can follow the rotation all set long.
2. The play-by-play gives each team's six starters, but **not in order**. So we try every possible order and score each one: middles should hit from the front row, outsides mostly from the front, a named service ace must be the player in zone 1, the libero never plays front row, and so on. Orders that fit the match better count for more.
3. The confidence for a play is the share of that weighting that agrees on the chosen zone. Many orders fit equally well = low confidence. It is reduced further when substitutions had to be guessed.
4. Each kill/assist/error is mapped to the zone the player held in the rotation when the point was played.

## Assumptions

- Zone = the player's **rotation slot**, not where they actually hit from. Hitters move (a pipe attack from the back row, a middle going wide), so treat it as "which rotation spot they started the rally in".
- Who serves first in a set is unknown; both options are tried and weighted by fit.
- Roles (setter / outside / middle / libero) come from the box score.
- The setter's assists are placed too, but a setter's zone is naturally very uncertain, so those confidences run low.

## Known failure cases

- **Sets 2+ have no real starting lineup.** The data lists the whole squad used, not the six on court. We assume set 1's six start again (confidence is cut by 30%). Coaches often change this.
- **Substitutions only say who comes IN.** We guess who left (same role first). A wrong guess shifts later placements; the notes column shows `sub_guess`.
- **Players seen who are not on our court** get swapped in silently (`implicit_sub`, confidence cut by 40%).
- **Libero:** swaps are not recorded. We assume a libero/defensive specialist replaces a back-row middle and swaps out again when that spot reaches the front row, using a placeholder if the replaced player is unknown (`libero_swap_guess`).
- **Digs cannot be placed:** public play-by-play text has no dig entries (only kills, assists, errors, aces).
- **Team-level lines** such as "Service ace (Team)" and unknown names are skipped; a missing starters line means the team's set is unplaced (`no_lineup`).
- Odd rows (e.g. a kill "from" the hitter herself) have the assist ignored.
- Different formats (6-2 offense, a setter hitting) are not modelled.
