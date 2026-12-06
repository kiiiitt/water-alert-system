// pipe map - api.js calls waterMap.update() on every render,
// cards call waterMap.focus() for "Show on map"
(function () {
  const container = document.querySelector("#pipe-map");
  const summary = document.querySelector("#map-summary");
  const picker = document.querySelector("#coord-picker");
  if (!container) return;

  const LEVEL_LABELS = ["No water", "Low pressure", "Medium pressure", "Near normal", "Full"];
  const LEVEL_COLORS = ["#c62828", "#e65100", "#f59e0b", "#2a9d8f", "#1d6fd8"];
  // line width per level: city, barangay, zone
  const LINE_WEIGHTS = [9, 6, 4];
  const ZONE_LEVEL = 2;
  const BLOCKING_STATES = new Set(["CLOSED", "UNDER_REPAIR", "AWAITING_LEAK_TEST"]);

  let pipesById = new Map();


  function stateLabel(state) {
    const labels = typeof STATE_LABELS !== "undefined" ? STATE_LABELS : {};
    return labels[state] || state;
  }

  function formatTime(value) {
    return typeof formatDateTime === "function" ? formatDateTime(value) : value;
  }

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
      update(pipes) {
        pipesById = new Map(pipes.map((pipe) => [pipe.id, pipe]));
        renderSummary(pipes);
      },
      focus() {
        return false;
      },
    };
    return;
  }


  const map = L.map(container, { scrollWheelZoom: false });
  // OSM tiles (faded in style.css)
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  // Iligan City until the pipes load
  map.setView([8.239, 124.247], 15);

  const layers = new Map(); // pipe id -> { line, hit, valve, shutdown }
  const popup = L.popup({ maxWidth: 280 });
  let popupPipeId = null;
  let fitted = false;
  let picking = false;

  map.on("popupclose", (event) => {
    if (event.popup === popup) popupPipeId = null;
  });


  function levelColor(level) {
    return LEVEL_COLORS[level] ?? "#6b7280";
  }

  function lineStyle(pipe) {
    const noWater = pipe.effective === 0;
    return {
      color: levelColor(pipe.effective),
      weight: LINE_WEIGHTS[pipe.level] ?? 4,
      opacity: 0.9,
      lineCap: "round",
      // dashed = no water
      dashArray: noWater ? "8 8" : null,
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

  function shutdownStyle(pipe) {
    const weight = LINE_WEIGHTS[pipe.level] ?? 4;
    return {
      color: "#ffffff",
      weight: Math.max(2, Math.round(weight * 0.45)),
      opacity: 1,
      lineCap: "round",
      dashArray: "1 9",
      interactive: false,
    };
  }

  function valveStyle(pipe) {
    // valve uses the pipe's own state, not the inherited one
    let fill = LEVEL_COLORS[4];
    if (BLOCKING_STATES.has(pipe.state)) fill = LEVEL_COLORS[0];
    else if (pipe.state === "PARTIALLY_OPEN") fill = levelColor(pipe.partial_level);
    return {
      radius: pipe.level === 0 ? 7 : 5,
      color: "#17333a",
      weight: 2,
      fillColor: fill,
      fillOpacity: 1,
    };
  }


  function addLine(parent, className, text) {
    const line = document.createElement("p");
    if (className) line.className = className;
    line.textContent = text;
    parent.append(line);
  }

  function showCard(pipeId) {
    const card = document.querySelector(`.pipe-card[data-pipe-id="${CSS.escape(pipeId)}"]`);
    if (!card) return;
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.remove("pipe-card--highlight");
    void card.offsetWidth; // restart the highlight animation
    card.classList.add("pipe-card--highlight");
  }

  function buildPopup(pipeId) {
    const pipe = pipesById.get(pipeId);
    const box = document.createElement("div");
    box.className = "map-popup";
    if (!pipe) {
      addLine(box, "", "This pipe is no longer available.");
      return box;
    }
    const title = document.createElement("strong");
    title.textContent = pipe.name;
    box.append(title);
    addLine(box, "", `Status: ${stateLabel(pipe.state)}`);
    addLine(box, "", `Water: ${LEVEL_LABELS[pipe.effective] ?? "Unknown"}`);
    if (pipe.cause_pipe_id && pipe.cause_pipe_id !== pipe.id) {
      const cause = pipesById.get(pipe.cause_pipe_id);
      const causeState = cause ? ` (${stateLabel(cause.state)})` : "";
      addLine(box, "map-popup-cause", `Caused by: ${pipe.cause_name}${causeState}`);
    }
    if (pipe.reason) addLine(box, "", `Reason: ${pipe.reason}`);
    const shutdown = pipe.effective > 0 ? upcomingShutdown(pipe) : null;
    if (shutdown) {
      const source = shutdown.id === pipe.id ? "" : ` on ${shutdown.name}`;
      let when = "";
      if (shutdown.scheduled_start) when += ` from ${formatTime(shutdown.scheduled_start)}`;
      if (shutdown.eta) when += ` until ${formatTime(shutdown.eta)}`;
      addLine(box, "map-popup-shutdown", `Shutdown scheduled${source}${when}`);
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "map-popup-details";
    button.textContent = "Show details";
    button.addEventListener("click", () => {
      map.closePopup();
      showCard(pipe.id);
    });
    box.append(button);
    return box;
  }

  function openPopup(pipeId, latlng) {
    popupPipeId = pipeId;
    popup.setLatLng(latlng).setContent(buildPopup(pipeId)).openOn(map);
  }

  function onPipeClick(pipeId, event) {
    // picker mode: map click handler records the point instead
    if (picking) return;
    openPopup(pipeId, event.latlng);
  }


  function createLayers(pipe) {
    const line = L.polyline(pipe.coordinates, lineStyle(pipe)).addTo(map);
    const hit = L.polyline(pipe.coordinates, hitStyle(pipe))
      .bindTooltip(pipe.name, { sticky: true })
      .on("click", (event) => onPipeClick(pipe.id, event))
      .addTo(map);
    let valve = null;
    if (Array.isArray(pipe.valve_coordinates) && pipe.valve_coordinates.length === 2) {
      valve = L.circleMarker(pipe.valve_coordinates, valveStyle(pipe))
        .bindTooltip(`${pipe.name} valve`)
        .on("click", (event) => onPipeClick(pipe.id, event))
        .addTo(map);
    }
    const entry = { line, hit, valve, shutdown: null };
    layers.set(pipe.id, entry);
    return entry;
  }

  function syncShutdownOverlay(entry, pipe) {
    const show = pipe.effective > 0 && upcomingShutdown(pipe) !== null;
    if (show && !entry.shutdown) {
      entry.shutdown = L.polyline(pipe.coordinates, shutdownStyle(pipe)).addTo(map);
    } else if (!show && entry.shutdown) {
      entry.shutdown.remove();
      entry.shutdown = null;
    } else if (entry.shutdown) {
      entry.shutdown.setStyle(shutdownStyle(pipe));
    }
  }

  // hit lines above the visible lines, valves on top
  function restack(drawable) {
    for (const pipe of drawable) layers.get(pipe.id).hit.bringToFront();
    for (const pipe of drawable) {
      const valve = layers.get(pipe.id).valve;
      if (valve) valve.bringToFront();
    }
  }

  function removeEntry(pipeId) {
    const entry = layers.get(pipeId);
    if (!entry) return;
    for (const layer of [entry.line, entry.hit, entry.valve, entry.shutdown]) {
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

    for (const pipe of drawable) {
      let entry = layers.get(pipe.id);
      if (!entry) {
        entry = createLayers(pipe);
      } else {
        entry.line.setStyle(lineStyle(pipe));
        if (entry.valve) entry.valve.setStyle(valveStyle(pipe));
      }
      syncShutdownOverlay(entry, pipe);
    }

    // drop pipes that no longer exist
    const drawableIds = new Set(drawable.map((pipe) => pipe.id));
    for (const pipeId of [...layers.keys()]) {
      if (!drawableIds.has(pipeId)) removeEntry(pipeId);
    }
    restack(drawable);

    if (popupPipeId && map.hasLayer(popup)) {
      popup.setContent(buildPopup(popupPipeId));
    }

    // fit once, don't reset the user's zoom after that
    if (!fitted && drawable.length) {
      const bounds = L.latLngBounds(drawable.flatMap((pipe) => pipe.coordinates));
      map.fitBounds(bounds, { padding: [24, 24] });
      fitted = true;
    }
    container.classList.toggle("pipe-map--empty", drawable.length === 0);
    setPickerAvailable(Boolean(options.isAdmin));
  }

  function focus(pipeId) {
    const entry = layers.get(pipeId);
    if (!entry) return false;
    container.scrollIntoView({ behavior: "smooth", block: "center" });
    map.fitBounds(entry.line.getBounds(), { padding: [40, 40], maxZoom: 17 });
    openPopup(pipeId, entry.line.getCenter());
    return true;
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
    if (on) map.closePopup();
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

  window.waterMap = { update, focus };
})();
