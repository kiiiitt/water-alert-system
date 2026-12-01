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