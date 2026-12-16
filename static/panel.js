function formatHistoryDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}

async function renderHistory(container, pipeId) {
  container.replaceChildren();
  container.hidden = false;

  const controls = document.createElement("div");
  controls.className = "history-controls";
  const fromLabel = document.createElement("label");
  fromLabel.append(document.createTextNode("From"));
  const fromInput = document.createElement("input");
  fromInput.type = "date";
  fromLabel.append(fromInput);

  const toLabel = document.createElement("label");
  toLabel.append(document.createTextNode("To"));
  const toInput = document.createElement("input");
  toInput.type = "date";
  toLabel.append(toInput);

  const clearButton = document.createElement("button");
  clearButton.type = "button";
  clearButton.textContent = "Clear";
  clearButton.className = "history-clear";
  controls.append(fromLabel, toLabel, clearButton);

  const timeline = document.createElement("ol");
  timeline.className = "history-timeline";
  const showMore = document.createElement("button");
  showMore.type = "button";
  showMore.className = "history-more";
  showMore.textContent = "Show more";

  container.append(controls, timeline, showMore);

  let entries = [];
  let visibleCount = 5;

  function drawEntries() {
    timeline.replaceChildren();
    entries.slice(0, visibleCount).forEach((entry) => {
      const item = document.createElement("li");
      const text = [];
      if (entry.from_state === entry.to_state) {
        text.push(`Updated ${entry.to_state}`);
      } else {
        text.push(`${entry.from_state || "UNKNOWN"} to ${entry.to_state}`);
      }
      if (entry.reason) text.push(`Reason: ${entry.reason}`);
      if (entry.eta) text.push(`Back by ${formatHistoryDate(entry.eta)}`);

      item.textContent =
        `${formatHistoryDate(entry.timestamp)}: ${text.join(". ")}`;
      timeline.append(item);
    });

    if (!entries.length) {
      const empty = document.createElement("li");
      empty.className = "history-empty";
      empty.textContent = "No history for this period.";
      timeline.append(empty);
    }
    showMore.hidden = entries.length <= visibleCount;
  }

  async function fetchEntries() {
    const params = new URLSearchParams();
    if (fromInput.value) params.set("from", fromInput.value);
    if (toInput.value) params.set("to", toInput.value);
    const suffix = params.toString() ? `?${params.toString()}` : "";
    try {
      const response = await fetch(
        `/api/pipes/${encodeURIComponent(pipeId)}/history${suffix}`
      );
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not load history.");
      entries = data;
      visibleCount = 5;
      drawEntries();
    } catch (error) {
      timeline.replaceChildren();
      const empty = document.createElement("li");
      empty.className = "history-empty";
      empty.textContent = error.message;
      timeline.append(empty);
      showMore.hidden = true;
    }
  }

  fromInput.addEventListener("change", fetchEntries);
  toInput.addEventListener("change", fetchEntries);
  clearButton.addEventListener("click", () => {
    fromInput.value = "";
    toInput.value = "";
    fetchEntries();
  });
  showMore.addEventListener("click", () => {
    visibleCount += 5;
    drawEntries();
  });

  await fetchEntries();
}

window.renderHistory = renderHistory;

const pipePanel = document.querySelector("#pipe-panel");
const pipePanelTitle = document.querySelector("#pipe-panel-title");
const pipePanelClose = document.querySelector("#pipe-panel-close");
const pipePanelDetails = document.querySelector("#pipe-panel-details");
const pipePanelActions = document.querySelector("#pipe-panel-actions");
const pipePanelHistory = document.querySelector("#pipe-panel-history");
const pipePanelHistoryContent = document.querySelector("#pipe-panel-history-content");
const WATER_LEVELS = ["No water", "Low pressure", "Medium pressure", "Near normal", "Full"];

let panelPipesById = new Map();
let activePanelPipeId = null;
let panelReturnFocus = null;
let panelIsAdmin = false;
let panelActionsKey = null;

function panelDate(value) {
  if (!value) return "";
  return formatHistoryDate(value);
}

function addPanelDetail(label, value) {
  if (!value) return;
  const row = document.createElement("p");
  row.className = "pipe-panel-detail";
  const heading = document.createElement("strong");
  heading.textContent = `${label}: `;
  row.append(heading, document.createTextNode(value));
  pipePanelDetails.append(row);
}

// nearest pipe above this one with a scheduled shutdown
function upstreamShutdown(pipe) {
  let current = pipe.parent_id ? panelPipesById.get(pipe.parent_id) : null;
  while (current) {
    if (current.state === "SCHEDULED_SHUTDOWN") return current;
    current = current.parent_id ? panelPipesById.get(current.parent_id) : null;
  }
  return null;
}

function renderPanelDetails() {
  const pipe = panelPipesById.get(activePanelPipeId);
  if (!pipe) {
    closePanel();
    return;
  }
  const labels = typeof STATE_LABELS !== "undefined" ? STATE_LABELS : {};
  pipePanelTitle.textContent = pipe.name;
  pipePanelDetails.replaceChildren();
  addPanelDetail("Water supply", WATER_LEVELS[pipe.effective] || "Unknown");
  if (pipe.cause_pipe_id && pipe.cause_pipe_id !== pipe.id) {
    const cause = panelPipesById.get(pipe.cause_pipe_id);
    const causeState = cause ? ` (${labels[cause.state] || cause.state})` : "";
    addPanelDetail("Caused by", `${pipe.cause_name}${causeState}`);
  }
  addPanelDetail("Pipe status", labels[pipe.state] || pipe.state);
  addPanelDetail("Reason", pipe.reason);
  addPanelDetail("Since", panelDate(pipe.since));
  if (pipe.state === "SCHEDULED_SHUTDOWN") {
    addPanelDetail("Planned start", panelDate(pipe.scheduled_start));
    addPanelDetail("Planned end", panelDate(pipe.eta));
  } else {
    addPanelDetail("Expected back", panelDate(pipe.eta));
  }
  const upstream = pipe.state === "SCHEDULED_SHUTDOWN" ? null : upstreamShutdown(pipe);
  if (upstream && pipe.effective > 0) {
    addPanelDetail(
      "Planned shutdown",
      `${panelDate(upstream.scheduled_start)} to ${panelDate(upstream.eta)} (${upstream.name})`
    );
  }
  if (pipe.state === "PARTIALLY_OPEN") {
    addPanelDetail(
      "Partial opening level",
      WATER_LEVELS[pipe.partial_level] || "Unknown"
    );
  }
}

function openPanel(pipeId) {
  if (!pipePanel || !panelPipesById.has(pipeId)) return false;
  activePanelPipeId = pipeId;
  if (!pipePanel.contains(document.activeElement)) {
    panelReturnFocus = document.activeElement;
  }
  const pipePicker = document.querySelector("#pipe-picker");
  if (pipePicker) pipePicker.value = pipeId;
  pipePanel.hidden = false;
  document.body.classList.add("pipe-panel-open");
  window.waterMap?.resize?.();
  pipePanelHistory.hidden = true;
  pipePanelHistoryContent.replaceChildren();
  renderPanelDetails();

  panelActionsKey = null;
  renderPanelActions();
  pipePanelClose.focus();
  return true;
}

function renderPanelActions() {
  if (!activePanelPipeId) return;
  const pipe = panelPipesById.get(activePanelPipeId);
  if (!pipe) return;
  const subscription = window.getSubscriptionForPurok?.(pipe.id);
  // the 5 second refresh lands here too, so only rebuild when the buttons change
  const actionsKey = JSON.stringify([
    pipe.id,
    panelIsAdmin,
    subscription
      ? [subscription.status, subscription.email, subscription.pending_email]
      : null,
  ]);
  if (actionsKey === panelActionsKey) return;
  panelActionsKey = actionsKey;
  pipePanelActions.replaceChildren();
  if (!panelIsAdmin && pipe.level === 2) {
    if (subscription) {
      const note = document.createElement("p");
      note.className = "pipe-meta subscription-note";
      if (subscription.status === "pending") {
        note.textContent =
          `Waiting for you to confirm ${subscription.email}. `
          + "No alerts are sent until you use the link in the email.";
      } else if (subscription.pending_email) {
        note.textContent =
          `Alerts go to ${subscription.email}. Waiting for you to confirm `
          + `${subscription.pending_email}; until then nothing changes.`;
      } else if (subscription.email) {
        note.textContent = `Alerts go to ${subscription.email}.`;
      }
      if (note.textContent) pipePanelActions.append(note);
      if (subscription.status !== "pending" && subscription.unsubscribe_token) {
        const changeButton = document.createElement("button");
        changeButton.type = "button";
        changeButton.textContent = "Change email";
        changeButton.addEventListener("click", () => {
          window.openSubscribeForm?.(pipe.id);
        });
        pipePanelActions.append(changeButton);
      }
      const unsubscribeButton = document.createElement("button");
      unsubscribeButton.type = "button";
      unsubscribeButton.className = "secondary-button";
      unsubscribeButton.textContent = "Unsubscribe from this zone";
      unsubscribeButton.addEventListener("click", async () => {
        unsubscribeButton.disabled = true;
        await window.unsubscribeSubscriptionForPurok?.(pipe.id);
        unsubscribeButton.disabled = false;
      });
      pipePanelActions.append(unsubscribeButton);
    } else {
      const notifyButton = document.createElement("button");
      notifyButton.type = "button";
      notifyButton.textContent = "Notify me about this area";
      notifyButton.addEventListener("click", () => {
        window.openSubscribeForm?.(pipe.id);
      });
      pipePanelActions.append(notifyButton);
    }
  } else if (!panelIsAdmin) {
    const explainButton = document.createElement("button");
    explainButton.type = "button";
    explainButton.className = "secondary-button";
    explainButton.textContent = "Choose a zone for alerts";
    explainButton.addEventListener("click", () => {
      closePanel();
      const picker = document.querySelector("#pipe-picker");
      picker?.focus();
    });
    pipePanelActions.append(explainButton);
  }
  if (!panelIsAdmin) {
    const historyButton = document.createElement("button");
    historyButton.type = "button";
    historyButton.textContent = pipePanelHistory.hidden ? "View history" : "Hide history";
    historyButton.addEventListener("click", async () => {
      pipePanelHistory.hidden = !pipePanelHistory.hidden;
      if (pipePanelHistory.hidden) {
        historyButton.textContent = "View history";
        return;
      }
      historyButton.disabled = true;
      try {
        await renderHistory(pipePanelHistoryContent, pipe.id);
        historyButton.textContent = "Hide history";
      } finally {
        historyButton.disabled = false;
      }
    });
    pipePanelActions.append(historyButton);
  }
}

function closePanel() {
  if (!pipePanel) return;
  pipePanel.hidden = true;
  document.body.classList.remove("pipe-panel-open");
  window.waterMap?.resize?.();
  // give focus back to whatever opened the panel, or the pipe finder
  const returnTo = panelReturnFocus instanceof HTMLElement
    && panelReturnFocus.isConnected
    && panelReturnFocus !== document.body
    ? panelReturnFocus
    : document.querySelector("#pipe-picker");
  panelReturnFocus = null;
  returnTo?.focus({ preventScroll: true });
  activePanelPipeId = null;
  const pipePicker = document.querySelector("#pipe-picker");
  if (pipePicker) pipePicker.value = "";
  window.waterMap?.clearSelection();
}

function updatePipePanel(pipes, options = {}) {
  panelIsAdmin = options.isAdmin === true;
  panelPipesById = new Map(pipes.map((pipe) => [pipe.id, pipe]));
  if (activePanelPipeId) {
    renderPanelDetails();
    renderPanelActions();
  }
}

pipePanelClose?.addEventListener("click", closePanel);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && pipePanel && !pipePanel.hidden) closePanel();
});

window.openPanel = openPanel;
window.updatePipePanel = updatePipePanel;
window.refreshPanelActions = renderPanelActions;