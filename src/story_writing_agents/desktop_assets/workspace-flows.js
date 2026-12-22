"use strict";

function createWorkspaceFlows({ request, button, getState, editor, report }) {
  const element = id => document.getElementById(id);
  const dialog = element("workspace-dialog");
  const fields = element("workspace-dialog-fields");
  const actions = element("workspace-dialog-actions");
  const error = element("workspace-dialog-error");
  let pending = false;
  let navigationPending = false;
  let revision = 0;
  let escape = close;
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
    fields.setAttribute("aria-busy", "true");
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
      fields.removeAttribute("aria-busy");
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
    const pick = ["다른 폴더 선택…", async () => {
      const probed = await pickFolder(activePath);
      if (probed) next(probed);
    }];
    const controls = [["뒤로", back, "", 84]];
    if (known.length > 2) controls.push([...pick, "quiet"]);
    else options.push(pick);
    if (allowNew) {
      controls.push(["새 폴더 이름 선택…", async () => {
        const result = await request("choose-new-folder", { path: activePath });
        if (result.path) next(await request("workspace-probe", { path: result.path }));
      }, "quiet"]);
    }
    show({
      view: "choose", title: "워크스페이스 폴더 선택",
      description: "기존 v3 워크스페이스 또는 v2 보관함을 선택하세요.",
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
    const format = selection?.kind === "archive" ? "사용 가능한 워크스페이스 형식 · Story v2 보관함" :
      selection?.kind === "writing" ? "사용 가능한 워크스페이스 형식 · Story v3" :
      selection?.error || (archive ? "읽기 전용 Story v2 보관함이 있는 폴더를 선택하세요." : "워크스페이스 형식을 확인할 폴더를 선택하세요.");
    show({
      view: "open", title: "워크스페이스 열기", description: "로컬 Story 워크스페이스 폴더를 선택하세요.",
      content: [
        selector(selection?.path || "워크스페이스 폴더 선택", choose),
        node("p", !canOpen && archive && selection?.kind === "writing" ? "Story v2 보관함을 선택하세요." : format, "workspace-caption")
      ],
      controls: [["취소", close, "", 86], ["워크스페이스 열기", () => openWorkspace(selection.path), "primary", 157, !canOpen]],
      cancel: close
    });
  }

  async function navigate(run) {
    return editor.guardNavigation(async () => {
      if (navigationPending) return;
      navigationPending = true;
      try {
        return await run();
      } finally {
        navigationPending = false;
      }
    }, close);
  }

  async function openWorkspace(path) {
    return navigate(async () => {
      await request("workspace-open", { path });
      close();
    });
  }

  function openRecentWorkspace(path) {
    return navigate(() => request("workspace-open-recent", { path })).catch(problem => report(problem.message));
  }

  function initialize(selected = null) {
    const choose = () => chooseFolder(() => initialize(selected), initialize, selected, true);
    const eligible = selected?.kind === "uninitialized" && selected.eligible;
    show({
      view: "initialize", title: "워크스페이스 초기화",
      description: "Story v3 워크스페이스를 만들 빈 디렉터리 또는 새 디렉터리를 선택하세요.",
      content: [
        selector(selected?.path || "워크스페이스 폴더 선택", choose),
        node("p", eligible ? "폴더 확인 · 비어 있고 사용 가능" :
          selected?.error || (selected ? "빈 디렉터리를 선택하세요." : "내용을 확인할 디렉터리를 선택하세요."), "workspace-caption")
      ],
      controls: [["취소", close, "", 83], ["워크스페이스 초기화", () => navigate(async () => {
        const result = await request("workspace-initialize", { path: selected.path });
        initialized(result);
      }), "primary", 164, !eligible]], cancel: close
    });
  }

  function initialized(result) {
    show({
      view: "initialized", title: "워크스페이스 초기화 완료", description: "Story v3 · " + result.path,
      content: [panel("집필 준비됨", "첫 로컬 집필 세션을 만드세요.", "workspace-success")],
      controls: [["닫기", close, "", 97], ["세션 만들기", newSession, "primary", 150]], cancel: close
    });
  }

  async function inspect() {
    const result = await request("workspace-inspect");
    const { sessions: inventory } = getState();
    const count = result.kind === "writing" ? inventory.filter(item => item.ready).length + "개 준비됨" : result.sessions;
    const version = result.kind === "writing" ? 3 : result.kind === "archive" ? 2 : "—";
    const access = result.kind === "writing" ? "읽기 및 쓰기" : result.kind === "archive" ? "읽기 전용" : "사용 불가";
    const lines = ["폴더 " + result.path, "스키마 " + version, "접근 " + access];
    if (count != null) lines.push("세션 " + count);
    if (result.error) lines.push(result.error);
    show({
      view: "inspect", title: "워크스페이스 상세", description: "선택한 워크스페이스의 로컬 검사 결과입니다.",
      content: [node("pre", lines.join("\n"), "path")], controls: [["닫기", close, "", 98]], cancel: close
    });
  }

  function sessionChoices(state) {
    const preferred = state.session || (recentWorkspace === state.workspace.path && recentSession);
    const first = state.sessions.find(choice => choice.name === preferred);
    return first ? [first, ...state.sessions.filter(choice => choice !== first)] : state.sessions;
  }

  async function openSession(item) {
    if (!item.ready) return unavailable(item);
    const state = getState();
    if (item.name === state.session) return close();
    return navigate(async () => {
      try {
        await request("open-session", { name: item.name });
        close();
      } catch (problem) {
        unavailable(item, problem.message);
      }
    });
  }

  function newSession() {
    const label = node("label", "세션 이름", "eyebrow");
    const input = node("input", null, "workspace-input");
    input.id = "workspace-session-name";
    input.autocomplete = "off";
    input.spellcheck = false;
    label.htmlFor = input.id;
    const create = () => {
      const name = input.value.trim();
      if (!name) {
        input.focus();
        throw new Error("세션 이름을 입력하세요.");
      }
      return navigate(async () => {
        await request("create-session", { name });
        close();
      });
    };
    input.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229 && !event.repeat) invoke(create);
    });
    show({
      view: "new", title: "집필 세션 만들기",
      description: "선택한 v3 워크스페이스에 로컬 세션을 추가합니다.",
      content: [label, input, node("p", "세션 브랜치와 독립된 작업 트리를 만듭니다.")],
      controls: [["취소", close, "", 84], ["만들고 열기", create, "primary", 177]], cancel: close
    });
  }

  function unavailable(item, message) {
    show({
      view: "unavailable", title: "세션을 열 수 없음",
      description: item.name + " 세션의 작업 트리 상태를 확인해야 합니다.",
      content: [panel("세션을 열지 않음", message || "준비된 세션을 선택하거나 커밋 상태를 검사하세요.", "workspace-warning")],
      controls: [["로비로 돌아가기", close, "", 142], ["커밋 상태", () => commitStatus(item.name), "primary", 158]],
      cancel: close
    });
  }

  async function commitStatus(name) {
    const state = getState();
    const selected = name || state.session || state.sessions[0]?.name;
    if (!selected) {
      show({
        view: "commit-empty", title: "커밋 상태",
        description: "로컬 커밋을 검사하려면 집필 세션을 만드세요.",
        controls: [["닫기", close, "", 98]], cancel: close
      });
      return;
    }
    close();
    return editor.commitStatus(selected);
  }

  function returnToLobby() {
    return navigate(async () => {
      await request("back");
      close();
    });
  }

  function pause() {
    const { session } = getState();
    if (!session) return close();
    show({
      view: "pause", title: "이 집필 세션을 일시 중지하시겠습니까?",
      description: "저장 파일의 위치: " + session + ". 세션을 떠나면 연결이 해제됩니다.",
      content: [panel("일시 중지하기 전에 저장하지 않은 편집 내용 확인", "보존할 내용이 있으면 편집기로 돌아가 저장하세요.", "workspace-warning")],
      controls: [["편집기로 돌아가기", close, "", 145], ["세션 일시 중지", returnToLobby, "primary", 162]]
    });
  }

  function quit() {
    show({
      view: "quit", title: "Story를 종료하시겠습니까?",
      description: "종료하기 전에 보존할 초안을 저장하세요.",
      controls: [["취소", close, "", 89], ["Story 종료", () => {
        close();
        return request("quit-window");
      }, "primary", 145]],
      cancel: close
    });
  }

  return {
    chooseWorkspace, initialize, openWorkspace, openRecentWorkspace, inspect, newSession, openSession, pause, returnToLobby, sessionChoices, commitStatus, quit,
    update(state) {
      if (state.session) {
        recentWorkspace = state.workspace.path;
        recentSession = state.session;
      }
    }
  };
}
