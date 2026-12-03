/* Paste into the game frame's DevTools Console. Experimental synthetic input. */
(() => {
  window.RBControl?.stop();
  const canvas = document.querySelector("canvas");
  if (!canvas) {
    console.error("Select the game frame containing the canvas before pasting control.js.");
    return;
  }

  const keys = new Set();
  const allowed = { KeyW: "w", KeyA: "a", KeyS: "s", KeyD: "d" };
  let stopped = false;
  let flicking = false;

  function position(x, y) {
    if (!Number.isFinite(x) || !Number.isFinite(y) || x < 0 || y < 0 || x > canvas.width || y > canvas.height)
      throw new RangeError(`Coordinates must be inside the canvas (${canvas.width} x ${canvas.height}).`);
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) throw new Error("The game canvas is not visible.");
    return { clientX: rect.left + x * rect.width / canvas.width, clientY: rect.top + y * rect.height / canvas.height };
  }

  function pointer(type, point, buttons) {
    const options = { ...point, bubbles: true, cancelable: true, composed: true, button: 0, buttons, view: window };
    if (window.PointerEvent) canvas.dispatchEvent(new PointerEvent(`pointer${type}`, { ...options, pointerId: 1, pointerType: "mouse", isPrimary: true }));
    canvas.dispatchEvent(new MouseEvent(`mouse${type}`, options));
  }

  function cameraView() {
    const first = value => Array.isArray(value) ? value[0] : value;
    const camera = first(window.view_camera ?? window.g_pBuiltIn?.view_camera);
    if (camera != null && typeof window.camera_get_view_x === "function" &&
        typeof window.camera_get_view_y === "function" && typeof window.camera_get_view_width === "function" &&
        typeof window.camera_get_view_height === "function") {
      const view = { x: window.camera_get_view_x(camera), y: window.camera_get_view_y(camera),
        width: window.camera_get_view_width(camera), height: window.camera_get_view_height(camera) };
      if (Object.values(view).every(Number.isFinite) && view.width > 0 && view.height > 0) return view;
    }
    const builtIn = window.g_pBuiltIn || {};
    const view = { x: first(window.view_xview ?? builtIn.view_xview), y: first(window.view_yview ?? builtIn.view_yview),
      width: first(window.view_wview ?? builtIn.view_wview), height: first(window.view_hview ?? builtIn.view_hview) };
    if (Object.values(view).every(Number.isFinite) && view.width > 0 && view.height > 0) return view;
    throw new Error("Game camera view is not exposed through the expected API. Run RBControl.diagnostics() and share the result.");
  }

  function runningBack() {
    if (typeof window.GetWithArray !== "function") throw new Error("GameMaker instance lookup is unavailable in this frame.");
    const players = Object.values(window.GetWithArray(108) || {}).filter(p => p && p.gmlposition === 2 && Number.isFinite(p.x) && Number.isFinite(p.y));
    if (players.length !== 1) throw new Error(`Expected one offensive running back; found ${players.length}.`);
    return players[0];
  }

  async function clickRunningBack() {
    if (stopped) throw new Error("Control bridge is stopped.");
    if (flicking) throw new Error("A pointer action is already in progress.");
    const player = runningBack(), view = cameraView();
    const x = (player.x - view.x) / view.width * canvas.width;
    const y = (player.y - view.y) / view.height * canvas.height;
    const point = position(x, y);
    canvas.focus();
    flicking = true;
    try {
      pointer("down", point, 1);
      await new Promise(resolve => setTimeout(resolve, 70));
    } finally {
      pointer("up", point, 0);
      if (!stopped) canvas.dispatchEvent(new MouseEvent("click", { ...point, bubbles: true, cancelable: true, composed: true, button: 0, buttons: 0, view: window }));
      flicking = false;
    }
    console.info("Sent synthetic click to running back:", { id: player.id, world: { x: player.x, y: player.y }, canvas: { x, y }, view });
  }

  function diagnostics() {
    let player = null;
    try { const p = runningBack(); player = { id: p.id, x: p.x, y: p.y, name: p.gmlpos_name }; } catch (error) { player = String(error); }
    return { canvas: { width: canvas.width, height: canvas.height }, player,
      cameraNames: Object.getOwnPropertyNames(window).filter(k => /camera|view_[xywh]|viewport/i.test(k)).slice(0, 80),
      builtInViewNames: Object.keys(window.g_pBuiltIn || {}).filter(k => /view|camera/i.test(k)) };
  }

  function key(code, down) {
    if (stopped) throw new Error("Control bridge is stopped.");
    if (!(code in allowed) || typeof down !== "boolean") throw new TypeError("Use KeyW, KeyA, KeyS or KeyD and a boolean.");
    if (keys.has(code) === down) return;
    if (down) keys.add(code); else keys.delete(code);
    canvas.dispatchEvent(new KeyboardEvent(down ? "keydown" : "keyup", {
      key: allowed[code], code, keyCode: allowed[code].toUpperCase().charCodeAt(0),
      which: allowed[code].toUpperCase().charCodeAt(0), bubbles: true, cancelable: true, composed: true
    }));
  }

  async function flick(x1, y1, x2, y2, durationMs = 150) {
    if (stopped) throw new Error("Control bridge is stopped.");
    if (flicking) throw new Error("A flick is already in progress.");
    if (!Number.isFinite(durationMs) || durationMs < 16 || durationMs > 2000) throw new RangeError("Duration must be 16–2000 ms.");
    const from = position(x1, y1), to = position(x2, y2);
    canvas.focus();
    flicking = true;
    let current = from;
    try {
      pointer("down", current, 1);
      const started = performance.now();
      while (!stopped) {
        const progress = Math.min(1, (performance.now() - started) / durationMs);
        current = { clientX: from.clientX + (to.clientX - from.clientX) * progress,
          clientY: from.clientY + (to.clientY - from.clientY) * progress };
        pointer("move", current, 1);
        if (progress >= 1) break;
        await new Promise(resolve => setTimeout(resolve, 16));
      }
    } finally {
      pointer("up", current, 0);
      flicking = false;
    }
  }

  function stop() {
    if (stopped) return;
    for (const code of [...keys]) key(code, false);
    stopped = true;
    console.info("Retro Bowl control bridge stopped.");
  }

  window.RBControl = { flick, key, clickRunningBack, diagnostics, stop, canvasSize: () => ({ width: canvas.width, height: canvas.height }) };
  console.info("Control bridge ready. Synthetic input is experimental. Canvas:", window.RBControl.canvasSize());
})();
