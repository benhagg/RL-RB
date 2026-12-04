# Game logic

## Continue the drive

Choose to run another play when the game offers the option to go for it on
fourth down or at the end of a half in field-goal range. One observed click was
at canvas position `(449.6, 616.2)` on a `1280 × 720` canvas. Another capture
showed a `4th down` button and `Play 4th down or punt?` prompt. End-of-half
captures showed `1st down` through `4th down` buttons paired with `Field Goal`.
The browser controller selects the observed play option on these prompts.

The same prompt contains a `Punt` button. One observed punt click was at
`(807.2, 640)` on a `1280 × 720` canvas. The current policy chooses fourth
down instead of punting.

On an observed turnover on downs, `gmlscrimmage` stayed unchanged at the dead
ball, then updated when possession changed about 3.35 seconds later. At that
point the spot was in the new team's perspective. Convert the new distance to
the original offense's goal with `100 - distance_to_goal` before calculating
yards gained.

## Bullet-throw instruction

The `BULLET THROW!` notification has a `Continue` button. The controller
dismisses this specific notification using the observed click position.

## Quarter and game screens

Observed quarter, halftime, and game-over screens have `gmlstate == 1`,
`gmlcomm_stage == 13`, and `gmlcomm_proceed == false`. Their `gmlcomm_txt` values
are `End of 1st quarter`, `End of 1st half`, `End of 3rd quarter`, and
`Game over`. The controller clicks the observed Continue/Kick Off screen and
checks that it advances.

The initial kickoff screen uses `gmlcomm_stage == 0`, `gmlcomm_txt == "GET READY!"`,
and a `Kick Off` button. The controller continues that screen as well.

## Point after touchdown

`down == 6` indicates a point-after attempt. In the observed game build:

| Down | Distance | Yard line | Attempt |
|---|---:|---:|---|
| 6 | 2 | 15 | Kick for one point |
| 6 | 2 | 2 | Run a play for two points |

The observed choice prompt says `1 or 2 point conversion?` and has `1 pt` and
`2 pt` buttons. The controller selects `2 pt` for running-play training; its
click position is inferred from the shared button layout and needs verification.
