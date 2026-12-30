"use strict";

const byId = id => document.getElementById(id);
const settings = byId("settings");
const timeoutInput = byId("settings-timeout");
const timeoutStatus = byId("timeout-status");
const prompt = byId("prompt");
const calls = new Map();
const waitingLabels = {
  state: "워크스페이스 불러오는 중…",
  "workspace-open": "워크스페이스 여는 중…",
  "workspace-open-recent": "워크스페이스 여는 중…",
  "workspace-initialize": "워크스페이스 만드는 중…",
  "open-session": "세션 여는 중…",
  "create-session": "세션 만드는 중…",
  "editor-open": "문서 여는 중…",
  back: "로비로 돌아가는 중…"
};
const waitingDialog = byId("operation-wait");
const waitingLabel = byId("operation-wait-label");
const waitingDetail = byId("operation-wait-detail");
const waitingSummary = byId("operation-wait-summary");
let waitingRequest;
let waitingProgress;
let latestDocumentRead;
let sequence = 0;
let current;
let submitPrompt;
let modalBusy = false;
let timeoutDirty = false;
let timeoutPending;
let activeArchive;
const writingEditor = createStoryEditor({
  request, button, report: notice, pauseSession: () => workspaceFlows.pause(),
  returnToLobby: () => workspaceFlows.returnToLobby(), quitStory: () => workspaceFlows.quit(), showSettings,
  showProviderSignIn: (provider, onClose) => shared.signIn(provider, onClose)
});
const workspaceFlows = createWorkspaceFlows({
  request, button, getState: () => current, editor: writingEditor, report: notice
});
const archive = createStoryArchive({
  request, button, report: notice,
  showHelp, showSettings, chooseWorkspace: workspaceFlows.chooseWorkspace, openWorkspace: workspaceFlows.openWorkspace
});
const shared = createSharedFlows({ byId, button, request, writingHelp: writingEditor.help, showSettings,
  getWorkspace: () => current?.workspace });
const agentSettings = createAgentSettings({ byId, request, getWorkspace: () => current?.workspace });
installStoryShortcuts({ canActivate: writingEditor.canActivate, activateEditorShortcut: writingEditor.activateShortcut });

window.storyReceive = message => {
  const call = calls.get(message.id);
  if (!call) return;
  if (Object.hasOwn(message, "progress")) {
    if (waitingRequest === message.id && waitingProgress) {
      if (message.progress === "reasoning_activity") waitingProgress.observed = true;
      else if (message.progress === "request_progress" && message.snapshot) {
        waitingProgress.observed = message.snapshot.reasoning_observed;
        waitingProgress.activity = message.snapshot.activity;
        waitingProgress.summary = message.snapshot.reasoning_summary;
      }
      updateWaitingProgress();
    }
    return;
  }
  calls.delete(message.id);
  try {
    if (message.state && !call.scopedSettings && (!call.documentRead || latestDocumentRead === message.id)) {
      render(message.state);
    }
    if (message.ok) call.resolve(message.result);
    else {
      const problem = new Error(message.error || "Story에서 작업을 완료할 수 없습니다.");
      problem.historyWarnings = message.history_warnings || [];
      problem.historyWarning = message.history_warning || "";
      call.reject(problem);
    }
  } catch (error) {
    call.reject(error);
  } finally {
    finishWaiting(message.id);
  }
};

waitingDialog.addEventListener("cancel", event => event.preventDefault());

function updateWaitBackdrop() {
  const beneath = document.querySelector("dialog:modal:not(#operation-wait)");
  waitingDialog.toggleAttribute("data-over-dialog", Boolean(beneath));
}

document.addEventListener("close", () => {
  if (waitingDialog.open) updateWaitBackdrop();
}, true);

function updateWaitingProgress() {
  if (!waitingProgress) return;
  const elapsed = Math.floor((performance.now() - waitingProgress.started) / 1000);
  const time = Math.floor(elapsed / 60) + ":" + String(elapsed % 60).padStart(2, "0");
  waitingLabel.textContent = "경과 " + time + " — " + (writingProgressLabel(waitingProgress.activity) ||
    (waitingProgress.observed ? "추론 확인됨" : "응답 대기 중"));
  renderWaitingSummary(waitingSummary, waitingProgress.summary);
}

function clearWaitingProgress() {
  if (waitingProgress) clearInterval(waitingProgress.timer);
  waitingProgress = undefined;
  renderWaitingSummary(waitingSummary, "");
}

function finishWaiting(id) {
  if (waitingRequest !== id) return;
  waitingRequest = undefined;
  clearWaitingProgress();
  if (waitingDialog.open) waitingDialog.close();
}

function request(action, data = {}, waiting) {
  return new Promise((resolve, reject) => {
    const host = window.webkit?.messageHandlers?.story;
    if (!host) {
      reject(new Error("story gui로 이 워크스페이스를 여세요."));
      return;
    }
    const id = ++sequence;
    const documentRead = action === "editor-open";
    if (documentRead) latestDocumentRead = id;
    const scopedSettings = action === "advice-settings" || action === "advice-setting" ||
      action === "advice-provider" || action.startsWith("provider-auth");
    calls.set(id, { resolve, reject, documentRead, scopedSettings });
    try {
      const title = waiting?.title || (Object.hasOwn(waitingLabels, action) ? waitingLabels[action] : undefined);
      if (title) {
        clearWaitingProgress();
        waitingRequest = id;
        waitingLabel.textContent = title;
        if (waiting?.progress) {
          waitingProgress = { started: performance.now(), observed: false };
          updateWaitingProgress();
          waitingProgress.timer = setInterval(updateWaitingProgress, 250);
        }
        waitingDetail.textContent = waiting?.detail ?? (data.name || data.path || "");
        updateWaitBackdrop();
        if (!waitingDialog.open) waitingDialog.showModal();
      }
      host.postMessage({ id, action, data });
    } catch (error) {
      calls.delete(id);
      finishWaiting(id);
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
    if (settings.open) showPrompt({ title: "설정", description: error.message });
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
  description.textContent = item.description || "로컬 집필 세션";
  const badge = document.createElement("span");
  badge.className = item.ready ? "badge ready" : "badge";
  badge.textContent = item.ready ? "준비됨" : writingStatusLabel(item.state);
  const open = button("세션 열기", () => workspaceFlows.openSession(item), index === 0 && item.ready ? "primary" : undefined);
  open.setAttribute("aria-label", "열기 " + item.name);
  card.append(heading, description, badge, open);
  return card;
}

function recentWorkspaceRow(item) {
  const row = button("", () => workspaceFlows.openRecentWorkspace(item.path), "recent-workspace");
  const name = document.createElement("span");
  name.className = "recent-workspace-name";
  name.textContent = item.name;
  const path = document.createElement("span");
  path.className = "path";
  path.textContent = item.path;
  row.append(name, path);
  row.title = item.path;
  if (item.current) {
    const current = document.createElement("span");
    current.className = "recent-workspace-current";
    current.textContent = "현재";
    row.append(current);
    row.disabled = true;
    row.setAttribute("aria-current", "true");
  }
  return row;
}

function render(state) {
  const recent = state.workspace.recentWorkspaces || [];
  const recentChanged = JSON.stringify(current?.workspace.recentWorkspaces || []) !== JSON.stringify(recent);
  if (current?.session !== state.session || current?.workspace.path !== state.workspace.path) {
    latestDocumentRead = undefined;
  }
  current = state;
  workspaceFlows.update(state);
  document.documentElement.dataset.theme = state.theme;
  byId("workspace-name").textContent = state.workspace.name;
  byId("workspace-path").textContent = state.workspace.path;
  byId("recent-workspaces").hidden = !recent.length;
  if (recentChanged) byId("recent-workspaces-list").replaceChildren(...recent.map(recentWorkspaceRow));
  const editing = writingEditor.update(state);
  const archived = state.workspace.kind === "archive";
  const initialized = state.workspace.kind === "writing";
  document.body.classList.toggle("archive-active", archived);
  byId("archive-view").hidden = !archived;
  byId("workspace-lobby").hidden = editing || archived;
  byId("quit-story").hidden = editing;
  byId("open-workspace").hidden = !initialized;
  byId("lobby-footer").hidden = byId("workspace-lobby").hidden;
  if (activeArchive && (!archived || activeArchive !== state.workspace.path)) archive.close();
  activeArchive = archived ? state.workspace.path : null;
  if (archived) archive.update(state);
  byId("view-name").textContent = archived ? state.workspace.name + " (v2 보관함)" :
    editing ? state.workspace.name : "워크스페이스 로비";
  byId("workspace-format").textContent = initialized ? "Story v3 워크스페이스" : "Story 워크스페이스 선택";
  byId("screen-title").textContent = initialized ? "집필 세션" : "워크스페이스 열기";
  byId("screen-description").textContent = initialized ? "로컬 세션을 열어 집필을 계속하세요." :
    "기존 워크스페이스를 선택하거나 새 폴더를 초기화하세요.";
  const newButton = byId("new-session");
  newButton.textContent = state.session ? "로비로 돌아가기" : initialized ? "+ 새 세션" : "워크스페이스 열기";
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
    if (!state.manuscripts.length) paths.textContent = "아직 저장된 원고가 없습니다.";
    list.replaceChildren(paths);
  } else if (state.sessions.length) {
    list.replaceChildren(...workspaceFlows.sessionChoices(state).map(sessionCard));
  } else {
    const empty = document.createElement("p");
    empty.textContent = "아직 집필 세션이 없습니다.";
    list.replaceChildren(...(initialized ? [empty] : []));
  }
  const language = byId("language-value");
  const value = state.languageOverride ?? "default";
  language.textContent = value === "default" ? "기본값" : value.toLowerCase() === "ko" ? "한국어 (ko)" : value;
  language.title = state.language;
  agentSettings.sync();
  syncTimeoutInput();
  byId("progress").setAttribute("aria-checked", String(state.progress));
  for (const choice of document.querySelectorAll("[data-theme-value]")) {
    choice.setAttribute("aria-pressed", String(choice.dataset.themeValue === state.theme));
  }
  notice(state.notice);
}

function showPrompt({ title, description = "", input, options = [], submit, submitLabel = "계속" }) {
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
  close.textContent = submit || options.length ? "취소" : "완료";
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

function showHelp() {
  if (current) shared.help();
}
function effectiveTimeout() {
  return String(current?.timeoutSeconds ?? 60);
}

function syncTimeoutInput() {
  if (!timeoutDirty && !timeoutPending) timeoutInput.value = effectiveTimeout();
}

function timeoutFeedback(message = "") {
  timeoutStatus.textContent = message;
  timeoutStatus.hidden = !message;
  timeoutInput.setAttribute("aria-invalid", String(Boolean(message)));
}

function cancelTimeoutEdit() {
  timeoutDirty = false;
  timeoutInput.value = effectiveTimeout();
  timeoutFeedback();
}

function applyTimeout() {
  if (timeoutPending) return timeoutPending;
  if (timeoutInput.value === effectiveTimeout()) {
    timeoutDirty = false;
    return Promise.resolve(true);
  }
  timeoutInput.readOnly = true;
  timeoutFeedback();
  timeoutPending = request("timeout", { value: timeoutInput.value }).then(
    () => true,
    error => {
      timeoutFeedback(error.message);
      return false;
    }
  ).finally(() => {
    timeoutPending = undefined;
    timeoutDirty = false;
    timeoutInput.readOnly = false;
    syncTimeoutInput();
  });
  return timeoutPending;
}

function showSettings(field) {
  if (!current) return;
  if (!settings.open) settings.showModal();
  syncTimeoutInput();
  agentSettings.sync();
  if (field) byId(field).focus();
  else if (current.workspace.kind === "writing") byId("settings-agent").focus();
}

byId("settings-toggle").addEventListener("click", () => showSettings());
byId("new-session").addEventListener("click", () => {
  if (!current) return;
  if (current.session) workspaceFlows.pause();
  else if (current.workspace.kind === "writing") workspaceFlows.newSession();
  else workspaceFlows.chooseWorkspace();
});
byId("open-workspace").addEventListener("click", () => workspaceFlows.chooseWorkspace());
byId("initialize-workspace").addEventListener("click", () => workspaceFlows.initialize());
byId("inspect").addEventListener("click", () => workspaceFlows.inspect().catch(error => notice(error.message)));
byId("lobby-commit-status").addEventListener("click", () => workspaceFlows.commitStatus().catch(error => notice(error.message)));
byId("quit-story").addEventListener("click", workspaceFlows.quit);
byId("archive").addEventListener("click", () => workspaceFlows.chooseWorkspace(true));
byId("help").addEventListener("click", showHelp);
byId("language").addEventListener("click", () => shared.preference(current?.languageOverride));
timeoutInput.addEventListener("input", () => {
  timeoutDirty = true;
  timeoutFeedback();
});
timeoutInput.addEventListener("change", applyTimeout);
timeoutInput.addEventListener("keydown", event => {
  if (event.key === "Enter") {
    event.preventDefault();
    event.stopPropagation();
    applyTimeout();
  } else if (event.key === "Escape" && (timeoutDirty || timeoutInput.value !== effectiveTimeout())) {
    event.preventDefault();
    event.stopPropagation();
    if (!timeoutPending) cancelTimeoutEdit();
  }
});
settings.addEventListener("cancel", event => {
  if (timeoutPending) event.preventDefault();
  else cancelTimeoutEdit();
});
settings.addEventListener("close", () => {
  cancelTimeoutEdit();
  writingEditor.refreshAdviceProvider();
});
byId("progress").addEventListener("click", () => action("progress", { value: !current.progress }));
byId("auth").addEventListener("click", () => shared.signIn(byId("auth").dataset.provider));
for (const choice of document.querySelectorAll("[data-theme-value]")) {
  choice.addEventListener("click", () => action("theme", { value: choice.dataset.themeValue }));
}
for (const close of document.querySelectorAll("[data-close]")) {
  close.addEventListener("click", async () => {
    if (modalBusy) return;
    if (close.dataset.close === "settings" && !await applyTimeout()) return;
    const dialog = byId(close.dataset.close);
    if (dialog.open) dialog.close();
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
  if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229 && !event.repeat) submit();
});

action("state");
