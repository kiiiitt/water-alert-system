const STATES = [
  "OPEN",
  "SCHEDULED_SHUTDOWN",
  "CLOSED",
  "UNDER_REPAIR",
  "AWAITING_LEAK_TEST",
  "PARTIALLY_OPEN",
];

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
  if (isAdmin) card.append(makeStatusForm(pipe));
  return card;
}

function makeStatusForm(pipe) {
  const form = makeElement("form", "status-form");
  const stateLabel = makeElement("label", "", "State");
  const stateSelect = document.createElement("select");
  stateSelect.name = "state";
  for (const state of STATES) {
    const option = document.createElement("option");
    option.value = state;
    option.textContent = state.replaceAll("_", " ");
    stateSelect.append(option);
  }
  stateSelect.value = pipe.state;
  stateLabel.append(stateSelect);

  const reasonLabel = makeElement("label", "", "Reason");
  const reasonInput = document.createElement("input");
  reasonInput.name = "reason";
  reasonInput.value = pipe.reason || "";
  reasonLabel.append(reasonInput);

  const etaLabel = makeElement("label", "", "ETA / test time");
  const etaInput = document.createElement("input");
  etaInput.name = "eta";
  etaInput.value = pipe.eta || "";
  etaLabel.append(etaInput);

  const startLabel = makeElement("label", "", "Planned start");
  const startInput = document.createElement("input");
  startInput.name = "scheduled_start";
  startInput.value = pipe.scheduled_start || "";
  startLabel.append(startInput);

  const turnsLabel = makeElement("label", "", "Valve turns (partial opening)");
  const turnsInput = document.createElement("input");
  turnsInput.name = "level_or_turns";
  turnsInput.type = "number";
  turnsInput.min = "1";
  turnsInput.max = "34";
  turnsInput.value = pipe.turns || "";
  turnsLabel.append(turnsInput);

  const submit = makeElement("button", "", "Save status");
  submit.type = "submit";
  form.append(stateLabel, reasonLabel, etaLabel, startLabel, turnsLabel, submit);
  form.addEventListener("submit", (event) => saveStatus(event, pipe.id, form, submit));
  return form;
}

function updateCard(card, pipe) {
  card.querySelector(".pipe-state").textContent = `State: ${pipe.state}`;
  const levels = ["No water", "Low pressure", "Medium pressure", "Near normal", "Full"];
  card.querySelector(".pipe-effective").textContent =
    `Effective water: ${levels[pipe.effective] || "Unknown"}`;
  const cause = pipe.cause_pipe_id && pipe.cause_pipe_id !== pipe.id
    ? `Blocked by: ${pipe.cause_name}`
    : "";
  card.querySelector(".pipe-cause").textContent = cause;
  card.querySelector(".pipe-reason").textContent = pipe.reason ? `Reason: ${pipe.reason}` : "";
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
    eta: fields.get("eta"),
    scheduled_start: fields.get("scheduled_start"),
  };
  if (state === "PARTIALLY_OPEN" && fields.get("level_or_turns")) {
    payload.level_or_turns = Number(fields.get("level_or_turns"));
  }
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