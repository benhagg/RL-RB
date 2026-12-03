/* Paste into the game frame before comparing a quarter screen and normal play. */
(() => {
  if (typeof window.GetWithArray !== "function") {
    console.error("Select the game frame in DevTools first.");
    return;
  }
  const snapshots = [];
  function scalarFields(instance) {
    return Object.fromEntries(Object.keys(instance || {})
      .filter(key => key.startsWith("gml"))
      .filter(key => instance[key] == null || ["string", "number", "boolean"].includes(typeof instance[key]))
      .map(key => [key, instance[key]]));
  }
  function capture(label) {
    const get = id => Object.values(window.GetWithArray(id) || {}).filter(Boolean);
    const game = get(105).find(instance => "gmldown" in instance);
    const objects = [];
    for (let id = 0; id < 300; id++) {
      let instances;
      try { instances = get(id); } catch { continue; }
      if (instances.length) objects.push({ object_id: id, count: instances.length });
    }
    const snapshot = {
      label: String(label || "unlabeled"),
      game: scalarFields(game),
      object_counts: objects,
      buttons: get(34).map(button => ({ id: button.id, x: button.x, y: button.y, fields: scalarFields(button) })),
      messages: get(80).map(message => ({ id: message.id, fields: scalarFields(message) }))
    };
    snapshots.push(snapshot);
    console.log("Quarter snapshot captured:", snapshot);
  }
  window.QuarterObserver = {
    capture,
    copy() { copy(JSON.stringify(snapshots, null, 2)); console.log(`Copied ${snapshots.length} snapshots.`); },
    snapshots
  };
  console.log("Quarter observer ready. Use QuarterObserver.capture('normal') and QuarterObserver.capture('quarter'), then QuarterObserver.copy().");
})();
