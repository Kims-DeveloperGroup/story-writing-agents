"use strict";

const byId = id => document.getElementById(id);
const settings = byId("settings");
const prompt = byId("prompt");
const calls = new Map();
let sequence = 0;
let current;
let submitPrompt;
let modalBusy = false;
let closedView = false;
let activeArchive;
const writingEditor = createStoryEditor({
  request, button, report: notice, signIn: showSignIn, pauseSession: () => workspaceFlows.pause()
});
const workspaceFlows = createWorkspaceFlows({
  request, button, getState: () => current, editor: writingEditor, report: notice,
  onClosed: closed => {
    closedView = closed;
    render(current);
  }
});
const archive = createStoryArchive({
  request, button, report: notice, showWorkspace: workspaceFlows.menu,
  showHelp, showSettings, chooseWorkspace: workspaceFlows.chooseWorkspace, openWorkspace: workspaceFlows.openWorkspace
});

window.storyReceive = message => {
  const call = calls.get(message.id);
  if (!call) return;
  calls.delete(message.id);
  try {
    if (message.state) render(message.state);
    if (message.ok) call.resolve(message.result);
    else call.reject(new Error(message.error || "Story could not complete the action."));
  } catch (error) {
    call.reject(error);
  }
};

function request(action, data = {}) {
  return new Promise((resolve, reject) => {
    const host = window.webkit?.messageHandlers?.story;
    if (!host) {
      reject(new Error("Open this workspace with story gui."));
      return;
    }
    const id = ++sequence;
    calls.set(id, { resolve, reject });
    try {
      host.postMessage({ id, action, data });
    } catch (error) {
      calls.delete(id);
      reject(error);
    }
  });
}

function notice(message) {
  const node = byId("app-notice");
  node.textContent = message || "";
  node.hidden = !message;
}

async function action(name, data) {
  try {
    await request(name, data);
  } catch (error) {
    if (settings.open) showPrompt({ title: "Settings", description: error.message });
    else notice(error.message);
  }
}

function button(label, handler, style) {
  const result = document.createElement("button");
  result.type = "button";
  result.textContent = label;
  if (style) result.className = style;
  result.addEventListener("click", handler);
  return result;
}

function sessionCard(item, index) {
  const card = document.createElement("article");
  card.className = "session-card";
  const heading = document.createElement("h3");
  heading.textContent = item.name;
  const description = document.createElement("p");
  description.textContent = item.description || "Local writing session";
  const badge = document.createElement("span");
  badge.className = item.ready ? "badge ready" : "badge";
  badge.textContent = item.ready ? "Ready" : item.state.replaceAll("_", " ");
  const open = button("Open session", () => workspaceFlows.openSession(item), index === 0 && item.ready ? "primary" : undefined);
  open.setAttribute("aria-label", "Open " + item.name);
  card.append(heading, description, badge, open);
  return card;
}

function render(state) {
  current = state;
  workspaceFlows.update(state);
  document.documentElement.dataset.theme = state.theme;
  byId("workspace-name").textContent = state.workspace.name;
  byId("workspace-path").textContent = state.workspace.path;
  const editing = writingEditor.update(state, workspaceFlows.showDocumentPicker());
  const archived = !closedView && state.workspace.kind === "archive";
  const initialized = state.workspace.kind === "writing";
  document.body.classList.toggle("workspace-is-closed", closedView);
  document.body.classList.toggle("archive-active", archived);
  byId("workspace-closed").hidden = !closedView;
  byId("archive-view").hidden = !archived;
  byId("workspace-lobby").hidden = editing || archived || closedView;
  byId("lobby-footer").hidden = byId("workspace-lobby").hidden;
  if (activeArchive && (!archived || activeArchive !== state.workspace.path)) archive.close();
  activeArchive = archived ? state.workspace.path : null;
  if (archived) archive.update(state);
  byId("view-name").textContent = closedView ? "Closed" : archived ? state.workspace.name + " · v2 archive" :
    editing ? state.workspace.name : "Workspace lobby";
  byId("workspace-format").dataset.initialized = String(initialized);
  byId("workspace-format").textContent = initialized ? "Story v3 workspace" : "Select a Story workspace";
  byId("screen-title").textContent = initialized ? "Writing sessions" : "Open a workspace";
  byId("screen-description").textContent = initialized ? "Open a local session to continue writing." :
    "Choose an existing workspace or initialize a new folder.";
  const newButton = byId("new-session");
  newButton.textContent = state.session ? "Back to lobby" : initialized ? "+ New session" : "Open workspace";
  byId("archive-link").hidden = Boolean(state.session);
  const list = byId("session-list");
  if (state.session) {
    const paths = document.createElement("ul");
    for (const path of state.manuscripts) {
      const entry = document.createElement("li");
      entry.className = "path";
      entry.textContent = path;
      paths.append(entry);
    }
    if (!state.manuscripts.length) paths.textContent = "No saved manuscripts yet.";
    list.replaceChildren(paths);
  } else if (state.sessions.length) {
    list.replaceChildren(...workspaceFlows.sessionChoices(state).map(sessionCard));
  } else {
    const empty = document.createElement("p");
    empty.textContent = "No writing sessions yet.";
    list.replaceChildren(...(initialized ? [empty] : []));
  }
  for (const field of ["model", "language"]) {
    const target = byId(field + "-value");
    target.textContent = state[field];
    target.title = state[field];
  }
  byId("progress").setAttribute("aria-checked", String(state.progress));
  for (const choice of document.querySelectorAll("[data-theme-value]")) {
    choice.setAttribute("aria-pressed", String(choice.dataset.themeValue === state.theme));
  }
  notice(state.notice);
}

function showPrompt({ title, description = "", input, options = [], submit, submitLabel = "Continue" }) {
  byId("prompt-title").textContent = title;
  byId("prompt-description").textContent = description;
  byId("prompt-description").hidden = !description;
  const optionButtons = options.map(([label, run]) => button(label, () => runPrompt(run)));
  byId("prompt-options").replaceChildren(...optionButtons);
  byId("prompt-field").hidden = !input;
  byId("prompt-label").textContent = input || "";
  byId("prompt-input").value = "";
  byId("prompt-submit").hidden = !submit;
  byId("prompt-submit").textContent = submitLabel;
  const close = prompt.querySelector("[data-close]");
  close.textContent = submit || options.length ? "Cancel" : "Done";
  const error = byId("prompt-error");
  error.textContent = "";
  error.hidden = true;
  submitPrompt = submit;
  if (!prompt.open) prompt.showModal();
  if (input) byId("prompt-input").focus();
}

async function runPrompt(run) {
  if (modalBusy) return;
  modalBusy = true;
  try {
    await run();
    prompt.close();
  } catch (error) {
    const node = byId("prompt-error");
    node.textContent = error.message;
    node.hidden = false;
  } finally {
    modalBusy = false;
  }
}

function editPreference(field, title) {
  const options = [["Use workspace default", () => request(field, { value: "default" })]];
  if (field === "language") options.push(["Korean (ko)", () => request(field, { value: "ko" })]);
  showPrompt({
    title,
    description: "Current value · " + current[field],
    input: "Enter an override",
    options,
    submitLabel: "Apply",
    submit: value => request(field, { value })
  });
}

function showSettings() {
  if (current && !settings.open) settings.showModal();
}

function showHelp() {
  if (current?.session) return writingEditor.help();
  showPrompt({
    title: "Help",
    description: "Open or create a local session to choose a document. Settings is available from the top bar."
  });
}

byId("settings-toggle").addEventListener("click", showSettings);
byId("new-session").addEventListener("click", () => {
  if (!current) return;
  if (current.session) workspaceFlows.pause();
  else if (current.workspace.kind === "writing") workspaceFlows.newSession();
  else workspaceFlows.chooseWorkspace();
});
byId("reopen-workspace").addEventListener("click", () => workspaceFlows.chooseWorkspace());
byId("inspect").addEventListener("click", () => workspaceFlows.inspect().catch(error => notice(error.message)));
byId("workspace-tools").addEventListener("click", workspaceFlows.menu);
byId("archive").addEventListener("click", () => workspaceFlows.chooseWorkspace(true));
byId("help").addEventListener("click", showHelp);
byId("model").addEventListener("click", () => editPreference("model", "Codex model"));
byId("language").addEventListener("click", () => editPreference("language", "Reply language"));
byId("progress").addEventListener("click", () => action("progress", { value: !current.progress }));
async function showSignIn() {
  try {
    const status = await request("auth");
    showPrompt({ title: "Codex sign-in status", description: status.lines.join("\n") });
  } catch (error) {
    showPrompt({ title: "Codex sign-in status", description: error.message });
  }
}
byId("auth").addEventListener("click", showSignIn);
for (const choice of document.querySelectorAll("[data-theme-value]")) {
  choice.addEventListener("click", () => action("theme", { value: choice.dataset.themeValue }));
}
for (const close of document.querySelectorAll("[data-close]")) {
  close.addEventListener("click", () => {
    if (!modalBusy) byId(close.dataset.close).close();
  });
}
prompt.addEventListener("cancel", event => {
  if (modalBusy) event.preventDefault();
});

window.addEventListener("keydown", event => {
  if (event.defaultPrevented || event.isComposing || !["Tab", "Escape"].includes(event.key)) return;
  const [dialog, other] = document.querySelectorAll("dialog[open]");
  if (other || !dialog?.matches("#workspace-dialog, #archive-dialog")) return;
  event.preventDefault();
  if (event.key === "Escape") {
    dialog.dispatchEvent(new Event("cancel", { cancelable: true }));
    return;
  }
  const controls = [...dialog.querySelectorAll("button, input, select, textarea, a[href], [tabindex]")]
    .filter(control => control.tabIndex >= 0 && !control.matches(":disabled") && control.getClientRects().length);
  if (!controls.length) return;
  const index = controls.indexOf(document.activeElement);
  const next = index < 0 ? (event.shiftKey ? controls.length - 1 : 0) :
    (index + (event.shiftKey ? controls.length - 1 : 1)) % controls.length;
  controls[next].focus();
});
const submitButton = byId("prompt-submit");
const submit = () => {
  const value = byId("prompt-input").value.trim();
  if (value && submitPrompt) runPrompt(() => submitPrompt(value));
};
submitButton.addEventListener("click", submit);
byId("prompt-input").addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.isComposing) submit();
});

action("state");
