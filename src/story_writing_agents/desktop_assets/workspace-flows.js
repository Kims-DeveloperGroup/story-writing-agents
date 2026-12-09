"use strict";

function createWorkspaceFlows({ request, button, getState, editor, report, onClosed }) {
  const element = id => document.getElementById(id);
  const dialog = element("workspace-dialog");
  const fields = element("workspace-dialog-fields");
  const actions = element("workspace-dialog-actions");
  const error = element("workspace-dialog-error");
  let pending = false;
  let revision = 0;
  let escape = close;
  let openingSession = false;
  let recentWorkspace;
  let recentSession;

  function close() {
    if (dialog.open) dialog.close();
    revision += 1;
  }

  function node(tag, text, style) {
    const result = document.createElement(tag);
    if (text) result.textContent = text;
    if (style) result.className = style;
    return result;
  }

  function invoke(run) {
    if (pending) return;
    const shown = revision;
    pending = true;
    dialog.setAttribute("aria-busy", "true");
    error.hidden = true;
    Promise.resolve().then(run).catch(problem => {
      if (dialog.open && shown === revision) {
        error.textContent = problem.message;
        error.hidden = false;
      } else {
        report(problem.message);
      }
    }).finally(() => {
      pending = false;
      dialog.removeAttribute("aria-busy");
    });
  }

  function action([label, run, style, width, disabled]) {
    const result = button(label, () => invoke(run), style);
    if (width) result.style.inlineSize = width + "px";
    result.disabled = Boolean(disabled);
    if (run === escape) result.setAttribute("aria-keyshortcuts", "Escape");
    return result;
  }

  function show({ view, title, description, content = [], controls = [], cancel = close }) {
    revision += 1;
    escape = cancel;
    dialog.dataset.view = view;
    element("workspace-dialog-title").textContent = title;
    const caption = element("workspace-dialog-description");
    caption.textContent = description;
    if (view === "initialized") caption.title = description;
    else caption.removeAttribute("title");
    fields.replaceChildren(...content);
    actions.replaceChildren(...controls.map(action));
    error.textContent = "";
    error.hidden = true;
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
    if (view === "new") fields.querySelector("input").focus({ preventScroll: true });
    else actions.querySelector("button")?.focus({ preventScroll: true });
  }

  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    invoke(escape);
  });

  function rows(options, style = "") {
    const list = node("div", null, "workspace-rows " + style);
    for (const [label, run, selected, path] of options) {
      const choice = button(label, () => invoke(run));
      choice.title = label;
      if (selected) choice.setAttribute("aria-current", "true");
      if (path) {
        const leaf = label.lastIndexOf("/") + 1;
        choice.replaceChildren(
          node("span", label.slice(0, leaf), "workspace-location-parent"),
          node("span", label.slice(leaf), "workspace-location-name")
        );
        choice.setAttribute("aria-label", label);
      }
      list.append(choice);
    }
    return list;
  }

  function panel(title, detail, style) {
    const block = node("section", null, "workspace-info " + style);
    block.append(node("strong", title), node("p", detail));
    return block;
  }

  function selector(label, run) {
    const control = button(label, () => invoke(run), "selector");
    control.replaceChildren(node("span", label), node("span", "⌄", "chevron"));
    control.title = label;
    control.lastChild.setAttribute("aria-hidden", "true");
    control.setAttribute("aria-haspopup", "dialog");
    return control;
  }

  function menu() {
    const state = getState();
    if (!state) return;
    show({
      view: "menu", title: "Workspace menu",
      description: "Open a folder, inspect its version, or leave Story.",
      content: [rows([
        ["Writing sessions", sessions],
        ["Open workspace…", () => chooseWorkspace()],
        ["Initialize workspace…", () => initialize()],
        ["Inspect workspace", inspect],
        ["Browse v2 archive", () => chooseWorkspace(true)],
        ["Commit status", () => commitStatus()],
        ["Quit Story", quit]
      ])],
      controls: [["Back", close, "", 84]]
    });
  }

  function paths() {
    const { workspace } = getState();
    const known = (workspace.locations || []).filter(item => item.path !== workspace.path);
    return [workspace, ...known];
  }

  async function pickFolder(directory) {
    const result = await request("choose-folder", { path: directory || getState().workspace.path });
    return result.path ? request("workspace-probe", { path: result.path }) : null;
  }

  function chooseFolder(back, next, selected, allowNew = false) {
    const known = paths();
    if (selected && !known.some(item => item.path === selected.path)) known.unshift(selected);
    const activePath = selected?.path || getState().workspace.path;
    const options = known.map(item => [item.path, async () => {
      next(await request("workspace-probe", { path: item.path }));
    }, item.path === activePath, true]);
    const pick = ["Choose another folder…", async () => {
      const probed = await pickFolder(activePath);
      if (probed) next(probed);
    }];
    const controls = [["Back", back, "", 84]];
    if (known.length > 2) controls.push([...pick, "quiet"]);
    else options.push(pick);
    if (allowNew) {
      controls.push(["Select a new folder name…", async () => {
        const result = await request("choose-new-folder", { path: activePath });
        if (result.path) next(await request("workspace-probe", { path: result.path }));
      }, "quiet"]);
    }
    show({
      view: "choose", title: "Select a workspace folder",
      description: "Choose an existing v3 workspace or a v2 archive.",
      content: [rows(options, "workspace-location-rows")], controls, cancel: back
    });
  }

  function chooseWorkspace(archive = false, selected = null) {
    const current = getState().workspace;
    const selection = selected || paths().find(path => archive ? path.kind === "archive" : path.kind === "writing");
    const canOpen = archive ? selection?.kind === "archive" : ["writing", "archive"].includes(selection?.kind);
    const refresh = choice => {
      if (choice.kind === "uninitialized" && !archive) return initialize(choice);
      return chooseWorkspace(archive, choice);
    };
    const choose = () => chooseFolder(() => chooseWorkspace(archive, selection), refresh, selection || current);
    const format = selection?.kind === "archive" ? "Available workspace format · Story v2 archive" :
      selection?.kind === "writing" ? "Available workspace format · Story v3" :
      selection?.error || (archive ? "Choose a folder containing a read-only Story v2 archive." : "Choose a folder to check its workspace format.");
    show({
      view: "open", title: "Open workspace", description: "Choose a local Story workspace folder.",
      content: [
        selector(selection?.path || "Select a workspace folder", choose),
        node("p", !canOpen && archive && selection?.kind === "writing" ? "Select a Story v2 archive." : format, "workspace-caption")
      ],
      controls: [["Cancel", menu, "", 86], ["Open workspace", () => openWorkspace(selection.path), "primary", 157, !canOpen]],
      cancel: menu
    });
  }

  async function navigate(run) {
    return editor.guardNavigation(run, close);
  }

  async function openWorkspace(path) {
    return navigate(async () => {
      await request("workspace-open", { path });
      close();
      onClosed(false);
    });
  }

  function initialize(selected = null) {
    const choose = () => chooseFolder(() => initialize(selected), initialize, selected, true);
    const eligible = selected?.kind === "uninitialized" && selected.eligible;
    show({
      view: "initialize", title: "Initialize a workspace",
      description: "Choose an empty or new directory to create a Story v3 workspace.",
      content: [
        selector(selected?.path || "Select a workspace folder", choose),
        node("p", eligible ? "Folder check · Empty and eligible" :
          selected?.error || (selected ? "Choose an empty directory." : "Choose a directory to check its contents."), "workspace-caption")
      ],
      controls: [["Cancel", menu, "", 83], ["Initialize workspace", () => navigate(async () => {
        const result = await request("workspace-initialize", { path: selected.path });
        onClosed(false);
        initialized(result);
      }), "primary", 164, !eligible]], cancel: menu
    });
  }

  function initialized(result) {
    show({
      view: "initialized", title: "Workspace initialized", description: "Story v3 · " + result.path,
      content: [panel("Ready for writing", "Create your first local writing session.", "workspace-success")],
      controls: [["Close", menu, "", 97], ["Create a session", newSession, "primary", 150]], cancel: menu
    });
  }

  async function inspect() {
    const result = await request("workspace-inspect");
    const { sessions: inventory } = getState();
    const count = result.kind === "writing" ? inventory.filter(item => item.ready).length + " ready" : result.sessions;
    const version = result.kind === "writing" ? 3 : result.kind === "archive" ? 2 : "—";
    const access = result.kind === "writing" ? "Read and write" : result.kind === "archive" ? "Read only" : "Unavailable";
    const lines = ["Folder       " + result.path, "Schema      " + version, "Access        " + access];
    if (count != null) lines.push("Sessions    " + count);
    if (result.error) lines.push(result.error);
    show({
      view: "inspect", title: "Workspace details", description: "Local inspection of the selected workspace.",
      content: [node("pre", lines.join("\n"), "path")], controls: [["Close", menu, "", 98]], cancel: menu
    });
  }

  function sessionChoices(state) {
    const preferred = state.session || (recentWorkspace === state.workspace.path && recentSession);
    const first = state.sessions.find(choice => choice.name === preferred);
    return first ? [first, ...state.sessions.filter(choice => choice !== first)] : state.sessions;
  }

  function sessions() {
    const state = getState();
    const inventory = sessionChoices(state);
    const entries = inventory.map(item => [
      item.name + " · " + (item.ready ? "Ready" : "Needs attention"),
      () => openSession(item, inventory.find(choice => choice.ready)?.name !== item.name),
      item.name === (state.session || (recentWorkspace === state.workspace.path && recentSession))
    ]);
    show({
      view: "sessions", title: "Writing sessions", description: "Select a ready session, create one, or return to the lobby.",
      content: [
        entries.length ? rows(entries, "workspace-session-rows") : node("p", "No writing sessions yet."),
        action(["Commit status", () => commitStatus(), "", 161, !entries.length])
      ],
      controls: [["Back to lobby", () => state.session ? pause() : close(), "", 108],
        ["+ New session", newSession, "primary", 154, state.workspace.kind !== "writing"]],
      cancel: close
    });
  }

  async function openSession(item, earlier = false) {
    if (!item.ready) return unavailable(item);
    const state = getState();
    if (item.name === state.session) return close();
    return navigate(async () => {
      openingSession = earlier;
      try {
        await request("open-session", { name: item.name });
        if (earlier) sessionReady(item.name, true);
        else close();
      } catch (problem) {
        unavailable(item, problem.message);
      } finally {
        openingSession = false;
      }
    });
  }

  function newSession() {
    const label = node("label", "Session name", "eyebrow");
    const input = node("input", null, "workspace-input");
    input.id = "workspace-session-name";
    input.autocomplete = "off";
    input.spellcheck = false;
    label.htmlFor = input.id;
    const create = () => {
      const name = input.value.trim();
      if (!name) {
        input.focus();
        throw new Error("Enter a session name.");
      }
      return navigate(async () => {
        openingSession = true;
        try {
          await request("create-session", { name });
          sessionReady(name, false);
        } finally {
          openingSession = false;
        }
      });
    };
    input.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229 && !event.repeat) invoke(create);
    });
    show({
      view: "new", title: "Create a writing session",
      description: "Add a local session to the selected v3 workspace.",
      content: [label, input, node("p", "This creates a session branch and isolated worktree.")],
      controls: [["Cancel", sessions, "", 84], ["Create and open", create, "primary", 177]], cancel: sessions
    });
  }

  function sessionReady(name, earlier) {
    const choices = coreDocuments.map(([label, path]) => [label, () => {
      close();
      return editor.openCore(path);
    }]);
    choices.push(["New manuscript", () => {
      close();
      return editor.newDocument();
    }]);
    show({
      view: "ready", title: earlier ? "Earlier writing session" : "Writing session ready",
      description: name + " · Choose a document mode to " + (earlier ? "continue." : "begin."),
      content: [rows(choices)], controls: [["Back to lobby", () => pause(), "", 99]]
    });
  }

  function unavailable(item, message) {
    show({
      view: "unavailable", title: "Session cannot open",
      description: item.name + " has worktree resources that need attention.",
      content: [panel("Session stays closed", message || "Choose a ready session or inspect commit status.", "workspace-warning")],
      controls: [["Choose a session", sessions, "", 142], ["Commit status", () => commitStatus(item.name), "primary", 158]],
      cancel: sessions
    });
  }

  async function commitStatus(name) {
    const state = getState();
    const selected = name || state.session || state.sessions[0]?.name;
    if (!selected) {
      show({
        view: "commit-empty", title: "Commit status",
        description: "Create a writing session to inspect its local commits.",
        controls: [["Close", menu, "", 98]], cancel: menu
      });
      return;
    }
    close();
    return editor.commitStatus(selected);
  }

  function pause() {
    const { session } = getState();
    if (!session) return close();
    show({
      view: "pause", title: "Pause this writing session?",
      description: "Your saved files stay in " + session + ". Leaving the session releases the attachment.",
      content: [panel("Check unsaved edits before pausing", "Return to the editor to save anything you want to keep.", "workspace-warning")],
      controls: [["Return to editor", close, "", 145], ["Pause session", () => navigate(async () => {
        await request("back");
        close();
      }), "primary", 162]]
    });
  }

  function quit() {
    show({
      view: "quit", title: "Quit Story?",
      description: "Save any drafts you want to keep before closing the workspace.",
      controls: [["Cancel", menu, "", 89], ["Quit Story", () => navigate(async () => {
        if (getState().workspace.kind === "archive") await request("archive-copy-cancel");
        await request("back");
        close();
        onClosed(true);
      }), "primary", 145]], cancel: menu
    });
  }

  return {
    menu, chooseWorkspace, openWorkspace, inspect, newSession, openSession, pause, sessionChoices,
    update(state) {
      if (state.session) {
        recentWorkspace = state.workspace.path;
        recentSession = state.session;
      }
    },
    showDocumentPicker: () => !openingSession
  };
}
