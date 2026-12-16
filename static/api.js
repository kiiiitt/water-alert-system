const STATE_LABELS = {
  OPEN: "Open - normal service",
  SCHEDULED_SHUTDOWN: "Scheduled shutdown",
  CLOSED: "Closed - no water",
  UNDER_REPAIR: "Under repair",
  AWAITING_LEAK_TEST: "Awaiting leak test",
  PARTIALLY_OPEN: "Partially open - reduced pressure",
};
const STATES = Object.keys(STATE_LABELS);

const list = document.querySelector("#pipe-list");
const message = document.querySelector("#message");
const loginForm = document.querySelector("#login-form");
const adminToggle = document.querySelector("#admin-toggle");
const subscribeToggle = document.querySelector("#subscribe-toggle");
const subscribeForm = document.querySelector("#subscribe-form");
const subscribeClose = document.querySelector("#subscribe-close");
const loginClose = document.querySelector("#login-close");
const headerPanelBackdrop = document.querySelector("#header-panel-backdrop");
const subscribeMessage = document.querySelector("#subscribe-message");
const subscribeHint = document.querySelector("#subscribe-hint");
const subscribeSubmit = document.querySelector("#subscribe-submit");
const barangaySelect = document.querySelector("#subscribe-barangay");
const purokSelect = document.querySelector("#subscribe-purok");
const pipePicker = document.querySelector("#pipe-picker");
let clearHistoryButton = null;
let isAdmin = false;
let rendered = false;
let devMode = false;
let currentPipes = [];
let subscriptionOptionsLoaded = false;
let savedSubscriptions = [];
let savedSubscriptionsLoaded = false;
let pipePickerInitialized = false;
let saveCount = 0;

async function request(url, options = {}) {
  const response = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      "ngrok-skip-browser-warning": "true",
    },
    ...options,
  });
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || `Request failed (${response.status})`);
    error.status = response.status;
    throw error;
  }
  return data;
}

function makeElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function updatePurokOptions(selectedPurokId = "") {
  const barangayId = barangaySelect.value;
  const puroks = currentPipes.filter(
    (pipe) => pipe.level === 2 && pipe.parent_id === barangayId
  );
  const prompt = makeElement(
    "option",
    "",
    barangayId ? "Choose a zone" : "Choose a barangay first"
  );
  prompt.value = "";
  purokSelect.replaceChildren(prompt);
  for (const purok of puroks) {
    const option = makeElement("option", "", purok.name);
    option.value = purok.id;
    purokSelect.append(option);
  }
  purokSelect.disabled = !barangayId || !puroks.length;
  if (puroks.some((purok) => purok.id === selectedPurokId)) {
    purokSelect.value = selectedPurokId;
  }
}

function initializeSubscriptionOptions(pipes) {
  currentPipes = pipes;
  if (subscriptionOptionsLoaded) return;
  for (const barangay of pipes.filter((pipe) => pipe.level === 1)) {
    const option = makeElement("option", "", barangay.name);
    option.value = barangay.id;
    barangaySelect.append(option);
  }
  barangaySelect.addEventListener("change", () => {
    updatePurokOptions();
    updateSubscribeFormMode();
  });
  purokSelect.addEventListener("change", updateSubscribeFormMode);
  subscriptionOptionsLoaded = true;
  updatePurokOptions();
}

function initializePipePicker(pipes) {
  if (pipePickerInitialized) return;
  const appendPipeOption = (parent, pipe) => {
    const option = makeElement("option", "", pipe.name);
    option.value = pipe.id;
    parent.append(option);
  };
  const cityPipes = pipes.filter((pipe) => pipe.level === 0);
  if (cityPipes.length) {
    const group = document.createElement("optgroup");
    group.label = "Main supply";
    cityPipes.forEach((pipe) => appendPipeOption(group, pipe));
    pipePicker.append(group);
  }
  for (const barangay of pipes.filter((pipe) => pipe.level === 1)) {
    const group = document.createElement("optgroup");
    group.label = barangay.name;
    appendPipeOption(group, barangay);
    pipes
      .filter((pipe) => pipe.level === 2 && pipe.parent_id === barangay.id)
      .forEach((pipe) => appendPipeOption(group, pipe));
    pipePicker.append(group);
  }
  pipePicker.addEventListener("change", () => {
    const pipeId = pipePicker.value;
    if (!pipeId) return;
    if (!window.waterMap?.focus(pipeId)) window.openPanel?.(pipeId);
  });
  pipePickerInitialized = true;
}

function loadSavedSubscriptions() {
  try {
    const serialized = window.localStorage.getItem("water-alert-subscriptions");
    if (!serialized) return [];
    const subscriptions = JSON.parse(serialized);
    if (
      !Array.isArray(subscriptions)
      || subscriptions.some(
        (subscription) => (
          !subscription
          || typeof subscription.purok_id !== "string"
          || (
            subscription.unsubscribe_token !== undefined
            && typeof subscription.unsubscribe_token !== "string"
          )
        )
      )
    ) {
      throw new Error("Saved subscriptions have an invalid format.");
    }
    return subscriptions;
  } catch (error) {
    return [];
  }
}

function updateSubscribedPins() {
  window.waterMap?.setSubscribedPuroks?.(
    savedSubscriptions
      .filter((subscription) => subscription.status !== "pending")
      .map((subscription) => subscription.purok_id)
  );
}

function persistSavedSubscriptions() {
  try {
    window.localStorage.setItem(
      "water-alert-subscriptions",
      JSON.stringify(savedSubscriptions)
    );
  } catch (error) {
    // The server remains authoritative if local storage is unavailable.
  }
}

async function syncSavedSubscriptions() {
  const results = new Map();
  for (const subscription of [...savedSubscriptions]) {
    if (!subscription.unsubscribe_token) continue;
    try {
      const status = await request("/api/subscription-status", {
        method: "POST",
        body: JSON.stringify({
          unsubscribe_token: subscription.unsubscribe_token,
        }),
      });
      results.set(subscription.unsubscribe_token, status);
    } catch (error) {
      if (error.status === 404) results.set(subscription.unsubscribe_token, null);
      else message.textContent = error.message;
    }
  }
  if (!results.size) return;
  savedSubscriptions = savedSubscriptions.flatMap((subscription) => {
    if (!results.has(subscription.unsubscribe_token)) return [subscription];
    const status = results.get(subscription.unsubscribe_token);
    if (status === null) return [];
    return [{
      ...subscription,
      email: status.email,
      status: status.status,
      pending_email: status.pending_email || null,
    }];
  });
  persistSavedSubscriptions();
  updateSubscribedPins();
  window.refreshPanelActions?.();
  updateSubscribeFormMode();
}

function updateSubscribeFormMode() {
  const existing = purokSelect.value
    ? window.getSubscriptionForPurok(purokSelect.value)
    : null;
  const changing = Boolean(
    existing && existing.unsubscribe_token && existing.status !== "pending"
  );
  subscribeSubmit.textContent = changing ? "Change email" : "Subscribe";
  subscribeHint.textContent = changing
    ? `Alerts for this zone go to ${existing.email}. Enter the new address and `
      + `we will email it a confirmation link. ${existing.email} keeps getting `
      + "alerts until you confirm."
    : "";
}

async function unsubscribeSubscription(subscription, button) {
  if (button) button.disabled = true;
  try {
    const result = await request("/api/unsubscribe", {
      method: "POST",
      body: JSON.stringify({
        unsubscribe_token: subscription.unsubscribe_token,
      }),
    });
    savedSubscriptions = savedSubscriptions.filter(
      (saved) => saved.unsubscribe_token !== subscription.unsubscribe_token
    );
    persistSavedSubscriptions();
    updateSubscribedPins();
    message.textContent = result.message;
    await refresh(true);
    return true;
  } catch (error) {
    message.textContent = error.message;
    if (button) button.disabled = false;
    return false;
  }
}

window.getSubscriptionForPurok = (purokId) =>
  savedSubscriptions.find(
    (subscription) => subscription.purok_id === purokId
  ) || null;

window.unsubscribeSubscriptionForPurok = async (purokId) => {
  const subscription = window.getSubscriptionForPurok(purokId);
  if (!subscription) return false;
  if (!subscription.unsubscribe_token) {
    message.textContent =
      "Use the unsubscribe link in an alert email to stop this subscription.";
    return false;
  }
  return unsubscribeSubscription(subscription);
};

function openSubscribeForm(purokId = "") {
  loginForm.hidden = true;
  subscribeMessage.textContent = "";
  if (purokId) {
    const purok = currentPipes.find((pipe) => pipe.id === purokId);
    if (purok && purok.level === 2) {
      barangaySelect.value = purok.parent_id;
      updatePurokOptions(purok.id);
    }
  }
  updateSubscribeFormMode();
  subscribeForm.hidden = false;
  subscribeToggle.setAttribute("aria-expanded", "true");
  headerPanelBackdrop.hidden = false;
  subscribeClose.focus();
}

window.openSubscribeForm = openSubscribeForm;

function closeSubscribeForm() {
  subscribeForm.hidden = true;
  subscribeToggle.setAttribute("aria-expanded", "false");
  if (loginForm.hidden) headerPanelBackdrop.hidden = true;
}

async function submitSubscription(event) {
  event.preventDefault();
  subscribeMessage.textContent = "";
  const fields = new FormData(subscribeForm);
  const email = String(fields.get("email") || "").trim();
  const barangayId = barangaySelect.value;
  const purokId = purokSelect.value;
  if (!barangayId || !purokId) {
    subscribeMessage.textContent = "Choose a barangay and zone.";
    return;
  }
  if (!email.includes("@") || !email.includes(".")) {
    subscribeMessage.textContent = "Enter a valid email address.";
    return;
  }

  subscribeSubmit.disabled = true;
  try {
    const existing = window.getSubscriptionForPurok(purokId);
    let result;
    if (existing?.unsubscribe_token && existing.status !== "pending") {
      result = await request("/api/change-email", {
        method: "POST",
        body: JSON.stringify({
          unsubscribe_token: existing.unsubscribe_token,
          email,
        }),
      });
      savedSubscriptions = savedSubscriptions.map((subscription) => (
        subscription.unsubscribe_token === existing.unsubscribe_token
          ? { ...subscription, pending_email: result.pending_email }
          : subscription
      ));
    } else {
      if (
        existing?.unsubscribe_token
        && existing.email !== email.toLowerCase()
      ) {
        await request("/api/unsubscribe", {
          method: "POST",
          body: JSON.stringify({
            unsubscribe_token: existing.unsubscribe_token,
          }),
        });
        savedSubscriptions = savedSubscriptions.filter(
          (subscription) =>
            subscription.unsubscribe_token !== existing.unsubscribe_token
        );
        persistSavedSubscriptions();
        updateSubscribedPins();
        window.refreshPanelActions?.();
      }
      result = await request("/api/subscribe", {
        method: "POST",
        body: JSON.stringify({ email, purok_id: purokId }),
      });
      const token = result.unsubscribe_token
        || (
          existing?.unsubscribe_token
          && existing.email === email.toLowerCase()
            ? existing.unsubscribe_token
            : undefined
        );
      if (token) {
        savedSubscriptions = [
          ...savedSubscriptions.filter(
            (subscription) => subscription.purok_id !== purokId
          ),
          {
            purok_id: result.purok_id,
            email: result.email,
            status: "pending",
            unsubscribe_token: token,
          },
        ];
      }
    }
    persistSavedSubscriptions();
    updateSubscribedPins();
    window.refreshPanelActions?.();
    message.textContent = result.message;
    closeSubscribeForm();
    subscribeForm.reset();
    updatePurokOptions();
  } catch (error) {
    subscribeMessage.textContent = error.message;
  } finally {
    subscribeSubmit.disabled = false;
  }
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
  if (!isAdmin && pipe.level === 2) {
    const notifyButton = makeElement(
      "button",
      "notify-area",
      "Notify me about this area"
    );
    notifyButton.type = "button";
    notifyButton.addEventListener("click", () => openSubscribeForm(pipe.id));
    card.append(notifyButton);
  }
  let historyButton = null;
  let historyContainer = null;
  if (!isAdmin) {
    historyButton = makeElement("button", "history-toggle", "View history");
    historyButton.type = "button";
    historyContainer = makeElement("section", "pipe-history");
    historyContainer.hidden = true;
    historyButton.addEventListener("click", async () => {
      if (!historyContainer.hidden) {
        historyContainer.hidden = true;
        historyButton.textContent = "View history";
        return;
      }
      historyButton.disabled = true;
      try {
        await window.renderHistory(historyContainer, pipe.id);
        historyButton.textContent = "Hide history";
      } catch (error) {
        message.textContent = error.message;
      } finally {
        historyButton.disabled = false;
      }
    });
  }
  if (
    window.waterMap?.available
    && Array.isArray(pipe.coordinates)
    && pipe.coordinates.length >= 2
  ) {
    const mapButton = makeElement("button", "map-focus", "Show on map");
    mapButton.type = "button";
    mapButton.addEventListener("click", () => window.waterMap?.focus(pipe.id));
    card.append(mapButton);
  }
  if (!isAdmin) card.append(historyButton, historyContainer);
  if (isAdmin) card.append(makeStatusForm(pipe));
  return card;
}

function makeField(labelText, input, helpText) {
  const label = makeElement("label");
  label.append(makeElement("span", "", labelText), input);
  label.append(makeElement("small", "field-help", helpText));
  label.querySelector(".field-help").hidden = !helpText;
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
  for (const state of STATES) {
    const option = document.createElement("option");
    option.value = state;
    option.textContent = STATE_LABELS[state];
    stateSelect.append(option);
  }
  const stateLabel = makeField(
    "Change status",
    stateSelect,
    "All six statuses are listed; invalid transitions are rejected when saved."
  );

  const reasonInput = document.createElement("input");
  reasonInput.name = "reason";
  reasonInput.value = pipe.reason || "";
  const reasonLabel = makeField("Reason", reasonInput);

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
  turnsInput.max = "30";
  turnsInput.value = pipe.turns || "";
  const turnsLabel = makeField(
    "Valve turns",
    turnsInput,
    "1-10: low pressure; 11-20: medium; 21-29: near normal; 30: fully open."
  );

  const submit = makeElement("button", "", "Save status");
  submit.type = "submit";
  const status = makeElement("p", "status-form-status");
  status.setAttribute("role", "status");
  status.hidden = true;
  form.append(stateLabel, reasonLabel, etaLabel, startLabel, turnsLabel, submit, status);
  form.dataset.pipeKey = statusFormKey(pipe);
  stateSelect.addEventListener("change", () => updateStatusFields(
    stateSelect.value, reasonLabel, reasonInput, etaLabel, etaInput,
    startLabel, startInput, turnsLabel, turnsInput, submit
  ));
  updateStatusFields(
    stateSelect.value, reasonLabel, reasonInput, etaLabel, etaInput,
    startLabel, startInput, turnsLabel, turnsInput, submit
  );
  form.addEventListener("submit", (event) => saveStatus(event, pipe.id, form, submit));
  return form;
}

// the saved values a form starts from, so it's only rebuilt when they change
function statusFormKey(pipe) {
  return JSON.stringify([
    pipe.state, pipe.reason, pipe.eta, pipe.scheduled_start, pipe.turns,
  ]);
}

function isEditingForm(form) {
  return Boolean(form.elements.state.value) || form.contains(document.activeElement);
}

function setFormStatus(form, text, kind) {
  const status = form.querySelector(".status-form-status");
  status.className = `status-form-status status-form-status--${kind}`;
  status.textContent = text;
  status.hidden = false;
}

function updateStatusFields(
  state, reasonLabel, reasonInput, etaLabel, etaInput, startLabel, startInput,
  turnsLabel, turnsInput, submit
) {
  const hasState = Boolean(state);
  const reasonRequired = state === "SCHEDULED_SHUTDOWN" || state === "CLOSED";
  reasonLabel.querySelector("span").textContent =
    reasonRequired ? "Reason (required)" : "Reason (optional)";
  reasonInput.disabled = !hasState;
  reasonInput.required = reasonRequired;
  setFieldHelp(
    reasonLabel,
    hasState ? "" : "Choose a status to enable this field."
  );

  const etaLabels = {
    SCHEDULED_SHUTDOWN: "Expected end date and time",
    CLOSED: "Expected return date and time (optional)",
    UNDER_REPAIR: "Estimated repair completion",
    AWAITING_LEAK_TEST: "Leak test date and time",
  };
  const etaApplies = Object.hasOwn(etaLabels, state);
  etaInput.disabled = !hasState || !etaApplies;
  etaInput.required = state === "SCHEDULED_SHUTDOWN"
    || state === "UNDER_REPAIR"
    || state === "AWAITING_LEAK_TEST";
  etaLabel.querySelector("span").textContent = etaLabels[state] || "End or test time";
  setFieldHelp(
    etaLabel,
    !hasState
      ? "Choose a status to enable this field."
      : etaApplies
        ? "Use your local time."
        : "Not used for this status."
  );

  const startApplies = state === "SCHEDULED_SHUTDOWN";
  startInput.disabled = !hasState || !startApplies;
  startInput.required = startApplies;
  setFieldHelp(
    startLabel,
    !hasState
      ? "Choose a status to enable this field."
      : startApplies
        ? "Use your local time."
        : "Only used for a scheduled shutdown."
  );

  const turnsApplies = state === "PARTIALLY_OPEN";
  turnsInput.disabled = !hasState || !turnsApplies;
  turnsInput.required = turnsApplies;
  setFieldHelp(
    turnsLabel,
    !hasState
      ? "Choose a status to enable this field."
      : turnsApplies
        ? "1-10: low pressure; 11-20: medium; 21-29: near normal; 30: fully open."
        : "Only used for partial opening."
  );
  submit.disabled = !hasState;
}

function setFieldHelp(label, text) {
  const help = label.querySelector(".field-help");
  help.textContent = text;
  help.hidden = !text;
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

function findCard(pipeId) {
  return list.querySelector(`[data-pipe-id="${CSS.escape(pipeId)}"]`);
}

function renderPipes(pipes, force = false) {
  window.updatePipePanel?.(pipes, { isAdmin });
  window.waterMap?.update(pipes, { isAdmin, devMode });
  document.body.classList.toggle(
    "map-primary-view",
    !isAdmin && window.waterMap?.available === true
  );
  if (!force && rendered) {
    for (const pipe of pipes) {
      const card = findCard(pipe.id);
      if (!card) continue;
      updateCard(card, pipe);
      // never throw away a form the admin is still filling in
      const form = card.querySelector(".status-form");
      if (form && !isEditingForm(form) && form.dataset.pipeKey !== statusFormKey(pipe)) {
        form.replaceWith(makeStatusForm(pipe));
      }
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
    const savesBefore = saveCount;
    const [sessionInfo, pipes] = await Promise.all([
      request("/api/session"),
      request("/api/pipes"),
    ]);
    // a status was saved while this was loading, so these pipes may be out of date
    if (savesBefore !== saveCount) return refresh(force);
    initializeSubscriptionOptions(pipes);
    initializePipePicker(pipes);
    if (!savedSubscriptionsLoaded) {
      savedSubscriptions = loadSavedSubscriptions();
      savedSubscriptionsLoaded = true;
      await syncSavedSubscriptions();
    }
    updateSubscribedPins();
    const changedAdmin = isAdmin !== sessionInfo.is_admin;
    isAdmin = sessionInfo.is_admin;
    devMode = sessionInfo.dev_mode;
    adminToggle.textContent = isAdmin ? "Log out" : "Admin login";
    loginForm.hidden = isAdmin || loginForm.hidden;
    const adminTools = document.querySelector("#admin-tools");
    if (isAdmin && !clearHistoryButton) {
      clearHistoryButton = makeElement("button", "clear-history", "Clear history");
      clearHistoryButton.type = "button";
      clearHistoryButton.addEventListener("click", async () => {
        if (!window.confirm(
          "Warning: This permanently deletes all pipe history and cannot be undone. Continue?"
        )) return;
        clearHistoryButton.disabled = true;
        try {
          await request("/api/admin/clear-history", { method: "POST" });
          message.textContent = "History cleared.";
          await refresh(true);
        } catch (error) {
          message.textContent = error.message;
        } finally {
          clearHistoryButton.disabled = false;
        }
      });
      adminTools.append(clearHistoryButton);
      adminTools.hidden = false;
    } else if (!isAdmin && clearHistoryButton) {
      clearHistoryButton.remove();
      clearHistoryButton = null;
      adminTools.hidden = true;
    }
    renderPipes(pipes, force || changedAdmin || !rendered);
  } catch (error) {
    message.textContent = error.message;
  }
}

async function saveStatus(event, pipeId, form, button) {
  event.preventDefault();
  const fields = new FormData(form);
  const state = fields.get("state");
  const eta = fields.get("eta");
  const scheduledStart = fields.get("scheduled_start");
  if (
    state === "SCHEDULED_SHUTDOWN"
    && eta
    && scheduledStart
    && eta < scheduledStart
  ) {
    setFormStatus(
      form, "The expected end must be on or after the planned start.", "error"
    );
    return;
  }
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
    saveCount += 1;
    renderPipes(result.pipes);
    // reset only the saved form, other cards may have edits in progress
    const savedForm = makeStatusForm(result.pipes.find((pipe) => pipe.id === pipeId));
    findCard(pipeId).querySelector(".status-form").replaceWith(savedForm);
    setFormStatus(
      savedForm,
      result.changes.length
        ? `Saved. ${result.changes.length} zone status update(s) detected.`
        : "Saved. No zone water status changed.",
      "saved"
    );
  } catch (error) {
    setFormStatus(form, error.message, "error");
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
    closeLoginForm();
    message.textContent = "Admin logged in.";
    await refresh(true);
  } catch (error) {
    message.textContent = error.message;
  }
});

function openLoginForm() {
  closeSubscribeForm();
  loginForm.hidden = false;
  adminToggle.setAttribute("aria-expanded", "true");
  headerPanelBackdrop.hidden = false;
  loginClose.focus();
}

function closeLoginForm() {
  loginForm.hidden = true;
  adminToggle.setAttribute("aria-expanded", "false");
  if (subscribeForm.hidden) headerPanelBackdrop.hidden = true;
  adminToggle.focus();
}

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
    if (loginForm.hidden) openLoginForm();
    else closeLoginForm();
  }
});

loginClose.addEventListener("click", closeLoginForm);
headerPanelBackdrop.addEventListener("click", () => {
  if (!subscribeForm.hidden) closeSubscribeForm();
  if (!loginForm.hidden) closeLoginForm();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && (!subscribeForm.hidden || !loginForm.hidden)) {
    if (!subscribeForm.hidden) closeSubscribeForm();
    else closeLoginForm();
  }
});

subscribeToggle.addEventListener("click", () => {
  if (subscribeForm.hidden) {
    openSubscribeForm();
  } else {
    closeSubscribeForm();
  }
});

subscribeClose.addEventListener("click", closeSubscribeForm);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && savedSubscriptionsLoaded) {
    void syncSavedSubscriptions();
  }
});
subscribeForm.addEventListener("submit", submitSubscription);

refresh();
window.setInterval(refresh, 5000);