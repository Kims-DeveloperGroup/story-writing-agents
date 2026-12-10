"use strict";

async function readCodexStatus(request, operation, data, current) {
  let status = await request(operation, data);
  while (status.status === "checking" && current()) {
    await new Promise(resolve => setTimeout(resolve, 100));
    if (!current()) return;
    status = await request("auth");
  }
  return current() ? status : undefined;
}

function createSharedFlows({ byId, button, request, writingHelp }) {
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
    if (!settings.open) settings.showModal();
    if (field) byId(field).focus();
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

  function preference(field, current) {
    const model = field === "model";
    const input = document.createElement("input");
    const label = document.createElement("label");
    const caption = document.createElement("span");
    label.className = "shared-field";
    caption.className = "eyebrow";
    caption.textContent = model ? "Custom model" : "Custom locale";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.maxLength = 256;
    input.placeholder = model ? "Enter a model ID" : "Custom locale";
    if (model) label.append(caption);
    else input.setAttribute("aria-label", "Custom locale");
    label.append(input);
    const cancel = () => openSettings(field);
    const apply = async value => {
      await request(field, { value });
      cancel();
    };
    const options = [["Use configured default", () => apply("default")]];
    if (!model) options.push(["Korean (ko)", () => apply("ko")]);
    const selected = current == null ? 0 : !model && current.toLowerCase() === "ko" ? 1 : -1;
    const applyInput = () => apply(input.value.trim());
    input.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229 &&
          !event.repeat && !event.metaKey && !event.altKey && !event.ctrlKey && !event.shiftKey) {
        event.preventDefault();
        run(applyInput);
      }
    });
    show({
      view: field,
      heading: model ? "Codex model override" : "Reply language",
      intro: model ? "Choose the default or supply a model supported by your Codex CLI." : "Choose a default or enter a supported locale.",
      contents: [choices(options, selected), label],
      buttons: [["Cancel", cancel, "", "Escape"], [model ? "Use entered model" : "Use entered locale", applyInput, "primary", "F9"]],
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
        ["Workspace and sessions", go("workspace-tools")],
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
        buttons: [["Settings", () => openSettings()], ["Back to writing", close, "primary", "Escape"]]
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
