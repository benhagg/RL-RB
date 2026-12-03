/* Paste into the game frame's DevTools Console before the touchdown. */
(() => {
  if (window.TouchdownObserver) window.TouchdownObserver.stop();
  if (typeof window.GetWithArray !== "function") {
    console.error("Select the game frame in DevTools first.");
    return;
  }
  const start = performance.now(), events = [], limit = 5000;
  let previous = null, stopped = false;
  const get = id => Object.values(window.GetWithArray(id) || {}).filter(Boolean);
  const filter = /state|play|snap|start|end|ball|holder|dead|down|yard|scrimmage|possess|drive|touchdown|score|point|goal|clock|time|quarter|run|pass|intercept|turnover|fumble|pick/i;
  const scalar = obj => Object.fromEntries(Object.keys(obj || {})
    .filter(k => filter.test(k))
    .filter(k => obj[k] == null || ["number", "string", "boolean"].includes(typeof obj[k]))
    .map(k => [k, obj[k]]));
  const record = event => { if (events.length < limit) events.push({ ms: Math.round(performance.now() - start), ...event }); };
  function sample() {
    const game = get(105).find(p => p && "gmldown" in p);
    const ballId = window.global?.gmlmaster_ball;
    const ball = typeof ballId === "number" && ballId >= 0 ? get(ballId)[0] : null;
    const scores = game && Array.isArray(game.gmlteam_score) ? [...game.gmlteam_score] : null;
    const current = {
      game: { ...scalar(game), team_scores: scores },
      ball: { ...scalar(ball), id: ball?.id ?? null, x: ball?.x ?? null, y: ball?.y ?? null },
      players: get(107).length
    };
    if (!previous) record({ type: "initial", ...current });
    else {
      for (const group of ["game", "ball"]) {
        const changes = {};
        for (const key of new Set([...Object.keys(previous[group]), ...Object.keys(current[group])])) {
          const before = previous[group][key], after = current[group][key];
          if (JSON.stringify(before) !== JSON.stringify(after)) changes[key] = { before: before ?? null, after: after ?? null };
        }
        if (Object.keys(changes).length) record({ type: "change", group, changes });
      }
      if (previous.players !== current.players) record({ type: "players", count: current.players });
    }
    previous = current;
  }
  const onPointer = e => record({ type: e.type, x: e.clientX, y: e.clientY });
  window.addEventListener("pointerdown", onPointer, true);
  window.addEventListener("pointerup", onPointer, true);
  const timer = setInterval(() => {
    try { sample(); } catch (error) { console.error("Touchdown observer error:", error); stop(); }
  }, 50);
  function stop() {
    if (stopped) return;
    stopped = true;
    clearInterval(timer);
    window.removeEventListener("pointerdown", onPointer, true);
    window.removeEventListener("pointerup", onPointer, true);
    console.log(`Touchdown observer stopped: ${events.length} events${events.length === limit ? " (limit reached)" : ""}.`, events);
  }
  window.TouchdownObserver = {
    stop,
    copy() { copy(JSON.stringify(events, null, 2)); console.log(`Copied ${events.length} events.`); },
    events
  };
  sample();
  console.log("Touchdown observer running. After the score, run TouchdownObserver.stop() and TouchdownObserver.copy().");
})();
