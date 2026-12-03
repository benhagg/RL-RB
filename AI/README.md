# Retro Bowl Field Lab

A local dashboard for recording Retro Bowl gameplay data. It does not train or control an AI yet.

## Run

From PowerShell in the `AI` folder:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open <http://localhost:8000>. In the game's Chrome DevTools Console, select the game frame and paste the full contents of `inject.js`. Allow loopback access if prompted, then click **Start recording** in the dashboard. Repeat the paste after reloading the game or updating the snippet.

```js
RetroBowlTelemetry.status() // Check the connection and player count
RetroBowlTelemetry.stop()   // Stop the snippet
```

The dashboard displays and downloads recorded frames from `retrobowl_frames.jsonl`. Frames include inputs, game state, player and ball coordinates, and raw player animation values. The field view is approximate; game data may be missing outside a match or in other game builds.

## Player ratings

Copy an exported save to `AI/savedata.ini`. The server automatically extracts offensive player ratings into a versioned JSON file in `rosters/`. New recordings reference the active snapshot. Replace the save when ratings or the roster change, and keep the roster snapshots with the dataset. Matching recorded players to roster entries by name and role is a separate step.

## Inspect animation states

Paste `observe_ol.js` into the game frame to watch linemen's animation values change. When finished:

```js
OLStateObserver.stop()
OLStateObserver.copy()
```
