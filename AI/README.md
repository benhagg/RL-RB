# Retro Bowl Field Lab

A local dashboard for recording Retro Bowl gameplay data. Model training and control are future work.

## Running agent goal

The planned agent clicks the running back to start a run, then uses WASD to
control the runner. `reward.py` calculates yards gained as the start distance to
goal minus the end distance. The reward is one point per net yard gained
plus 10 points per touchdown. Negative yardage reduces the reward. A controller
and play-outcome detection are still needed to apply it automatically.
Frames include the raw touchdown counter; `reward_from_play` uses its increase
between the start and end of a play for the touchdown reward and treats the
ending distance as zero when a touchdown is scored.
Interceptions and lost fumbles are −10; a failed fourth-down attempt is −5.

## Passing agent goal

Train a separate passing agent after the running agent. It will control the play
until a receiver catches the ball, then hand control to the running agent.

## Run

From PowerShell in the `AI` folder:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open <http://localhost:8000>. Recording starts automatically with the server; use the dashboard to pause or resume it. In the game's Chrome DevTools Console, select the game frame and paste the full contents of `inject.js`. Allow loopback access if prompted. Repeat the paste after reloading the game or updating the snippet.

When recording, the server saves live running plays and passes, plus the first
dead-ball frame. In the inspected pass trace, ball states 1, 2, and 3 indicate
aiming or a pass in progress; this fallback is provisional. Other frames are
still shown live but are not saved. These fields depend on the inspected game
build; if they are unavailable, no frames are saved.

Play summaries are appended to `data/retrobowl_plays.jsonl` after the touchdown or
the later snap and scrimmage update. Their `play_id` links to recorded frames.
Summaries include yards and reward when the outcome is identifiable. Detected
turnovers receive a fixed penalty without requiring yardage; the result records
whether the start was observed. Interrupted plays, unclassified possession
changes, and conversion attempts are marked incomplete. Both files are saved automatically.
Disconnected streams do not add incomplete play results.
Clearing frames does not clear play results.

Frames contain timestamped WASD and pointer events as well as input snapshots.
The controller additionally records explicit `click_rb` and `tap` actions with
source `controller`; a future model can record its own decisions with
`RetroBowlTelemetry.noteAction(action, key, 'model')`. Inputs immediately
before play start are attached to the first saved frame as `pre_play_events`.

```js
RetroBowlTelemetry.status() // Check the connection and player count
RetroBowlTelemetry.stop()   // Stop the snippet
```

The dashboard displays recorded frames from `data/retrobowl_frames.jsonl`. Frames include inputs, game state, player and ball coordinates, and raw player animation values. The field view is approximate; game data may be missing outside a match or in other game builds.

## Player ratings

Copy an exported save to `AI/savedata.ini`. The server automatically extracts offensive player ratings into a versioned JSON file in `rosters/`. New recordings reference the active snapshot. Replace the save when ratings or the roster change, and keep the roster snapshots with the dataset. Matching recorded players to roster entries by name and role is a separate step.

`browser_control.py` also loads `AI/savedata.ini` into the game site's
`RetroBowl.0.savedata.ini` localStorage key each time it starts, replacing that
key in its separate Chrome profile, and automatically injects `inject.js` into
the game page. Start the dashboard server first to receive telemetry.
Its terminal supports `click rb` and
`tap w`, `tap a`, `tap s`, or `tap d`.
The controller automatically chooses to play another down on the observed punt
and end-of-half field-goal prompts.
It also attempts to click the running back when the observed pre-play conditions
indicate your offense is ready. It does not choose WASD actions yet.

## Scratch tools

Temporary input and scoring observers are in `scratch/`.
