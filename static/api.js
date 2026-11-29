const STATE_LABELS = {
  OPEN: "Open - normal service",
  SCHEDULED_SHUTDOWN: "Scheduled shutdown",
  CLOSED: "Closed - no water",
  UNDER_REPAIR: "Under repair",
  AWAITING_LEAK_TEST: "Awaiting leak test",
  PARTIALLY_OPEN: "Partially open - reduced pressure",
};

const list = document.querySelector("#pipe-list");
const message = document.querySelector("#message");
const loginForm = document.querySelector("#login-form");
const adminToggle = document.querySelector("#admin-toggle");
let isAdmin = false;
let rendered = false;

async function request(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || `Request failed (${response.status})`);
  }
  return data;
}

function makeElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function makeCard(pipe) {
  const card = makeElement("article", "pipe-card");
  card.dataset.pipeId = pipe.id;
  card.append(makeElement("h3", "", pipe.name));
  card.append(makeElement("p", "pipe-meta pipe-state"));
  card.append(makeElement("p", "pipe-meta pipe-effective"));
  card.append(makeElement("p", "pipe-meta pipe-cause"));
  card.append(makeElement("p", "pipe-meta pipe-reason"));
  card.append(makeElement("p", "pipe-meta pipe-eta"));
  card.append(makeElement("p", "pipe-meta pipe-scheduled-start"));
  if (isAdmin) card.append(makeStatusForm(pipe));
  return card;
}

function makeField(labelText, input, helpText) {
  const label = makeElement("label");
  label.append(makeElement("span", "", labelText), input);
  if (helpText) label.append(makeElement("small", "field-help", helpText));
  return label;
}

function makeStatusForm(pipe) {
  const form = makeElement("form", "status-form");
  const stateSelect = document.createElement("select");
  stateSelect.name = "state";
  stateSelect.required = true;
  const prompt = document.createElement("option");
  prompt.value = "";
  prompt.textContent = "Choose next status";
  prompt.disabled = true;
  prompt.selected = true;
  stateSelect.append(prompt);
  for (const state of pipe.allowed_next_states) {
    const option = document.createElement("option");
    option.value = state;
    option.textContent = STATE_LABELS[state];
    stateSelect.append(option);
  }
  const stateLabel = makeField("Change status", stateSelect);

  const reasonLabel = makeElement("label", "", "Reason");
  const reasonInput = document.createElement("input");
  reasonInput.name = "reason";
  reasonInput.value = pipe.reason || "";
  reasonLabel.replaceChildren(makeElement("span", "", "Reason"), reasonInput);

  const etaInput = document.createElement("input");
  etaInput.name = "eta";
  etaInput.type = "datetime-local";
  etaInput.step = "60";
  etaInput.value = pipe.eta || "";
  const etaLabel = makeField("", etaInput, "Use your local time.");

  const startInput = document.createElement("input");
  startInput.name = "scheduled_start";
  startInput.type = "datetime-local";
  startInput.step = "60";
  startInput.value = pipe.scheduled_start || "";
  const startLabel = makeField("Planned start date and time", startInput, "Use your local time.");

  const turnsInput = document.createElement("input");
  turnsInput.name = "level_or_turns";
  turnsInput.type = "number";
  turnsInput.min = "1";
  turnsInput.max = "34";
  turnsInput.value = pipe.turns || "";
  const turnsLabel = makeField(
    "Valve turns",
    turnsInput,
    "1-11: low pressure; 12-23: medium; 24-33: near normal; 34: fully open."
  );

  const submit = makeElement("button", "", "Save status");
  submit.type = "submit";
  form.append(stateLabel, reasonLabel, etaLabel, startLabel, turnsLabel, submit);
  stateSelect.addEventListener("change", () => updateStatusFields(
    stateSelect.value, reasonLabel, reasonInput, etaLabel, etaInput,
    startLabel, startInput, turnsLabel, turnsInput
  ));
  updateStatusFields(
    stateSelect.value, reasonLabel, reasonInput, etaLabel, etaInput,
    startLabel, startInput, turnsLabel, turnsInput
  );
  form.addEventListener("submit", (event) => saveStatus(event, pipe.id, form, submit));
  return form;
}

function updateStatusFields(
  state, reasonLabel, reasonInput, etaLabel, etaInput,
  startLabel, startInput, turnsLabel, turnsInput
) {
  const reasonRequired = state === "SCHEDULED_SHUTDOWN" || state === "CLOSED";
  reasonLabel.querySelector("span").textContent =
    reasonRequired ? "Reason (required)" : "Reason (optional)";
  reasonInput.required = reasonRequired;

  const etaLabels = {
    SCHEDULED_SHUTDOWN: "Expected end date and time",
    CLOSED: "Expected return date and time (optional)",
    UNDER_REPAIR: "Estimated repair completion",
    AWAITING_LEAK_TEST: "Leak test date and time",
  };
  const etaVisible = Object.hasOwn(etaLabels, state);
  etaLabel.hidden = !etaVisible;
  etaInput.disabled = !etaVisible;
  etaInput.required = state === "SCHEDULED_SHUTDOWN"
    || state === "UNDER_REPAIR"
    || state === "AWAITING_LEAK_TEST";
  etaLabel.querySelector("span").textContent = etaLabels[state] || "";

  const startVisible = state === "SCHEDULED_SHUTDOWN";
  startLabel.hidden = !startVisible;
  startInput.disabled = !startVisible;
  startInput.required = startVisible;

  const turnsVisible = state === "PARTIALLY_OPEN";
  turnsLabel.hidden = !turnsVisible;
  turnsInput.disabled = !turnsVisible;
  turnsInput.required = turnsVisible;
}

function formatDateTime(value) {
  if (!value) return "";
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return value;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

function updateCard(card, pipe) {
  card.querySelector(".pipe-state").textContent =
    `Status: ${STATE_LABELS[pipe.state] || pipe.state}`;
  const levels = ["No water", "Low pressure", "Medium pressure", "Near normal", "Full"];
  card.querySelector(".pipe-effective").textContent =
    `Effective water: ${levels[pipe.effective] || "Unknown"}`;
  const cause = pipe.cause_pipe_id && pipe.cause_pipe_id !== pipe.id
    ? `Blocked by: ${pipe.cause_name}`
    : "";
  card.querySelector(".pipe-cause").textContent = cause;
  card.querySelector(".pipe-reason").textContent = pipe.reason ? `Reason: ${pipe.reason}` : "";
  const etaLabel = {
    SCHEDULED_SHUTDOWN: "Expected end",
    CLOSED: "Expected return",
    UNDER_REPAIR: "Estimated repair completion",
    AWAITING_LEAK_TEST: "Leak test",
  }[pipe.state];
  card.querySelector(".pipe-eta").textContent = etaLabel && pipe.eta
    ? `${etaLabel}: ${formatDateTime(pipe.eta)}`
    : "";
  card.querySelector(".pipe-scheduled-start").textContent =
    pipe.state === "SCHEDULED_SHUTDOWN" && pipe.scheduled_start
      ? `Planned start: ${formatDateTime(pipe.scheduled_start)}`
      : "";
}

function renderPipes(pipes, force = false) {
  const editFormFocused = document.activeElement.closest?.(".status-form");
  if (!force && rendered && editFormFocused) {
    for (const pipe of pipes) {
      const card = list.querySelector(`[data-pipe-id="${CSS.escape(pipe.id)}"]`);
      if (card) updateCard(card, pipe);
    }
    return;
  }
  list.replaceChildren(...pipes.map(makeCard));
  for (const card of list.querySelectorAll(".pipe-card")) {
    const pipe = pipes.find((item) => item.id === card.dataset.pipeId);
    updateCard(card, pipe);
  }
  rendered = true;
}

async function refresh(force = false) {
  try {
    const [sessionInfo, pipes] = await Promise.all([
      request("/api/session"),
      request("/api/pipes"),
    ]);
    const changedAdmin = isAdmin !== sessionInfo.is_admin;
    isAdmin = sessionInfo.is_admin;
    adminToggle.textContent = isAdmin ? "Log out" : "Admin login";
    loginForm.hidden = isAdmin || loginForm.hidden;
    renderPipes(pipes, force || changedAdmin || !rendered);
  } catch (error) {
    message.textContent = error.message;
  }
}

async function saveStatus(event, pipeId, form, button) {
  event.preventDefault();
  const fields = new FormData(form);
  const state = fields.get("state");
  const payload = {
    state,
    reason: fields.get("reason"),
  };
  if (fields.has("eta")) payload.eta = fields.get("eta");
  if (fields.has("scheduled_start")) payload.scheduled_start = fields.get("scheduled_start");
  if (fields.has("level_or_turns")) payload.level_or_turns = Number(fields.get("level_or_turns"));
  button.disabled = true;
  try {
    const result = await request(`/api/pipes/${encodeURIComponent(pipeId)}/status`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    message.textContent = result.changes.length
      ? `Saved. ${result.changes.length} zone status update(s) detected.`
      : "Saved. No zone water status changed.";
    renderPipes(result.pipes, true);
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const fields = new FormData(loginForm);
  try {
    await request("/api/login", {
      method: "POST",
      body: JSON.stringify({
        username: fields.get("username"),
        password: fields.get("password"),
      }),
    });
    loginForm.reset();
    loginForm.hidden = true;
    message.textContent = "Admin logged in.";
    await refresh(true);
  } catch (error) {
    message.textContent = error.message;
  }
});

adminToggle.addEventListener("click", async () => {
  if (isAdmin) {
    try {
      await request("/api/logout", { method: "POST" });
      message.textContent = "Logged out.";
      await refresh(true);
    } catch (error) {
      message.textContent = error.message;
    }
  } else {
    loginForm.hidden = !loginForm.hidden;
  }
});

refresh();
window.setInterval(refresh, 5000);