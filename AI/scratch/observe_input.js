/* Paste in the game frame to compare real and synthetic inputs. */
(() => {
  window.RBInputObserver?.stop();
  const canvas = document.querySelector("canvas");
  if (!canvas) { console.error("Select the game frame containing the canvas."); return; }
  const events = [], start = performance.now();
  const types = ["pointerdown", "pointerup", "mousedown", "mouseup", "click"];
  function capture(e) {
    const rect = canvas.getBoundingClientRect();
    const game = typeof window.GetWithArray === "function"
      ? Object.values(window.GetWithArray(105) || {}).find(p => p && "gmldown" in p) : null;
    const record = {
      ms: Math.round(performance.now() - start), type: e.type, trusted: e.isTrusted,
      target: e.target?.tagName ?? null,
      canvas_x: rect.width ? (e.clientX - rect.left) * canvas.width / rect.width : null,
      canvas_y: rect.height ? (e.clientY - rect.top) * canvas.height / rect.height : null,
      client_x: e.clientX, client_y: e.clientY,
      running_play: game?.gmlrunning_play ?? null
    };
    if (events.length < 200) events.push(record);
    console.log("Input:", record);
  }
  for (const type of types) window.addEventListener(type, capture, true);
  function stop() {
    for (const type of types) window.removeEventListener(type, capture, true);
    console.log(`Input observer stopped: ${events.length} events.`, events);
  }
  window.RBInputObserver = {
    stop,
    copy() { copy(JSON.stringify(events, null, 2)); console.log(`Copied ${events.length} events.`); },
    events
  };
  console.log("Input observer ready. Try a synthetic click, then click the running back normally.");
})();
