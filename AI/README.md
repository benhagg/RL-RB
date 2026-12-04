# Retro Bowl Field Lab

A local dashboard for recording Retro Bowl data and training a small running DQN.

## Running agent goal

The browser controller clicks the running back automatically. When enabled, the
running DQN chooses wait or a 150 ms W/A/S/D tap. Its normalized state includes
all 22 players, relative position and velocity, role, animation, and game
context. A small CPU neural net maps 905 inputs through two 64-unit layers to
five action values. Once it has 32 saved transitions, it trains from replay
batches after each completed play.
When the server first initializes the shared model, recorded plays with WASD
events and known outcomes are converted to offline transitions for pretraining.
Rewards: net yards gained minus 3. Touchdowns
add 10, interceptions cost 10, and fumbles cost 20. Failed fourth downs get the
yardage reward without an extra turnover penalty.
Frames include the raw touchdown counter; `reward_from_play` uses its increase
between the start and end of a play for the touchdown reward and treats the
ending distance as zero when a touchdown is scored.
The running agent is enabled by default. In `browser_control.py`, use `ai stop`
for manual control, `ai start` to resume, or `ai status` to see progress. Early actions are exploratory and
may be random. The model checkpoint is saved in `models/running_dqn_v2.pt`;
completed online transitions are appended to `data/running_replay_v2.jsonl`;
past gameplay examples are stored in `data/running_demonstrations_v2.jsonl`.
Run `python train_running_dqn.py` from this folder to import current logs and
pretrain without opening Chrome.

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
The controller records explicit `click_rb` and `tap` actions, including model
decisions. Inputs immediately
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
Its terminal supports `click rb`, `tap w`, `tap a`, `tap s`, `tap d`, and
`ai start`, `ai stop`, `ai status`.
The controller automatically chooses to play another down on the observed punt
and end-of-half field-goal prompts.
It also attempts to click the running back when the observed pre-play conditions
indicate your offense is ready. The running agent stays enabled until `ai stop`.

## Multiple instances

Start the dashboard server with one Uvicorn worker, then run this in another
PowerShell terminal from the `AI` folder to start five instances:

```powershell
$controllers = 1..5 | ForEach-Object {
    $start = [System.Diagnostics.ProcessStartInfo]::new()
    $start.FileName = (Get-Command python).Source
    $start.Arguments = "browser_control.py --instance game$_"
    $start.WorkingDirectory = (Get-Location).Path
    $start.UseShellExecute = $false
    $start.RedirectStandardInput = $true
    $start.CreateNoWindow = $true
    [System.Diagnostics.Process]::Start($start)
}
```

To stop all five controllers from the same terminal:

```powershell
$controllers | ForEach-Object { $_.StandardInput.WriteLine("quit") }
```

Each instance has its own browser profile and loads `savedata.ini`. They all
train the server's shared model and record to the shared logs.

## Scratch tools

Temporary input and scoring observers are in `scratch/`.
