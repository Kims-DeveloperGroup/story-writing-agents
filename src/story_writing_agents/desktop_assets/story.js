"use strict";

const byId = id => document.getElementById(id);
const settings = byId("settings");
const prompt = byId("prompt");
const calls = new Map();
let sequence = 0;
let current;
let submitPrompt;
let modalBusy = false;
const writingEditor = createStoryEditor({ request, button, report: notice, signIn: showSignIn });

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
  const open = button("Open session", () => action("open-session", { name: item.name }), index === 0 ? "primary" : undefined);
  open.disabled = !item.ready;
  open.setAttribute("aria-label", "Open " + item.name);
  card.append(heading, description, badge, open);
  return card;
}

function render(state) {
  current = state;
  document.documentElement.dataset.theme = state.theme;
  byId("workspace-name").textContent = state.workspace.name;
  byId("workspace-path").textContent = state.workspace.path;
  const editing = writingEditor.update(state);
  byId("view-name").textContent = editing ? state.workspace.name : "Workspace lobby";
  byId("screen-title").textContent = state.session ? "Writing session" : "Writing sessions";
  byId("screen-description").textContent = state.session || "Open a local session to continue writing.";
  const newButton = byId("new-session");
  newButton.textContent = state.session ? "Back to lobby" : "+ New session";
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
    list.replaceChildren(...state.sessions.map(sessionCard));
  } else {
    const empty = document.createElement("p");
    empty.textContent = "No writing sessions yet.";
    list.replaceChildren(empty);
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

function showWorkspace() {
  const state = current;
  if (state) showPrompt({
    title: "Inspect workspace",
    description: state.workspace.path + "\nStory v3 workspace\n" + state.sessions.length + " writing sessions"
  });
}

byId("settings-toggle").addEventListener("click", () => {
  if (current) settings.showModal();
});
byId("new-session").addEventListener("click", () => {
  if (!current) return;
  if (current.session) action("back");
  else showPrompt({
    title: "New session",
    description: "Create a local writing session in this workspace.",
    input: "Session name",
    submitLabel: "Create session",
    submit: name => request("create-session", { name })
  });
});
byId("inspect").addEventListener("click", showWorkspace);
byId("workspace-tools").addEventListener("click", showWorkspace);
byId("archive").addEventListener("click", () => showPrompt({
  title: "Browse v2 archive",
  description: "Open the legacy archive from Story’s terminal mode with story --terminal."
}));
byId("help").addEventListener("click", () => {
  if (current?.session) return writingEditor.help();
  showPrompt({
    title: "Help",
    description: "Open or create a local session to choose a document. Settings is available from the top bar."
  });
});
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
