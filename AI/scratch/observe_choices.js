/* Paste into the game frame's DevTools Console before making choices. */
(() => {
  window.ChoiceObserver?.stop();
  const canvas = document.querySelector("canvas");
  if (!canvas || typeof window.GetWithArray !== "function") {
    console.error("Select the game frame containing the canvas and GameMaker runtime.");
    return;
  }
  const observations = [];
  function capture(event) {
    if (event.target !== canvas || event.button !== 0 || !event.isTrusted) return;
    try {
      const rect = canvas.getBoundingClientRect();
      const game = Object.values(window.GetWithArray(105) || {}).find(p => p && "gmldown" in p);
      const candidates = [], seen = new Set();
      for (let objectId = 0; objectId < 300; objectId++) {
        let instances;
        try { instances = Object.values(window.GetWithArray(objectId) || {}); } catch { continue; }
        for (const item of instances) {
          if (!item || seen.has(item.id) || !Number.isFinite(item.x) || !Number.isFinite(item.y)) continue;
          seen.add(item.id);
          const text = {};
          for (const key of Object.keys(item)) {
            const value = item[key];
            if (/text|label|caption|title|name|button|option/i.test(key) && typeof value === "string" && value && value.length <= 160)
              text[key] = value;
          }
          if (Object.keys(text).length) candidates.push({ objectId, id: item.id, x: item.x, y: item.y, text });
        }
      }
      const state = {};
      for (const key of Object.keys(game || {})) {
        const value = game[key];
        if (/state|down|yard|scrimmage|possess|score|quarter|clock|choice|option|kick|point/i.test(key) &&
            (value == null || ["number", "string", "boolean"].includes(typeof value))) state[key] = value;
      }
      const observation = {
        time: performance.now(),
        click: { x: (event.clientX - rect.left) * canvas.width / rect.width,
          y: (event.clientY - rect.top) * canvas.height / rect.height },
        canvas: { width: canvas.width, height: canvas.height },
        game_state: state, candidates
      };
      observations.push(observation);
      console.log(`Choice ${observations.length} captured.`, observation);
    } catch (error) { console.error("Could not capture choice:", error); }
  }
  window.addEventListener("pointerdown", capture, true);
  window.ChoiceObserver = {
    stop() { window.removeEventListener("pointerdown", capture, true); console.log(`Captured ${observations.length} clicks.`); },
    copy() { copy(JSON.stringify(observations, null, 2)); console.log(`Copied ${observations.length} clicks.`); },
    observations
  };
  console.log("Choice observer ready. Click the game options normally, then stop and copy.");
})();
