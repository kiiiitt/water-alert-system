// pipe map - api.js calls waterMap.update() on every render,
// cards call waterMap.focus() for "Show on map"
(function () {
  const container = document.querySelector("#pipe-map");
  const summary = document.querySelector("#map-summary");
  const picker = document.querySelector("#coord-picker");
  if (!container) return;

  const STATUS_COLORS = {
    CLOSED: "#c62828",
    UNDER_REPAIR: "#e65100",
    AWAITING_LEAK_TEST: "#1d6fd8",
    PARTIALLY_OPEN: "#f59e0b",
    OPEN: "#305CDE",
  };
  // line width per level: city, barangay, zone
  const LINE_WEIGHTS = [9, 6, 4];
  const ZONE_LEVEL = 2;
  const BLOCKING_STATES = new Set(["CLOSED", "UNDER_REPAIR", "AWAITING_LEAK_TEST"]);
  const DASHED_STATES = new Set(["AWAITING_LEAK_TEST", "PARTIALLY_OPEN"]);

  let pipesById = new Map();
  let subscribedPuroks = new Set();


  function plural(count, one, many) {
    return `${count} ${count === 1 ? one : many}`;
  }

  // nearest pipe at or above this one with a scheduled shutdown
  function upcomingShutdown(pipe) {
    let current = pipe;
    const seen = new Set();
    while (current && !seen.has(current.id)) {
      if (current.state === "SCHEDULED_SHUTDOWN") return current;
      seen.add(current.id);
      current = current.parent_id ? pipesById.get(current.parent_id) : null;
    }
    return null;
  }


  function renderSummary(pipes) {
    if (!summary) return;
    const zones = pipes.filter((pipe) => pipe.level === ZONE_LEVEL);
    if (!zones.length) {
      summary.hidden = true;
      return;
    }
    const noWater = zones.filter((zone) => zone.effective === 0).length;
    const reduced = zones.filter((zone) => zone.effective >= 1 && zone.effective <= 3).length;
    const shutdowns = pipes.filter((pipe) => pipe.state === "SCHEDULED_SHUTDOWN").length;
    const shutdownZones = zones.filter(
      (zone) => zone.effective > 0 && upcomingShutdown(zone)
    ).length;

    const parts = [];
    if (noWater) parts.push(`${noWater} of ${plural(zones.length, "zone", "zones")} without water`);
    if (reduced) parts.push(`${plural(reduced, "zone", "zones")} on reduced pressure`);
    if (shutdowns) {
      parts.push(
        `${plural(shutdowns, "shutdown", "shutdowns")} scheduled` +
        (shutdownZones ? ` (affects ${plural(shutdownZones, "zone", "zones")})` : "")
      );
    }
    summary.textContent = parts.length
      ? parts.join(" · ")
      : `All ${plural(zones.length, "zone has", "zones have")} full water.`;
    summary.className = "map-summary";
    if (noWater) summary.classList.add("map-summary--alert");
    else if (reduced || shutdowns) summary.classList.add("map-summary--warn");
    else summary.classList.add("map-summary--ok");
    summary.hidden = false;
  }

  if (typeof window.L === "undefined") {
    container.classList.add("pipe-map--unavailable");
    container.textContent = "The map library could not load. Pipe statuses are still listed below.";
    window.waterMap = {
      available: false,
      update(pipes) {
        pipesById = new Map(pipes.map((pipe) => [pipe.id, pipe]));
        renderSummary(pipes);
      },
      focus() {
        return false;
      },
      clearSelection() {},
      resize() {},
    };
    return;
  }


  // touch screens: one finger scrolls the page, two fingers move the map
  const touchOnly = window.matchMedia?.("(pointer: coarse)").matches ?? false;
  const map = L.map(container, {
    scrollWheelZoom: false,
    zoomSnap: 0.25,
    dragging: !touchOnly,
  });
  if (touchOnly) {
    const hint = document.createElement("div");
    hint.className = "map-touch-hint";
    hint.textContent = "Use two fingers to move the map";
    container.append(hint);
    let hintTimer = null;
    container.addEventListener("touchmove", (event) => {
      if (event.touches.length !== 1 || picking) return;
      hint.classList.add("map-touch-hint--visible");
      clearTimeout(hintTimer);
      hintTimer = setTimeout(() => hint.classList.remove("map-touch-hint--visible"), 1200);
    }, { passive: true });
  }
  // OSM tiles (faded in style.css)
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  // Iligan City until the pipes load
  map.setView([8.239, 124.247], 15);

  const layers = new Map(); // pipe id -> { line, hit, valve, warning }
  let selectedPipeId = null;
  let fitted = false;
  let picking = false;


  function effectiveStatus(pipe) {
    if (pipe.effective === 0) {
      const cause = pipe.cause_pipe_id
        ? pipesById.get(pipe.cause_pipe_id)
        : pipe;
      return cause && BLOCKING_STATES.has(cause.state) ? cause.state : "CLOSED";
    }
    if (pipe.effective < 4) return "PARTIALLY_OPEN";
    return "OPEN";
  }

  function lineStyle(pipe, selected = false) {
    const status = effectiveStatus(pipe);
    const weight = (LINE_WEIGHTS[pipe.level] ?? 4) + (selected ? 3 : 0);
    // under repair is dotted so it doesn't rely on red vs orange
    let dashArray = null;
    if (status === "UNDER_REPAIR") dashArray = `1 ${weight * 2}`;
    else if (DASHED_STATES.has(status)) dashArray = "8 8";
    return {
      color: STATUS_COLORS[status] ?? "#6b7280",
      weight,
      // fade the other pipes while one is selected
      opacity: selectedPipeId && !selected ? 0.35 : 0.9,
      lineCap: "round",
      dashArray,
      // the hit line handles clicks
      interactive: false,
    };
  }

  // invisible wider line so thin/dashed pipes are easier to click
  function hitStyle(pipe) {
    return {
      color: "#000000",
      opacity: 0,
      weight: Math.max(16, (LINE_WEIGHTS[pipe.level] ?? 4) + 10),
      lineCap: "round",
    };
  }

  function valveStyle(pipe) {
    const faded = selectedPipeId && selectedPipeId !== pipe.id;
    return {
      radius: pipe.level === 0 ? 7 : 5,
      color: "#17333a",
      weight: 2,
      opacity: faded ? 0.35 : 1,
      fillColor: STATUS_COLORS[effectiveStatus(pipe)] ?? "#6b7280",
      fillOpacity: faded ? 0.35 : 1,
    };
  }


  // how much of the map the open details panel covers, as [right, bottom] px
  function panelCover() {
    const panel = document.querySelector("#pipe-panel");
    if (!panel || panel.hidden) return [0, 0];
    const p = panel.getBoundingClientRect();
    const m = container.getBoundingClientRect();
    const overlapX = Math.max(0, Math.min(m.right, p.right) - Math.max(m.left, p.left));
    const overlapY = Math.max(0, Math.min(m.bottom, p.bottom) - Math.max(m.top, p.top));
    if (!overlapX || !overlapY) return [0, 0];
    // bottom sheet on phones, side panel otherwise; leave at least 40% visible
    return p.top > m.top
      ? [0, Math.min(overlapY, m.height * 0.6)]
      : [Math.min(overlapX, m.width * 0.6), 0];
  }

  function onPipeClick(pipeId, event) {
    // picker mode: map click handler records the point instead
    if (picking) return;
    selectPipe(pipeId);
    window.openPanel?.(pipeId);
    // keep the clicked spot out from under the panel
    const [right, bottom] = panelCover();
    if (event?.latlng && (right || bottom)) {
      map.panInside(event.latlng, {
        paddingTopLeft: [40, 40],
        paddingBottomRight: [40 + right, 40 + bottom],
      });
    }
  }


  function createLayers(pipe) {
    const line = L.polyline(pipe.coordinates, lineStyle(pipe)).addTo(map);
    const hit = L.polyline(pipe.coordinates, hitStyle(pipe))
      .bindTooltip(pipe.name, { sticky: true })
      .on("click", (event) => onPipeClick(pipe.id, event))
      .addTo(map);
    let valve = null;
    let valveHit = null;
    if (Array.isArray(pipe.valve_coordinates) && pipe.valve_coordinates.length === 2) {
      valve = L.circleMarker(pipe.valve_coordinates, { ...valveStyle(pipe), interactive: false })
        .addTo(map);
      // the dot is small, so taps go to a bigger invisible circle (24px)
      valveHit = L.circleMarker(pipe.valve_coordinates, {
        radius: 12,
        stroke: false,
        fillColor: "#000000",
        fillOpacity: 0,
      })
        .bindTooltip(`${pipe.name} valve`)
        .on("click", (event) => onPipeClick(pipe.id, event))
        .addTo(map);
    }
    const entry = { line, hit, valve, valveHit, warning: null, subscriptionBadge: null };
    layers.set(pipe.id, entry);
    return entry;
  }

  function syncShutdownWarning(entry, pipe) {
    // badge the scheduled pipe and everything below it that still has water
    const shutdown = pipe.state === "SCHEDULED_SHUTDOWN"
      ? pipe
      : pipe.effective > 0 ? upcomingShutdown(pipe) : null;
    const show = shutdown && entry.valve;
    const label = shutdown && shutdown.id !== pipe.id
      ? `Scheduled shutdown on ${shutdown.name}`
      : "Scheduled shutdown";
    if (show && !entry.warning) {
      entry.warning = L.marker(pipe.valve_coordinates, {
        icon: L.divIcon({
          className: "shutdown-warning-icon",
          html: "!",
          iconSize: [18, 18],
          iconAnchor: [0, 18],
        }),
      })
        .bindTooltip(label)
        .on("click", (event) => onPipeClick(pipe.id, event))
        .addTo(map);
    } else if (!show && entry.warning) {
      entry.warning.remove();
      entry.warning = null;
    } else if (entry.warning) {
      entry.warning.setTooltipContent(label);
    }
  }

  function syncSubscriptionBadge(entry, pipe) {
    const show = pipe.level === ZONE_LEVEL && subscribedPuroks.has(pipe.id) && entry.valve;
    if (show && !entry.subscriptionBadge) {
      entry.subscriptionBadge = L.marker(pipe.valve_coordinates, {
        icon: L.divIcon({
          className: "subscription-badge",
          html: "&#128276;",
          iconSize: [20, 20],
          iconAnchor: [20, 20],
        }),
      })
        .bindTooltip("Email alerts subscribed")
        .on("click", (event) => onPipeClick(pipe.id, event))
        .addTo(map);
    } else if (!show && entry.subscriptionBadge) {
      entry.subscriptionBadge.remove();
      entry.subscriptionBadge = null;
    }
  }

  function restyle() {
    for (const [id, entry] of layers) {
      const pipe = pipesById.get(id);
      if (!pipe) continue;
      entry.line.setStyle(lineStyle(pipe, id === selectedPipeId));
      if (entry.valve) entry.valve.setStyle(valveStyle(pipe));
    }
  }

  function selectPipe(pipeId) {
    selectedPipeId = pipeId;
    restyle();
  }

  function clearSelection() {
    selectedPipeId = null;
    restyle();
  }

  // hit lines above the visible lines, valves and warning badges on top
  function restack(drawable) {
    for (const pipe of drawable) layers.get(pipe.id).hit.bringToFront();
    for (const pipe of drawable) {
      const entry = layers.get(pipe.id);
      if (entry.valve) entry.valve.bringToFront();
      if (entry.valveHit) entry.valveHit.bringToFront();
      if (entry.warning) entry.warning.setZIndexOffset(1000);
      if (entry.subscriptionBadge) entry.subscriptionBadge.setZIndexOffset(1100);
    }
  }

  function removeEntry(pipeId) {
    const entry = layers.get(pipeId);
    if (!entry) return;
    for (const layer of [
      entry.line,
      entry.hit,
      entry.valve,
      entry.valveHit,
      entry.warning,
      entry.subscriptionBadge,
    ]) {
      if (layer) layer.remove();
    }
    layers.delete(pipeId);
  }

  function update(pipes, options = {}) {
    pipesById = new Map(pipes.map((pipe) => [pipe.id, pipe]));
    renderSummary(pipes);

    // parents first so zones draw on top
    const drawable = pipes
      .filter((pipe) => Array.isArray(pipe.coordinates) && pipe.coordinates.length >= 2)
      .sort((a, b) => a.level - b.level);
    window.waterMap.available = drawable.length > 0;

    for (const pipe of drawable) {
      let entry = layers.get(pipe.id);
      if (!entry) {
        entry = createLayers(pipe);
      } else {
        entry.line.setStyle(lineStyle(pipe, pipe.id === selectedPipeId));
        if (entry.valve) entry.valve.setStyle(valveStyle(pipe));
      }
      syncShutdownWarning(entry, pipe);
      syncSubscriptionBadge(entry, pipe);
    }

    // drop pipes that no longer exist
    const drawableIds = new Set(drawable.map((pipe) => pipe.id));
    for (const pipeId of [...layers.keys()]) {
      if (!drawableIds.has(pipeId)) removeEntry(pipeId);
    }
    restack(drawable);

    // fit once, don't reset the user's zoom after that
    if (!fitted && drawable.length) {
      // frame the barangay networks, the city main runs well past them
      const local = drawable.filter((pipe) => pipe.level > 0);
      const framed = local.length ? local : drawable;
      const bounds = L.latLngBounds(framed.flatMap((pipe) => pipe.coordinates));
      map.fitBounds(bounds, { padding: [24, 24] });
      fitted = true;
    }
    container.classList.toggle("pipe-map--empty", drawable.length === 0);
    setPickerAvailable(
      Boolean(options.isAdmin && options.devMode)
    );
  }

  function focus(pipeId) {
    const entry = layers.get(pipeId);
    if (!entry) return false;
    selectPipe(pipeId);
    window.openPanel?.(pipeId);
    container.scrollIntoView({ block: "center" });
    // frame the pipe in the part of the map the panel leaves visible
    const [right, bottom] = panelCover();
    map.fitBounds(entry.line.getBounds(), {
      paddingTopLeft: [40, 40],
      paddingBottomRight: [40 + right, 40 + bottom],
      maxZoom: 17,
    });
    return true;
  }

  function resize() {
    map.invalidateSize({ pan: false });
  }

  // coordinate picker (admin only)

  const pickerToggle = picker?.querySelector("#picker-toggle");
  const pickerOutput = picker?.querySelector("#picker-output");
  const pickerUndo = picker?.querySelector("#picker-undo");
  const pickerClear = picker?.querySelector("#picker-clear");
  const pickerCopy = picker?.querySelector("#picker-copy");
  const pickerStatus = picker?.querySelector("#picker-status");
  const pickedPoints = [];
  const traceLayer = L.layerGroup().addTo(map);

  function formatPoint([lat, lng]) {
    return `[${lat}, ${lng}]`;
  }

  function renderPicker() {
    if (!picker) return;
    traceLayer.clearLayers();
    if (pickedPoints.length > 1) {
      L.polyline(pickedPoints, {
        color: "#17333a", weight: 3, dashArray: "4 6", interactive: false,
      }).addTo(traceLayer);
    }
    for (const point of pickedPoints) {
      L.circleMarker(point, {
        radius: 4, color: "#17333a", weight: 2, fillColor: "#ffffff", fillOpacity: 1,
        interactive: false,
      }).addTo(traceLayer);
    }
    if (pickedPoints.length === 0) pickerOutput.value = "";
    else if (pickedPoints.length === 1) pickerOutput.value = formatPoint(pickedPoints[0]);
    else pickerOutput.value = `[${pickedPoints.map(formatPoint).join(", ")}]`;
    const empty = pickedPoints.length === 0;
    pickerUndo.disabled = empty;
    pickerClear.disabled = empty;
    pickerCopy.disabled = empty;
  }

  function setPicking(on) {
    picking = on;
    container.classList.toggle("pipe-map--picking", on);
    if (pickerToggle) {
      pickerToggle.textContent = on ? "Stop picking" : "Pick coordinates";
      pickerToggle.setAttribute("aria-pressed", String(on));
    }
  }

  function setPickerAvailable(available) {
    if (!picker) return;
    if (picker.hidden === !available) return;
    picker.hidden = !available;
    if (!available) {
      setPicking(false);
      pickedPoints.length = 0;
      renderPicker();
      pickerStatus.textContent = "";
    }
  }

  async function copyPicked() {
    const text = pickerOutput.value;
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      pickerOutput.select();
      document.execCommand("copy");
    }
    pickerStatus.textContent = "Copied.";
  }

  map.on("click", (event) => {
    if (!picking) {
      // scroll zoom only after the map is clicked
      map.scrollWheelZoom.enable();
      return;
    }
    const { lat, lng } = event.latlng;
    pickedPoints.push([Number(lat.toFixed(5)), Number(lng.toFixed(5))]);
    pickerStatus.textContent = "";
    renderPicker();
  });
  map.on("mouseout", () => map.scrollWheelZoom.disable());

  if (picker) {
    pickerToggle.addEventListener("click", () => setPicking(!picking));
    pickerUndo.addEventListener("click", () => {
      pickedPoints.pop();
      pickerStatus.textContent = "";
      renderPicker();
    });
    pickerClear.addEventListener("click", () => {
      pickedPoints.length = 0;
      pickerStatus.textContent = "";
      renderPicker();
    });
    pickerCopy.addEventListener("click", copyPicked);
    renderPicker();
  }

  function setSubscribedPuroks(purokIds) {
    subscribedPuroks = new Set(purokIds);
    for (const [id, entry] of layers) {
      const pipe = pipesById.get(id);
      if (pipe) syncSubscriptionBadge(entry, pipe);
    }
  }

  window.waterMap = {
    available: false,
    update,
    focus,
    clearSelection,
    resize,
    setSubscribedPuroks,
  };
})();
