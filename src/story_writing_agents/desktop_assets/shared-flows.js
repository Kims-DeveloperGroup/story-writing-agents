"use strict";

// The existing waiting card owns this bounded, noninteractive text projection.
function renderWaitingSummary(node, text) {
  if (!text) {
    node.hidden = true;
    node.replaceChildren();
    return;
  }
  node.hidden = false;
  if (!node.firstElementChild) {
    const label = document.createElement("span");
    label.className = "waiting-summary-label";
    const copy = document.createElement("div");
    copy.className = "waiting-summary-copy";
    node.append(label, copy);
  }
  const [label, copy] = node.children;
  if (copy.textContent !== text) copy.textContent = text;
  const omitted = text.startsWith("…") || copy.scrollHeight > copy.clientHeight + 1;
  label.textContent = omitted ? "Reasoning summary · …" : "Reasoning summary";
  copy.scrollTop = copy.scrollHeight;
}

async function readCodexStatus(request, operation, data, current) {
  let status = await request(operation, data);
  while (status.status === "checking" && current()) {
    await new Promise(resolve => setTimeout(resolve, 100));
    if (!current()) return;
    status = await request("auth");
  }
  return current() ? status : undefined;
}

function createSharedFlows({ byId, button, request, writingHelp, showSettings }) {
  const dialog = byId("shared-dialog");
  const title = byId("shared-title");
  const description = byId("shared-description");
  const fields = byId("shared-fields");
  const actions = byId("shared-actions");
  const error = byId("shared-error");
  const settings = byId("settings");
  let pending;
  let screen = 0;
  let back;
  let authFromSettings = false;

  function close() {
    screen++;
    pending = undefined;
    dialog.close();
  }

  function openSettings(field) {
    close();
    showSettings(field);
  }

  function run(action) {
    if (pending) return;
    const operation = Symbol();
    pending = operation;
    error.hidden = true;
    Promise.resolve().then(action).catch(failure => {
      if (pending === operation) {
        error.textContent = failure.message;
        error.hidden = false;
      }
    }).finally(() => {
      if (pending === operation) pending = undefined;
    });
  }

  function activate(action) {
    if (action === closeSignIn) closeSignIn();
    else run(action);
  }

  function control([label, action, style, shortcut]) {
    const node = button(label, () => activate(action), style);
    if (shortcut) node.setAttribute("aria-keyshortcuts", shortcut);
    return node;
  }

  function show({ view, heading, intro, contents = [], buttons, cancel = close, focus }) {
    if (settings.open) settings.close();
    dialog.dataset.view = view;
    title.textContent = heading;
    description.textContent = intro;
    fields.replaceChildren(...contents);
    actions.replaceChildren(...buttons.map(control));
    error.hidden = true;
    back = cancel;
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
    (focus || actions.firstElementChild).focus({ preventScroll: true });
  }

  function details(heading, detail, kind) {
    const panel = document.createElement("div");
    panel.className = "shared-status " + kind;
    const label = document.createElement("strong");
    label.textContent = heading;
    const explanation = document.createElement("p");
    explanation.textContent = detail;
    panel.append(label, explanation);
    return panel;
  }

  function choices(definitions, selected = -1) {
    const list = document.createElement("div");
    list.className = "shared-choices";
    list.append(...definitions.map((item, index) => {
      const option = control([...item, "quiet"]);
      if (index === selected) option.setAttribute("aria-current", "true");
      return option;
    }));
    return list;
  }

  function preference(current) {
    const input = document.createElement("input");
    const label = document.createElement("label");
    label.className = "shared-field";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.maxLength = 256;
    input.placeholder = "Custom locale";
    input.setAttribute("aria-label", "Custom locale");
    label.append(input);
    const cancel = () => openSettings("language");
    const apply = async value => {
      await request("language", { value });
      cancel();
    };
    const options = [["Use configured default", () => apply("default")], ["Korean (ko)", () => apply("ko")]];
    const selected = current == null ? 0 : current.toLowerCase() === "ko" ? 1 : -1;
    const applyInput = () => apply(input.value.trim());
    input.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229 &&
          !event.repeat && !event.metaKey && !event.altKey && !event.ctrlKey && !event.shiftKey) {
        event.preventDefault();
        run(applyInput);
      }
    });
    show({
      view: "language",
      heading: "Reply language",
      intro: "Choose a default or enter a supported locale.",
      contents: [choices(options, selected), label],
      buttons: [["Cancel", cancel, "", "Escape"], ["Use entered locale", applyInput, "primary", "F9"]],
      cancel
    });
    fields.querySelector("button").focus();
  }

  function help() {
    const go = id => () => {
      close();
      byId(id).click();
    };
    show({
      view: "help",
      heading: "Help and actions",
      intro: "Press the key beside a button to run it. Use Tab to leave a text field before pressing a number or letter.",
      contents: [choices([
        ["Writing and editor", () => { close(); writingHelp(help); }],
        ["Settings and Codex", () => openSettings()],
        ["Read-only v2 archive", go("archive")]
      ])],
      buttons: [["Back", close, "", "Escape"]]
    });
    fields.querySelector("button").focus();
  }

  function closeSignIn() {
    if (authFromSettings) openSettings("auth");
    else close();
  }

  async function readStatus(operation, data) {
    const shown = screen;
    const status = await readCodexStatus(request, operation, data, () => screen === shown && dialog.open);
    if (status) renderSignIn(status);
  }

  function renderSignIn(status, showSummary = false) {
    const refresh = () => readStatus("auth-refresh");
    const refreshButton = ["Refresh status", refresh, "", "F8"];
    const closeButton = ["Close", closeSignIn, "", "Escape"];
    if (status.status === "signing_in") {
      const cancel = () => readStatus("auth-cancel", { token: status.pending });
      const next = document.createElement("p");
      next.textContent = "After signing in, return to Story and refresh the status.";
      show({
        view: "auth-pending",
        heading: "Continue in Codex",
        intro: "The sign-in action opens the native Codex authentication flow.",
        contents: [next],
        buttons: [["Cancel", cancel, "", "Escape"], ["Refresh status", refresh, "primary", "F8"]],
        cancel
      });
      return;
    }
    if (status.status === "authenticated") {
      show({
        view: "auth-connected",
        heading: "Codex connected",
        intro: "Story checked the native Codex sign-in status.",
        contents: [details("Signed in", "Codex is available for advice.", "success")],
        buttons: [["Settings", () => openSettings(authFromSettings ? "auth" : undefined)], ["Back to writing", close, "primary", "Escape"]]
      });
      return;
    }
    const missing = status.status === "unavailable";
    function unavailable() {
      const cancel = () => renderSignIn(status, true);
      show({
        view: "auth-unavailable",
        heading: missing ? "Codex is unavailable" : "If Codex is unavailable",
        intro: missing ? "Story could not find the native Codex CLI." : "Story found the native Codex CLI.",
        contents: [details("Advice unavailable", "Install Codex CLI to use Ask or Review.", "danger")],
        buttons: [["Back", cancel, "", "Escape"], ["Continue writing", close, "primary"]],
        cancel
      });
    }
    if (missing && !showSummary) return unavailable();
    const signedOut = status.status === "unauthenticated";
    const buttons = [closeButton];
    if (missing || signedOut) buttons.push(["Codex unavailable", unavailable, "quiet"]);
    buttons.push(refreshButton);
    if (signedOut) buttons.push(["Sign in to Codex", () => readStatus("auth-start"), "primary", "F9"]);
    show({
      view: "auth",
      heading: "Codex sign-in status",
      intro: "Local editing, Save and Git operations remain available.",
      contents: [details(
        signedOut ? "Sign-in required" : "Status could not be checked",
        signedOut ? "Sign in to use Ask, Review and Lead warning explanations." : "Refresh status to check the native Codex CLI again.",
        "warning"
      )],
      buttons,
      cancel: closeSignIn
    });
  }

  function signIn() {
    authFromSettings = settings.open;
    show({
      view: "auth",
      heading: "Codex sign-in status",
      intro: "Checking the native Codex CLI.",
      buttons: [["Close", closeSignIn, "", "Escape"]],
      cancel: closeSignIn
    });
    run(() => readStatus("auth-refresh"));
  }

  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    if (back) activate(back);
  });

  return { help, preference, signIn };
}

function createAgentSettings({ byId, request, getWorkspace }) {
  const dialog = byId("settings");
  const agent = byId("settings-agent");
  const fields = {
    provider: byId("settings-provider"),
    model: byId("settings-model"),
    effort: byId("settings-effort")
  };
  const status = byId("agent-settings-status");
  let workspace;
  let selected;
  let snapshot;
  let pending = false;
  let error = "";
  let retry;
  let revision = 0;

  function currentWorkspace() {
    const location = getWorkspace();
    return location?.kind === "writing" ? location.path : null;
  }

  function isCurrent(read) {
    return dialog.open && workspace !== null && workspace === currentWorkspace() && revision === read;
  }

  function setOptions(control, options, selectedValue) {
    const items = options.map(({ value, label, disabled }) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      option.disabled = Boolean(disabled);
      return option;
    });
    control.replaceChildren(...items);
    control.value = selectedValue;
    control.title = control.selectedOptions[0]?.textContent || "";
  }

  function setChoices(control, choices, override, effective) {
    const label = !override && effective ? "Configured default (" + effective + ")" : "Configured default";
    const options = [{ value: "", label }, ...choices];
    if (override && !choices.some(choice => choice.value === override)) {
      options.push({ value: override, label: override + " · Unavailable", disabled: true });
    }
    setOptions(control, options, override || "");
  }

  function render() {
    const agents = snapshot?.agents || [];
    const profile = agents.find(item => item.agent === selected) || agents[0];
    selected = profile?.agent || selected;
    const hasWorkspace = typeof workspace === "string";
    setOptions(agent, agents.length ? agents.map(item => ({ value: item.agent, label: item.label })) :
      [{ value: "", label: "Choose an agent" }], profile?.agent || "");
    agent.disabled = !hasWorkspace || Boolean(error && !profile);

    const codex = profile?.provider === "codex";
    setChoices(fields.provider, [
      { value: "codex", label: "Codex" },
      { value: "antigravity", label: "AGY · Unsupported", disabled: true }
    ], profile?.providerOverride, profile && (codex ? "Codex" : "AGY · Unsupported"));
    fields.provider.disabled = pending || !profile;

    const models = snapshot?.models || [];
    const model = models.find(item => item.identity === profile?.model);
    setChoices(fields.model, models.map(item => ({ value: item.identity, label: item.label })),
      profile?.modelOverride, model?.label || profile?.model);
    fields.model.disabled = pending || !codex || !models.length;

    const efforts = model?.efforts || [];
    setChoices(fields.effort, efforts.map(item => ({ value: item.identity, label: item.label })),
      profile?.effortOverride, profile?.effort);
    fields.effort.disabled = pending || !codex || !efforts.length;

    const message = error || (
      !hasWorkspace ? "Open a v3 writing workspace to change agent settings." :
      profile && !codex ? "Choose Codex to select a model and reasoning level." :
      !snapshot || snapshot.catalogState === "loading" ? "Loading Codex models…" :
      snapshot.catalogState !== "ready" ? "Codex model list unavailable." :
      !model ? "Choose a listed model to see its reasoning levels." :
      !efforts.length ? "No reasoning levels are listed for this model." : ""
    );
    status.textContent = message;
    status.hidden = !message;
  }

  async function refresh(read, afterEdit = false) {
    if (!isCurrent(read)) return;
    try {
      const result = await request("advice-settings");
      if (!isCurrent(read)) return;
      if (afterEdit || !snapshot || snapshot.catalogState !== "loading" || result.catalogState !== "loading") {
        snapshot = result;
        render();
      }
      if (result.catalogState === "loading") retry = setTimeout(() => refresh(read), 150);
    } catch (failure) {
      if (!isCurrent(read)) return;
      snapshot = undefined;
      error = failure.message;
      render();
    }
  }

  function sync() {
    const next = dialog.open ? currentWorkspace() : undefined;
    if (next === workspace) return;
    clearTimeout(retry);
    const read = ++revision;
    workspace = next;
    snapshot = undefined;
    pending = false;
    error = "";
    if (!dialog.open) return;
    render();
    if (workspace !== null) refresh(read);
  }

  agent.addEventListener("change", () => {
    selected = agent.value;
    render();
  });
  for (const [field, control] of Object.entries(fields)) {
    control.addEventListener("change", async () => {
      if (!isCurrent(revision) || !snapshot) return;
      if (pending) {
        render();
        return;
      }
      clearTimeout(retry);
      const read = ++revision;
      const value = control.value || null;
      const targetAgent = selected;
      const hadFocus = document.activeElement === control;
      pending = true;
      error = "";
      for (const setting of Object.values(fields)) setting.disabled = true;
      try {
        await request("advice-setting", { agent: targetAgent, field, value });
      } catch (failure) {
        if (isCurrent(read)) error = failure.message;
      }
      if (!isCurrent(read)) return;
      // Refresh the saved values even if the write failed after validation.
      await refresh(read, true);
      if (!isCurrent(read)) return;
      pending = false;
      render();
      const lostFocus = document.activeElement === document.body || document.activeElement === dialog;
      if (hadFocus && lostFocus && selected === targetAgent && !control.disabled) control.focus();
    });
  }
  dialog.addEventListener("close", sync);
  return { sync };
}
