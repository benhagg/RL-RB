/* Paste into the Retro Bowl tab's DevTools Console. */
(() => {
  if (window.RetroBowlTelemetry?.stop) window.RetroBowlTelemetry.stop();

  const ENDPOINT = "ws://localhost:8000/ws";
  let gameWindow = window;
  try {
    const frame = [...document.querySelectorAll("iframe")].find(el => el.contentWindow?.document?.getElementById("canvas"));
    if (frame) gameWindow = frame.contentWindow;
  } catch { /* Cross-origin frames need the snippet run in their DevTools context. */ }
  const inputWindow = gameWindow;
  const keys = Object.create(null);
  const mouse = { x: 0, y: 0, down: false };
  let socket;
  let timer;
  let stopped = false;
  let lastFrame = null;
  let lastReaderError = null;
  let readerMode = "built-in";
  let previousPositions = new Map();
  let previousTime = performance.now();
  const pendingEvents = [];
  const queueEvent = event => {
    if (pendingEvents.length >= 500) pendingEvents.shift();
    pendingEvents.push({ t: Number(performance.now().toFixed(1)), ...event });
  };

  // GameMaker object 105 is the match controller in the inspected build.
  // Its scrimmage value gives distance to the opponent's goal.
  let readGame = () => {
    if (typeof gameWindow.GetWithArray !== "function") return {};
    const game = Object.values(gameWindow.GetWithArray(105) || {})
      .find(inst => inst && "gmldown" in inst);
    if (!game) { previousPositions.clear(); previousTime = performance.now(); return {}; }
    const lookup = id => Object.values(gameWindow.GetWithArray(id) || {}).filter(Boolean);
    const players = lookup(107);
    const offenseIds = new Set(lookup(108).map(player => player.id));
    const defenseIds = new Set(lookup(109).map(player => player.id));
    const ball = gameWindow.global?.gmlmaster_ball != null
      ? lookup(gameWindow.global.gmlmaster_ball)[0] : null;
    const now = performance.now();
    const elapsed = (now - previousTime) / 1000;
    const currentPositions = new Map();
    const positionRoles = { 1: "QB", 2: "RB", 3: "TE", 4: "WR" };
    const entities = players.filter(p => Number.isFinite(p.x) && Number.isFinite(p.y)).map(p => {
      const last = previousPositions.get(p.id);
      currentPositions.set(p.id, { x: p.x, y: p.y });
      const labelRole = typeof p.gmlpos_name === "string" ? p.gmlpos_name.match(/\[([A-Z]+)\]/)?.[1] : null;
      return {
        id: p.id,
        role: labelRole || positionRoles[p.gmlposition] || "UNKNOWN",
        position_code: p.gmlposition ?? null,
        gmlanim: p.gmlanim ?? null,
        animation_state: p.gmlanim ?? null,
        side: offenseIds.has(p.id) ? "offense" : defenseIds.has(p.id) ? "defense" : "unknown",
        name: p.gmlpos_name || null,
        x: p.x, y: p.y,
        vx: last && elapsed > 0 ? (p.x - last.x) / elapsed : null,
        vy: last && elapsed > 0 ? (p.y - last.y) / elapsed : null,
        has_ball: ball ? p.id === ball.gmlholder : null,
        coordinate_space: "game_world"
      };
    });
    if (ball && Number.isFinite(ball.x) && Number.isFinite(ball.y)) {
      const last = previousPositions.get(ball.id);
      currentPositions.set(ball.id, { x: ball.x, y: ball.y });
      entities.push({ id: ball.id, role: "BALL", x: ball.x, y: ball.y,
        z: ball.gmlheight ?? null, holder_id: ball.gmlholder ?? null,
        vx: last && elapsed > 0 ? (ball.x - last.x) / elapsed : null,
        vy: last && elapsed > 0 ? (ball.y - last.y) / elapsed : null,
        coordinate_space: "game_world" });
    }
    previousPositions = currentPositions;
    previousTime = now;
    return {
      game_state: {
        down: game.gmldown ?? null,
        yards_to_go: game.gmlyards ?? null,
        yard_line: Number.isFinite(game.gmlscrimmage) ? Math.round((50 - game.gmlscrimmage) * 10) / 10 : null,
        phase: game.gmlstate == null ? null : `state ${game.gmlstate}`,
        possession: game.gmlpossession ?? null,
        drive_direction: game.gmldrivedir ?? null,
        running_play: game.gmlrunning_play == null ? null : Boolean(game.gmlrunning_play),
        passing_play: game.gmlpassing_play == null ? null : Boolean(game.gmlpassing_play),
        ball_state: ball?.gmlstate ?? null,
        ball_dead: ball?.gmlis_dead == null ? null : Boolean(ball.gmlis_dead),
        touchdowns: game.gmltouchdowns ?? null,
        snaps: game.gmlsnaps ?? null,
        distance_to_goal: Number.isFinite(game.gmlscrimmage) ? 50 - game.gmlscrimmage : null
      },
      entities
    };
  };

  const connect = () => {
    if (stopped) return;
    try {
      socket = new WebSocket(ENDPOINT);
      socket.onopen = () => console.info("Retro Bowl telemetry connected to", ENDPOINT);
      socket.onclose = () => { if (!stopped) setTimeout(connect, 1000); };
      socket.onerror = () => socket.close();
    } catch { setTimeout(connect, 1000); }
  };

  const ignoredKeys = new Set(["MetaLeft", "MetaRight", "AltLeft", "AltRight"]);
  const onKeyDown = e => { const key = e.code || e.key; if (!ignoredKeys.has(key)) { keys[key] = true; if (/^Key[WASD]$/.test(key)) queueEvent({ type: "key_down", key, repeat: e.repeat, trusted: e.isTrusted }); } };
  const onKeyUp = e => { const key = e.code || e.key; if (!ignoredKeys.has(key)) { keys[key] = false; if (/^Key[WASD]$/.test(key)) queueEvent({ type: "key_up", key, trusted: e.isTrusted }); } };
  const onPointerMove = e => { mouse.x = e.clientX; mouse.y = e.clientY; };
  const onPointerDown = e => { onPointerMove(e); mouse.down = true; queueEvent({ type: "pointer_down", x: e.clientX, y: e.clientY, button: e.button, trusted: e.isTrusted }); };
  const onPointerUp = e => { onPointerMove(e); mouse.down = false; queueEvent({ type: "pointer_up", x: e.clientX, y: e.clientY, button: e.button, trusted: e.isTrusted }); };
  const onBlur = () => { mouse.down = false; for (const k of Object.keys(keys)) keys[k] = false; };
  inputWindow.addEventListener("keydown", onKeyDown, true);
  inputWindow.addEventListener("keyup", onKeyUp, true);
  inputWindow.addEventListener("pointermove", onPointerMove, true);
  inputWindow.addEventListener("pointerdown", onPointerDown, true);
  inputWindow.addEventListener("pointerup", onPointerUp, true);
  inputWindow.addEventListener("blur", onBlur);

  const clean = value => value && typeof value === "object" ? value : {};
  const sendFrame = () => {
    if (stopped || !socket || socket.readyState !== WebSocket.OPEN) return;
    let source = {};
    try { source = clean(readGame()); lastReaderError = null; } catch (error) { lastReaderError = String(error); }
    const state = clean(source.game_state);
    const entities = Array.isArray(source.entities) ? source.entities.filter(e => e && typeof e === "object") : [];
    const inputEvents = pendingEvents.splice(0);
    const frame = {
      t: Number(performance.now().toFixed(1)),
      model_version: ["v2", "v3"].includes(window.__retroBowlModelVersion) ? window.__retroBowlModelVersion : null,
      game_state: {
        down: state.down ?? null,
        yards_to_go: state.yards_to_go ?? null,
        yard_line: state.yard_line ?? null,
        phase: state.phase ?? null,
        possession: state.possession ?? null,
        drive_direction: state.drive_direction ?? null,
        running_play: state.running_play ?? null,
        passing_play: state.passing_play ?? null,
        ball_state: state.ball_state ?? null,
        ball_dead: state.ball_dead ?? null,
        touchdowns: state.touchdowns ?? null,
        snaps: state.snaps ?? null,
        distance_to_goal: state.distance_to_goal ?? null
      },
      inputs: { keys: { ...keys }, mouse: { ...mouse }, events: inputEvents },
      entities
    };
    lastFrame = frame;
    try { socket.send(JSON.stringify(frame)); } catch { pendingEvents.unshift(...inputEvents); if (pendingEvents.length > 500) pendingEvents.splice(0, pendingEvents.length - 500); }
  };

  connect();
  timer = setInterval(sendFrame, 50);
  window.RetroBowlTelemetry = {
    stop() {
      stopped = true;
      clearInterval(timer);
      inputWindow.removeEventListener("keydown", onKeyDown, true);
      inputWindow.removeEventListener("keyup", onKeyUp, true);
      inputWindow.removeEventListener("pointermove", onPointerMove, true);
      inputWindow.removeEventListener("pointerdown", onPointerDown, true);
      inputWindow.removeEventListener("pointerup", onPointerUp, true);
      inputWindow.removeEventListener("blur", onBlur);
      if (socket) socket.close();
      console.info("Retro Bowl telemetry stopped.");
    },
    status() {
      let playerCount = null;
      let matchFound = false;
      let lookupError = null;
      try {
        if (typeof gameWindow.GetWithArray === "function") {
          playerCount = Object.values(gameWindow.GetWithArray(107) || {}).length;
          matchFound = Object.values(gameWindow.GetWithArray(105) || {}).some(inst => inst && "gmldown" in inst);
        }
      } catch (error) { lookupError = String(error); }
      return {
        version: "player-entities-1",
        frame: gameWindow.location.href.split("?")[0],
        socket: stopped ? "stopped" : ["connecting", "open", "closing", "closed"][socket?.readyState] ?? "unavailable",
        reader: readerMode,
        gameMakerAvailable: typeof gameWindow.GetWithArray === "function",
        matchFound,
        playerCount,
        lastSentEntityCount: lastFrame?.entities.length ?? null,
        lastReaderError,
        lookupError
      };
    },
    noteAction(action, key = null, source = "controller") {
      if (action !== "click_rb" && action !== "tap" && action !== "wait") throw new Error("Unknown action");
      if (action === "tap" && !["w", "a", "s", "d"].includes(key)) throw new Error("Invalid tap key");
      if (source !== "controller" && source !== "model" && source !== "model_v2" && source !== "model_v3") throw new Error("Invalid action source");
      queueEvent({ type: "action", action, key, source });
    },
    // Plug in game variables without editing the rest of the snippet.
    setReader(fn) { if (typeof fn === "function") { readGame = fn; readerMode = "custom"; } }
  };
  console.info("Retro Bowl telemetry connecting. Input target:", inputWindow === window ? "current frame" : "same-origin game iframe", "Use RetroBowlTelemetry.setReader(() => ({ game_state: {...}, entities: [...] })) to map game variables; stop with RetroBowlTelemetry.stop().");
})();
