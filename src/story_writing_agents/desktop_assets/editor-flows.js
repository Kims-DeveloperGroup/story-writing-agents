"use strict";

function createEditorFlows({
  request, button, element, getState, getDocument, isDirty, hasDrafts, openDocument, applyDocument, save, pause, returnToLobby, quitStory,
  formatDocumentName, captureFocus, report, reportHistoryWarning
}) {
  const dialog = element("editor-dialog");
  const content = element("editor-dialog-content");
  const actions = element("editor-dialog-actions");
  let cancelAction;
  let restoreFocus;
  let version = 0;
  let commitView = false;
  let previewVersion = 0;

  function node(tag, text, style) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (style) item.className = style;
    return item;
  }

  function showError(message) {
    const error = element("editor-dialog-error");
    error.textContent = message;
    error.hidden = !message;
  }

  function showHistoryWarning(message) {
    const warning = element("editor-dialog-history-warning");
    warning.textContent = message || "";
    warning.hidden = !message;
  }

  function rememberHistoryWarning(result, context) {
    const text = result.history_warning || result.historyWarning;
    if (context && text && !context.historyWarning?.includes(text)) {
      context.historyWarning = [context.historyWarning, text].filter(Boolean).join(" ");
    }
    if (context?.historyWarning) reportHistoryWarning?.(context.historyWarning);
  }

  function invoke(run) {
    const rendered = version;
    return Promise.resolve().then(run).catch(error => {
      if (dialog.open && version === rendered) showError(error.message);
      else report(error.message);
    });
  }

  function close() {
    cancelAction = undefined;
    if (!dialog.open) return;
    const restore = restoreFocus;
    restoreFocus = undefined;
    dialog.close();
    restore?.();
  }

  function show({ title, view, description = "", fields = [], controls, cancel, focus, restore, historyWarning }) {
    if (!dialog.open) restoreFocus = restore || captureFocus();
    version++;
    dialog.dataset.view = view || "";
    element("editor-dialog-title").textContent = title;
    const caption = element("editor-dialog-description");
    caption.textContent = description;
    caption.hidden = !description;
    content.replaceChildren(...fields);
    cancelAction = cancel;
    const definitions = controls || [["완료", close]];
    const buttons = definitions.map(([label, handler, style, disabled, key]) => {
      const control = button(label, () => invoke(handler), style);
      control.disabled = Boolean(disabled);
      const shortcut = key || (handler === cancel || handler === close && /^(Back|Cancel|Close|Done)$/.test(label) ? "Escape" : "");
      if (shortcut) control.setAttribute("aria-keyshortcuts", shortcut);
      return control;
    });
    actions.replaceChildren(...buttons);
    showError("");
    showHistoryWarning(historyWarning);
    if (!dialog.open) dialog.showModal();
    if (view === "warning") dialog.scrollTop = 0;
    (focus || buttons[0])?.focus(view === "warning" ? { preventScroll: true } : undefined);
    return buttons;
  }

  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    if (cancelAction) invoke(cancelAction);
    else close();
  });

  function wrapSelector(input) {
    const selector = node("span", undefined, "editor-select");
    const chevron = node("span", "⌄", "chevron");
    chevron.setAttribute("aria-hidden", "true");
    selector.append(input, chevron);
    return selector;
  }

  function field(label, input) {
    const wrapper = node("label", undefined, "editor-field");
    wrapper.append(node("span", label, "eyebrow"), input.localName === "select" ? wrapSelector(input) : input);
    return wrapper;
  }

  function choices(items, style) {
    const list = node("div", undefined, "editor-choice-list");
    for (const [label, handler, key, disabled] of items) {
      const control = button(label, () => invoke(handler), style);
      control.disabled = Boolean(disabled);
      if (key) control.setAttribute("aria-keyshortcuts", key);
      list.append(control);
    }
    return list;
  }

  function output(contents) {
    return node("pre", contents, "editor-output path");
  }

  function reset() {
    close();
    setCommitOpen(false);
  }

  function documentLabel(path) {
    const parts = path.split("/").slice(1).map(part => part.replace(/\.md$/i, "").split(/[-_]/).map(word =>
      word ? word[0].toUpperCase() + word.slice(1) : ""
    ).join(" "));
    return parts.join(" / ");
  }

  function currentDocument(origin) {
    const snapshot = getState();
    return () => getState()?.session === snapshot.session &&
      getState()?.workspace.path === snapshot.workspace.path && getDocument() === origin;
  }

  function documentRows(items) {
    const list = node("div", undefined, "document-dialog-rows");
    for (const [label, mode, path] of items) {
      const row = button(label, () => invoke(() => openDocument(mode, path)), "quiet rail-row");
      row.setAttribute("aria-current", getDocument()?.path === path ? "page" : "false");
      row.title = path;
      list.append(row);
    }
    return list;
  }

  function documents() {
    const state = getState();
    const core = coreDocuments.map(([label, path]) => [label, path, path]);
    const manuscript = state.manuscripts.map(path => [documentLabel(path), "manuscript", path]);
    show({
      title: "문서 열기", view: "documents",
      description: state.session + "에서 작업할 문서를 선택하세요.",
      fields: [
        node("p", "핵심 문서", "eyebrow advice-field-label"), documentRows(core),
        node("p", "원고", "eyebrow advice-field-label"), documentRows(manuscript)
      ],
      controls: [["로비로 돌아가기", pauseSession], ["새 원고", newDocument, "primary"]]
    });
  }

  function sessions() {
    const state = getState();
    show({
      title: "집필 세션",
      fields: [choices(state.sessions.filter(item => item.ready).map(item => [item.name, async () => {
        if (item.name === state.session) return close();
        const change = () => request("open-session", { name: item.name });
        if (hasDrafts()) return leave("세션을 전환하시겠습니까?", change);
        return change();
      }]))],
      controls: [["로비로 돌아가기", pauseSession], ["완료", close, "primary"]]
    });
  }

  async function preview(container, markdown) {
    const version = ++previewVersion;
    container.replaceChildren();
    const response = await request("editor-render", { text: markdown });
    if (version !== previewVersion) return;

    const allowed = new Set([
      "blockquote", "br", "code", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr",
      "li", "ol", "p", "pre", "span", "strong", "ul"
    ]);
    const template = node("template");
    template.innerHTML = response.html;
    function appendTextAndMarkup(source, destination) {
      for (const child of source.childNodes) {
        if (child.nodeType === Node.TEXT_NODE) {
          destination.append(document.createTextNode(child.textContent));
        } else if (child.nodeType === Node.ELEMENT_NODE) {
          const tag = child.localName;
          if (!allowed.has(tag)) continue;
          const element = node(tag);
          if (tag === "ol" && child.hasAttribute("start")) {
            const first = child.getAttribute("start");
            if (/^[0-9]+$/.test(first)) element.start = Number(first);
          }
          appendTextAndMarkup(child, element);
          destination.append(element);
        }
      }
    }
    appendTextAndMarkup(template.content, container);
  }

  function leave(title, run) {
    show({
      title,
      view: "leave",
      description: "이 세션에 저장하지 않은 변경 사항이 있습니다.",
      controls: [["집필 계속", close], ["변경 사항 버리기", run, "primary"]]
    });
  }

  function closeWindow({ save, discard, cancel }) {
    let rendered;
    const stay = async () => {
      await cancel();
      if (version === rendered) close();
    };
    const controls = [["집필 계속", stay], ["초안 버리기", discard, save ? undefined : "primary"]];
    if (save) controls.push(["저장하고 닫기", async () => {
      try {
        await save(stay);
      } catch (error) {
        await stay();
        throw error;
      }
    }, "primary"]);
    show({
      title: "편집기를 나가시겠습니까?",
      view: "leave",
      description: "이 세션에 저장하지 않은 변경 사항이 있습니다.",
      controls,
      cancel: stay
    });
    rendered = version;
  }

  function pauseSession() {
    close();
    return pause();
  }

  function closeEditor() {
    close();
    return returnToLobby();
  }

  function revisionConflict(expected, current, compare) {
    const details = node("div", undefined, "editor-revision-conflict");
    details.append(node("strong", "저장 차단됨"), node("p",
      "예상 " + (expected?.slice(0, 7) || "새 파일") + " / 현재 " + (current?.slice(0, 7) || (current === null ? "없음" : "사용 불가"))));
    show({
      title: "저장 버전 변경됨",
      view: "conflict",
      description: "초안을 보존했습니다. 편집 내용을 다시 적용하기 전에 저장 파일을 확인하세요.",
      fields: [details],
      controls: [["계속 편집", close], ["저장 버전 비교", compare, "primary"]],
      cancel: close
    });
  }

  function confirmRevisionReload(reload) {
    show({
      title: "저장 버전을 다시 불러오시겠습니까?",
      view: "leave",
      description: "다시 불러오면 저장하지 않은 초안이 표시된 저장 버전으로 교체됩니다.",
      controls: [["초안 유지", close], ["초안 버리고 다시 불러오기", reload, "danger"]],
      cancel: close
    });
  }

  function present(result, onComplete, decision = "editor-decide", onCancel = close, context) {
    rememberHistoryWarning(result, context);
    if (result.status === "completed") return onComplete(result);
    if (result.status === "awaiting_decision") return warning(result, onComplete, decision, onCancel, context);
    if (result.status === "awaiting_commit_confirmation" && context?.confirmCommit) {
      return context.confirmCommit(result.pending_id);
    }
    if (result.status === "cancelled") return onCancel();
    const abandoned = context?.onFailure?.();
    if (result.status === "stale") {
      if (result.request_stale) show({
        title: "요청 확인 필요",
        description: result.message || "로그인 중 요청이나 설정이 변경되었습니다. 현재 상태에서 다시 요청하세요.",
        controls: [["집필 계속", close]]
      });
      else if (context?.onStale) context.onStale(result);
      else show({
        title: "저장 버전 변경됨",
        view: "conflict",
        description: result.message || "이 작업을 시작한 뒤 문서가 변경되었습니다.",
        controls: [["집필 계속", close], ["문서 열기", documents, "primary"]]
      });
      if (context?.historyWarning && dialog.open) showHistoryWarning(context.historyWarning);
      return abandoned;
    }
    if (result.status === "recovery_required" && decision === "commit-decide") return commitStatus();
    show({
      title: result.status === "recovery_required" ? "작업 상태 확인 필요" : "Story에서 작업을 완료할 수 없음",
      description: result.message || "작업 상태를 확인할 수 없습니다.",
      historyWarning: context?.historyWarning,
      controls: [["편집기로 돌아가기", close]]
    });
    return abandoned;
  }

  async function waitForFileCommand(initial, context) {
    const operationId = initial.operation_id;
    let current = initial;
    let visibleStatus = "";
    let dialogVersion;
    let cancelling = false;
    let busy = false;

    async function send(action, extra = {}) {
      if (busy) return;
      busy = true;
      try {
        await request(action, { operation_id: operationId, ...extra });
      } catch (error) {
        if (dialog.open && version === dialogVersion) showError(error.message);
      } finally {
        busy = false;
      }
    }

    async function cancelRequest() {
      if (cancelling) return;
      cancelling = true;
      visibleStatus = "";
      try {
        await request("editor-command-cancel", { operation_id: operationId });
      } catch (error) {
        cancelling = false;
        if (dialog.open && version === dialogVersion) showError(error.message);
      }
    }

    function display(status) {
      const controls = [["취소", cancelRequest]];
      const fields = [];
      let description = "이 작업의 경고를 확인하고 있습니다.";
      let focus;
      if (cancelling) description = "요청을 안전하게 중단하고 있습니다.";
      else if (status === "required") {
        description = "이 요청을 계속하려면 Google 로그인이 필요합니다.";
        controls.push(["Google 로그인", () => send("editor-command-sign-in"), "primary"]);
      } else if (status === "signing_in") {
        description = "Google 로그인을 진행하고 있습니다. 브라우저의 안내를 확인하세요.";
      } else if (status === "code_required") {
        description = "Google에서 발급한 인증 코드를 입력하세요.";
        const input = node("input");
        input.type = "password";
        input.autocomplete = "off";
        input.maxLength = 2048;
        fields.push(field("인증 코드", input));
        focus = input;
        const submitCode = () => {
          const code = input.value.trim();
          input.value = "";
          return send("editor-command-sign-in-code", { code });
        };
        input.addEventListener("keydown", event => {
          if (event.key === "Enter") { event.preventDefault(); invoke(submitCode); }
        });
        controls.push(["코드 확인", submitCode, "primary"]);
      } else if (status === "authenticated") {
        description = "Google 로그인을 완료했습니다. 원래 요청을 확인하고 있습니다.";
      }
      show({ title: "파일 요청", view: "command-authentication", description, fields, controls,
        cancel: cancelRequest, focus });
      dialogVersion = version;
    }

    try {
      while (current.state === "running") {
        if ((context.isCurrent && !context.isCurrent()) || (dialogVersion && (!dialog.open || version !== dialogVersion))) {
          await cancelRequest();
        }
        const status = cancelling ? "cancelling" : current.authentication?.status || "running";
        if (status !== visibleStatus && (!dialogVersion || dialog.open && version === dialogVersion)) {
          visibleStatus = status;
          display(status);
        }
        await new Promise(resolve => setTimeout(resolve, 150));
        current = await request("editor-command-poll", { operation_id: operationId });
      }
    } catch (_) {
      try {
        current = await request("editor-command-cancel", { operation_id: operationId });
        while (current.state === "running") {
          await new Promise(resolve => setTimeout(resolve, 150));
          current = await request("editor-command-poll", { operation_id: operationId });
        }
      } catch (_) { /* the attachment retains any unfinished request */ }
      throw new Error("파일 요청의 결과를 확인하지 못했습니다. 저장 상태를 확인하세요.");
    }
    if (dialog.open && version === dialogVersion) close();
    return current.result;
  }

  async function perform(action, data, onComplete, decision, onCancel, context = { action, data }) {
    if (action !== "editor-decide" && action !== "commit-decide") {
      context.historyWarning = "";
      reportHistoryWarning?.("");
    }
    try {
      let result = await request(action, data);
      if (result.status === "command_pending") result = await waitForFileCommand(result, context);
      if (context.isCurrent && !context.isCurrent()) return;
      return await present(result, onComplete, decision, onCancel, context);
    } catch (error) {
      if (context.isCurrent && !context.isCurrent()) return;
      rememberHistoryWarning(error, context);
      if (context.historyWarning && dialog.open) showHistoryWarning(context.historyWarning);
      await context.onFailure?.();
      throw error;
    }
  }

  function warning(result, onComplete, decision, onCancel, context) {
    let busy = false;
    const decide = async choice => {
      if (busy) return;
      busy = true;
      try {
        await perform(decision, { pending_id: result.pending_id, choice }, onComplete, decision, onCancel, context);
      } finally {
        busy = false;
      }
    };
    const back = () => decide("cancel");
    function display() {
      const cards = result.warnings.map(warning => {
        const item = node("div", undefined, "editor-warning");
        const reason = writingWarningLabel(warning.code);
        const label = reason;
        item.append(node("strong", [label, writingWarningHeading(warning.heading)].filter(Boolean).join(", ")));
        const path = warning.line == null ? warning.path : warning.path + ":" + warning.line;
        const location = [path, warning.related_path].filter(Boolean).join(", ");
        if (location) item.append(node("p", location, "path"));
        return item;
      });
      let fields = cards;
      const controls = [["취소", back]];
      const explanation = result.advice?.response_text || result.advisory_text;
      if (explanation && decision !== "commit-decide") controls.push(["경고 설명", () => {
        let response = output(explanation);
        if (result.advice?.response_text) {
          response = node("div", undefined, "editor-output path");
          response.append(node("pre", explanation, "advice-copy"),
            responseMetadataFooter(result.advice.response_metadata));
        }
        show({
          title: "총괄 설명",
          view: "warning-explanation",
          fields: [response],
          historyWarning: context?.historyWarning,
          controls: [["뒤로", display]],
          cancel: display
        });
      }]);
      const commit = decision === "commit-decide";
      const rename = context?.action === "editor-rename";
      const remove = context?.action === "editor-delete";
      const opening = context?.action === "editor-open" || context?.action === "editor-new";
      const title = commit ? "커밋 경고" : rename ? "이름 변경으로 링크가 깨질 수 있음" :
        remove ? "다른 문서에서 이 원고를 참조하고 있음" : opening ? "원고 열기" : "이 경고 확인";
      const view = commit ? "warning" : rename ? "rename-warning" : remove ? "delete-warning" : "warning-open";
      const description = commit ? "커밋 확인은 방금 검토한 미리보기에 적용됩니다." :
        rename ? "계속하면 파일 경로가 바뀝니다." :
        remove ? "삭제할 파일을 참조하는 문서가 있습니다." :
        result.message || "한 번 무시는 이 요청에만 적용됩니다.";
      if (commit) {
        const list = node("div", undefined, "commit-warning-list");
        list.tabIndex = 0;
        list.setAttribute("role", "region");
        list.setAttribute("aria-label", "커밋 경고");
        list.append(...cards);
        const guidance = node("p", "한 번 무시를 선택하면 최종 커밋 미리보기가 열립니다. 취소하면 저장된 변경 사항으로 돌아갑니다.", "commit-warning-guidance");
        fields = [list, guidance];
      }
      if (rename) {
        fields.push(node("p", "기존 경로 " + context.data.path + "\n새 경로 " + context.data.new_path, "path warning-paths"));
        fields.push(node("p", "이름을 바꾼 뒤 참조하는 곳도 수정하세요.", "editor-dialog-description"));
      }
      if (remove) fields.push(node("p", "원고를 삭제한 뒤 연결된 링크는 직접 고쳐야 합니다.", "editor-dialog-description"));
      controls.push(["한 번 무시", () => decide("ignore"), remove ? "danger" : "primary"]);
      show({ title, view, description, fields, controls, cancel: back, historyWarning: context?.historyWarning });
      context?.onWarningShown?.(version);
    }
    display();
  }

  function newDocument() {
    choosePart();
  }

  function choosePart() {
    const paths = getState().manuscripts;
    const parts = [...new Set(paths.map(path => path.split("/").slice(0, -1).join("/")))];
    if (!parts.length) parts.push("manuscript/part-01");
    const activePart = getDocument()?.path.split("/").slice(0, -1).join("/");
    const draft = { part: parts.includes(activePart) ? activePart : parts[0], filename: "" };

    function suggestFilename() {
      let number = 1;
      const used = new Set(paths);
      const next = () => "chapter-" + String(number).padStart(2, "0") + ".md";
      while (used.has(draft.part + "/" + next())) number++;
      return next();
    }

    function showForm() {
      const part = button("", showOptions, "selector");
      const chevron = node("span", "⌄", "chevron");
      chevron.setAttribute("aria-hidden", "true");
      part.append(node("span", draft.part.split("/").at(-1)), chevron);
      part.setAttribute("aria-haspopup", "dialog");

      const name = node("input");
      name.value = draft.filename || suggestFilename();
      name.maxLength = 240;
      const row = node("div", undefined, "editor-new-file-inputs");
      row.append(field("부", part), field("파일명", name));
      const fullPath = node("p", draft.part + "/" + name.value, "path");
      name.addEventListener("input", () => {
        draft.filename = name.value;
        fullPath.textContent = draft.part + "/" + name.value;
      });
      show({
        title: "새 원고",
        view: "new",
        description: "부를 선택하고 Markdown 파일명을 입력하세요. 저장하면 파일을 만듭니다.",
        fields: [row, fullPath],
        controls: [
          ["취소", close],
          ["새 초안 열기", () => {
            const data = { path: draft.part + "/" + name.value.trim() };
            const context = { action: "editor-new", data, isCurrent: currentDocument(getDocument()) };
            return perform("editor-new", data, result => {
              close();
              applyDocument(result.document, true);
            }, undefined, undefined, context);
          }, "primary"]
        ],
        focus: name
      });
    }

    function showOptions() {
      const options = node("div", undefined, "document-dialog-rows");
      for (const item of parts) {
        const choice = button(documentLabel(item), () => { draft.part = item; showForm(); }, "quiet rail-row");
        choice.setAttribute("aria-current", item === draft.part ? "page" : "false");
        options.append(choice);
      }
      show({
        title: "원고 부 선택",
        view: "manuscript-part",
        description: "새 초안이 속할 부를 선택하세요.",
        fields: [options], controls: [["취소", showForm]], cancel: showForm
      });
    }

    showForm();
  }

  function fileOptions() {
    const document = getDocument();
    const manuscript = document?.mode === "manuscript";
    const options = [
      ["새 원고…", newDocument],
      ["저장", () => save(), "Control+S F9", element("editor-save").disabled]
    ];
    if (manuscript && document.sha256 && !isDirty()) {
      options.push(null, ["원고 이름 변경…", () => rename(document)], ["원고 삭제…", () => remove(document)]);
    }
    options.push(null, ["변경 사항 검토…", commits], null, ["세션 일시 중지", pauseSession], ["편집기 닫기", closeEditor, "Control+Q"], ["Story 종료", quitStory]);
    return options;
  }

  function rename(document) {
    const input = node("input");
    const split = document.path.lastIndexOf("/");
    input.value = document.path.slice(split + 1);
    input.maxLength = 240;
    const target = () => document.path.slice(0, split + 1) + input.value.trim();
    const proposed = node("p", target(), "path");
    const existing = node("div", undefined, "editor-field");
    existing.append(node("span", "현재 경로", "eyebrow"), node("p", document.path, "path"));
    const destination = node("div", undefined, "editor-field");
    destination.append(node("span", "새 경로", "eyebrow"), proposed);
    input.addEventListener("input", () => { proposed.textContent = target(); });
    show({
      title: "원고 이름 변경",
      view: "rename",
      description: "현재 경로와 변경할 경로를 확인하세요.",
      fields: [existing, field("새 파일명", input), destination],
      controls: [["취소", close], ["이름 변경", () => {
        const data = { path: document.path, new_path: target(), expected_sha256: document.sha256 };
        return perform("editor-rename", data, result => { close(); applyDocument(result.document); },
          undefined, undefined, { action: "editor-rename", data, isCurrent: currentDocument(document) });
      }, "primary"]],
      focus: input
    });
  }

  function remove(document) {
    show({
      title: "원고를 삭제하시겠습니까?",
      view: "delete",
      description: document.path,
      controls: [["취소", close], ["원고 삭제", () => {
        const data = { path: document.path, expected_sha256: document.sha256, confirmed: true };
        return perform("editor-delete", data, () => {
          applyDocument(null);
          show({
            title: "원고 삭제됨",
            view: "deleted",
            description: document.path,
            fields: [outcomeCard("저장된 변경 사항 기록됨", "다른 로컬 변경 사항과 함께 삭제 내용을 검토하세요.")],
            controls: [["집필 계속", documents], ["변경 사항 검토", commits, "primary"]]
          });
        }, undefined, undefined, { action: "editor-delete", data, isCurrent: currentDocument(document) });
      }, "primary"]]
    });
  }

  function edit(input, { isCurrent, mutate, history }) {
    function capture() {
      return {
        value: input.value,
        start: input.selectionStart,
        end: input.selectionEnd,
        direction: input.selectionDirection
      };
    }

    function returnToDraft(selection) {
      close();
      if (!isCurrent()) return false;
      input.focus();
      if (selection?.value === input.value) {
        input.setSelectionRange(selection.start, selection.end, selection.direction);
      }
      return true;
    }

    function applySelection(selection, kind) {
      close();
      const edit = mutate(selection, kind);
      if (!edit) return;
      const indent = kind === "indent";
      const dirty = isDirty() || !getDocument()?.sha256;
      const badge = node("p", dirty ? "저장하지 않은 편집 내용" : "저장됨", "writing-status");
      badge.dataset.state = dirty ? "dirty" : "saved";
      show({
        title: indent ? "초안에 들여쓰기 적용됨" : "선택 내용 삭제됨",
        description: indent ? "선택된 Markdown을 한 단계 들여썼습니다." :
          "선택한 문단을 초안에서 삭제했습니다.",
        view: "edit-receipt",
        fields: [badge],
        controls: [
          ["실행 취소", () => { close(); edit.undo(); }],
          ["초안으로 돌아가기", () => returnToDraft(edit.selection), "primary"]
        ],
        cancel: () => returnToDraft(edit.selection)
      });
    }

    function showSelection(selection) {
      if (!isCurrent() || selection.end <= selection.start || input.value !== selection.value) return;
      const passage = selection.value.slice(selection.start, selection.end);
      const excerpt = node("div", passage, "editor-selection-passage");
      excerpt.tabIndex = 0;
      excerpt.setAttribute("role", "region");
      excerpt.setAttribute("aria-label", "선택한 문단");
      show({
        title: "텍스트 선택됨",
        view: "edit-selection",
        description: "선택한 텍스트를 들여쓰거나 초안에서 지울 수 있습니다.",
        fields: [excerpt],
        controls: [
          ["취소", () => returnToDraft(selection)],
          ["선택 영역 들여쓰기", () => applySelection(selection, "indent")],
          ["선택 텍스트 삭제", () => applySelection(selection, "delete"), "danger"]
        ],
        cancel: () => returnToDraft(selection)
      });
    }

    const selection = capture();
    const emptySelection = selection.start === selection.end;
    const menu = node("div", undefined, "editor-choice-list");
    for (const [label, run, disabled] of [
      ["실행 취소", () => { if (returnToDraft(selection)) history(true); }],
      ["다시 실행", () => { if (returnToDraft(selection)) history(false); }],
      ["모두 선택", () => {
        if (!isCurrent()) return;
        input.setSelectionRange(0, input.value.length);
        showSelection(capture());
      }, !selection.value],
      ["선택 영역 들여쓰기", () => applySelection(selection, "indent"), emptySelection],
      ["선택 텍스트 삭제", () => showSelection(selection), emptySelection]
    ]) {
      const action = button(label, () => invoke(run), "quiet rail-row");
      action.disabled = Boolean(disabled);
      menu.append(action);
    }
    show({
      title: "원고 편집",
      view: "edit",
      description: "편집 명령은 현재 초안에 적용됩니다.",
      fields: [menu],
      controls: [["닫기", () => returnToDraft(selection)]],
      cancel: () => returnToDraft(selection)
    });
  }

  function setCommitOpen(visible) {
    commitView = visible;
    element("commit-workspace").hidden = !visible;
    element("commit-footer").hidden = !visible;
    element("writing-editor").hidden = visible || !getState().session;
    element("editor-footer").hidden = visible || !getState().session;
  }

  function commitScreen(title, description, left, right, controls) {
    close();
    setCommitOpen(true);
    element("commit-title").textContent = title;
    element("commit-description").textContent = description;
    element("commit-files").replaceChildren(...left);
    element("commit-details").replaceChildren(...right);
    element("commit-error").hidden = true;
    const buttons = controls.map(([label, action, style]) => button(label, () => {
      Promise.resolve().then(action).catch(error => {
        if (!commitView) return report(error.message);
        element("commit-error").textContent = error.message;
        element("commit-error").hidden = false;
      });
    }, style));
    element("commit-actions").replaceChildren(...buttons);
    buttons[0]?.focus();
    return buttons;
  }

  function diffView(text) {
    const wrapper = node("div", undefined, "commit-diff");
    const result = output("");
    result.tabIndex = 0;
    result.setAttribute("aria-label", "전체 변경 내용");
    wrapper.append(result);
    const lines = text ? text.split("\n") : [];
    const pageSize = 900;
    const pages = Math.ceil(lines.length / pageSize);
    let page = 0;
    let paging;
    if (pages > 1) {
      paging = node("div");
      paging.setAttribute("role", "group");
      paging.setAttribute("aria-label", "변경 내용 페이지");
      wrapper.append(paging);
    }
    function display() {
      result.replaceChildren(...lines.slice(page * pageSize, (page + 1) * pageSize).map(line => {
        const item = node("span", line);
        if (line.startsWith("+") && !line.startsWith("+++ ")) item.dataset.kind = "add";
        if (line.startsWith("-") && !line.startsWith("--- ")) item.dataset.kind = "remove";
        return item;
      }));
      if (!lines.length) result.textContent = "저장된 변경 내용이 없습니다.";
      result.scrollTop = 0;
      if (paging) {
        const prior = button("이전 페이지", () => { page--; display(); });
        prior.disabled = page === 0;
        const next = button("다음 페이지", () => { page++; display(); });
        next.disabled = page >= pages - 1;
        paging.replaceChildren(prior, node("span", "페이지 " + (page + 1) + " / " + pages), next);
      }
    }
    display();
    return wrapper;
  }

  function commitMeta(prepared) {
    const details = node("div", undefined, "commit-meta");
    details.append(node("p", "세션 브랜치", "eyebrow"));
    if (prepared) {
      details.append(node("p", prepared.branch, "path"), node("p", "기준 HEAD " + prepared.base_head.slice(0, 7), "path"));
      if (prepared.author) details.append(node("p", "작성자 " + prepared.author.name + " <" + prepared.author.email + ">", "path"));
      if (prepared.index_clean) details.append(node("p", "미리보기 시점의 Git 인덱스에 변경 사항 없음"));
    }
    return details;
  }

  function candidateLabel(candidate) {
    const change = !candidate.before_sha256 ? "추가됨" : candidate.after_sha256 ? "수정됨" : "삭제됨";
    const part = candidate.path.split("/").at(-2);
    return [change, part].filter(Boolean).join(", ");
  }

  async function commits() {
    const { paths } = await request("commit-candidates");
    showChanges({
      paths, selected: new Set(paths.map(item => item.path)), inspected: paths[0], message: "", prepared: null
    });
  }

  function showChanges(draft) {
    const rows = node("div", undefined, "commit-file-list");
    if (draft.paths.length === 2) rows.classList.add("commit-file-list-two");
    const count = node("p");
    const activePath = node("p", undefined, "path");
    const activeDiff = node("div");
    const session = node("div", undefined, "commit-meta");
    const message = node("input");
    message.value = draft.message;
    message.placeholder = "저장된 변경 사항 설명";
    const messageField = field("커밋 메시지", message);
    messageField.classList.add("commit-message-field");
    let browsing = false;
    let previewing = false;
    let ticket = 0;
    let selectionVersion = 0;
    let continueButton;
    const currentScreen = () => commitView && continueButton?.isConnected;
    let nextCandidate;
    const otherDiff = button("", () => {
      const candidate = nextCandidate;
      if (candidate) invoke(() => inspect(candidate));
    }, "quiet commit-other-diff");

    function renderInspection() {
      const inspected = draft.inspected;
      activePath.textContent = inspected?.path || "저장된 변경 사항을 미리 볼 파일을 선택하세요.";
      activeDiff.classList.toggle("commit-diff-empty", !draft.prepared);
      activeDiff.replaceChildren(...(inspected && draft.prepared ? [diffView(draft.prepared.diff)] : []));
      for (const name of rows.querySelectorAll("button")) {
        name.setAttribute("aria-current", String(name.title === inspected?.path));
      }
    }

    function updateSelection() {
      const selected = draft.selected.size;
      const remaining = draft.paths.length - selected;
      count.textContent = selected + "개 선택됨" + (selected && remaining ? ". " + remaining + "개는 작업 트리에 남음" : "");
      for (const check of rows.querySelectorAll("input")) check.checked = draft.selected.has(check.value);
      nextCandidate = undefined;
      if (selected > 1 && draft.inspected) {
        const nextIndex = draft.paths.indexOf(draft.inspected) + 1;
        const ordered = [...draft.paths.slice(nextIndex), ...draft.paths.slice(0, nextIndex)];
        nextCandidate = ordered.find(item => item !== draft.inspected && draft.selected.has(item.path));
      }
      otherDiff.hidden = !nextCandidate;
      otherDiff.disabled = previewing;
      if (nextCandidate) {
        otherDiff.textContent = formatDocumentName(nextCandidate.path) + " 변경 내용 보기";
        otherDiff.title = otherDiff.textContent;
      }
      if (continueButton) continueButton.disabled = browsing || previewing || !selected || !message.value.trim();
    }

    function selectionChanged() {
      selectionVersion++;
      if (!draft.selected.size) {
        selectInspection(null);
      } else if (!draft.selected.has(draft.inspected?.path)) {
        const candidate = draft.paths.find(item => draft.selected.has(item.path));
        if (selectInspection(candidate)) invoke(loadInspection);
      }
      updateSelection();
    }

    function selectInspection(candidate) {
      if (candidate && draft.inspected === candidate && (browsing || previewing)) return false;
      if (draft.inspected !== candidate) draft.prepared = null;
      draft.inspected = candidate;
      ticket++;
      renderInspection();
      return true;
    }

    function inspect(candidate) {
      if (!currentScreen() || !selectInspection(candidate)) return;
      updateSelection();
      return loadInspection();
    }

    async function loadInspection() {
      const candidate = draft.inspected;
      if (!currentScreen() || !candidate || browsing || previewing) return;
      const requestTicket = ticket;
      browsing = true;
      updateSelection();
      try {
        const group = candidate.rename_group;
        const paths = draft.paths.filter(item => item.path === candidate.path || (group && item.rename_group === group)).map(item => item.path);
        const prepared = await request("commit-preview", { paths, message: message.value.trim() || "Review saved changes" });
        if (!currentScreen() || requestTicket !== ticket) return;
        draft.prepared = prepared;
        renderInspection();
        session.replaceChildren(...commitMeta(prepared).children);
      } finally {
        browsing = false;
        updateSelection();
        if (currentScreen() && requestTicket !== ticket) return loadInspection();
      }
    }
    for (const candidate of draft.paths) {
      const row = node("div", undefined, "commit-file-row");
      const check = node("input");
      check.type = "checkbox";
      check.value = candidate.path;
      check.setAttribute("aria-label", "포함 " + candidate.path);
      check.addEventListener("change", () => {
        const group = candidate.rename_group;
        for (const item of draft.paths) {
          if (item.path !== candidate.path && (!group || item.rename_group !== group)) continue;
          if (check.checked) draft.selected.add(item.path);
          else draft.selected.delete(item.path);
        }
        selectionChanged();
      });
      const name = button(candidate.path.split("/").at(-1), () => invoke(() => inspect(candidate)), "quiet");
      name.title = candidate.path;
      row.append(check, name, node("small", candidateLabel(candidate)));
      rows.append(row);
    }
    const bulk = node("div", undefined, "commit-selection-tools");
    bulk.append(
      button("저장 항목 모두 선택", () => { for (const row of draft.paths) draft.selected.add(row.path); selectionChanged(); }),
      button("선택 해제", () => { draft.selected.clear(); selectionChanged(); }, "quiet")
    );
    session.replaceChildren(...commitMeta(draft.prepared).children);
    const buttons = commitScreen("변경 사항 검토", "이번 커밋에 포함할 변경 사항을 선택하세요.",
      [node("h3", "저장된 파일"), count, rows, bulk, session],
      [node("h3", "저장된 변경 내용"), activePath, activeDiff, messageField, node("p", "선택한 저장 버전만 이 커밋에 포함됩니다."), otherDiff],
      [["취소", () => { ticket++; setCommitOpen(false); }], ["커밋 미리보기", async () => {
        if (!currentScreen() || continueButton.disabled) return;
        previewing = true;
        updateSelection();
        const version = selectionVersion;
        const previewTicket = ticket;
        draft.message = message.value.trim();
        try {
          const paths = [...draft.selected];
          const text = draft.message;
          const prepared = await request("commit-preview", { paths, message: text });
          const matches = version === selectionVersion && message.value.trim() === text;
          if (currentScreen() && matches) commitPreview(prepared, draft);
        } finally {
          previewing = false;
          if (currentScreen()) {
            updateSelection();
            if (previewTicket !== ticket) invoke(loadInspection);
          }
        }
      }, "primary commit-preview-action"]]);
    continueButton = buttons[1];
    message.addEventListener("input", () => { draft.message = message.value; updateSelection(); });
    renderInspection();
    updateSelection();
    if (draft.inspected) invoke(() => inspect(draft.inspected));
  }

  function commitPreview(prepared, draft, finalId = null) {
    const message = node("input");
    message.value = prepared.message;
    message.readOnly = true;
    const messageField = field("커밋 메시지", message);
    messageField.classList.add("commit-message-field");
    const rows = node("div", undefined, "commit-file-list");
    for (const summary of prepared.paths) {
      const row = node("div", undefined, "commit-file-row commit-preview-row");
      row.append(node("strong", summary.path.split("/").at(-1)));
      const revision = summary.after_sha256 || summary.before_sha256;
      row.append(node("small", candidateLabel(summary) + (revision ? "; 버전 " + revision.slice(0, 7) : ""), "path"));
      rows.append(row);
    }
    let busy = false;
    const back = () => showChanges(draft);
    const selection = new Set(prepared.paths.map(item => item.path));
    const retained = draft.paths.filter(item => !selection.has(item.path));
    const selectedPaths = node("ul", undefined, "path");
    for (const path of selection) selectedPaths.append(node("li", path));
    const details = [node("h3", "커밋할 변경 내용"), selectedPaths, diffView(prepared.diff), messageField];
    if (retained.length === 1) details.push(node("p", retained[0].path + " 파일은 작업 트리에 남습니다."));
    const title = finalId ? "최종 커밋 확인" : "로컬 커밋 확인";
    const description = finalId ? "경고를 한 번 무시했습니다. 이 변경 내용을 커밋하려면 확인을 선택하세요." :
      "선택한 경로와 메시지, 커밋할 변경 내용을 확인하세요.";
    const actions = commitScreen(title, description,
      [node("h3", "선택한 파일"), node("p", prepared.paths.length + "개 선택됨. " + retained.length + "개는 작업 트리에 남음"), rows, commitMeta(prepared)],
      details,
      [[finalId ? "취소" : "뒤로", () => finalId ? finish(false) : back()], [title, () => finish(true), "primary"]]);

    async function finish(approved) {
      if (busy) return;
      busy = true;
      actions[0].disabled = actions[1].disabled = true;
      const complete = async () => {
        const { outcome } = await request("commit-status");
        show({
          title: "로컬 커밋 생성됨",
          view: "commit-done",
          description: getState().session + " 세션의 선택한 변경 사항을 커밋했습니다.",
          fields: [
            outcomeCard((outcome?.commit_id || outcome?.commit) ? "커밋 " + (outcome.commit_id || outcome.commit).slice(0, 7) : "저장된 변경 사항 커밋 완료", prepared.message),
            node("p", "세션에 남은 저장된 변경 사항을 확인하세요.", "editor-dialog-description")
          ],
          controls: [["집필로 돌아가기", close], ["커밋 상태", commitStatus, "primary"]]
        });
      };
      try {
        const result = finalId ?
          await request("commit-finish-confirmation", { pending_id: finalId, approved }) :
          await request("commit-confirm", { preview_id: prepared.preview_id });
        setCommitOpen(false);
        const cancel = () => { close(); return back(); };
        const context = { confirmCommit: id => commitPreview(prepared, draft, id) };
        await present(result, complete, "commit-decide", cancel, context);
      } finally {
        busy = false;
        actions[0].disabled = actions[1].disabled = false;
      }
    }
  }

  function outcomeCard(label, detail, danger = false) {
    const panel = node("div", undefined, danger ? "commit-outcome danger-outcome" : "commit-outcome");
    panel.append(node("strong", label), node("p", detail));
    return panel;
  }

  async function commitStatus(sessionId = getState().session) {
    const state = getState();
    const outcome = sessionId === state.session ? (await request("commit-status")).outcome :
      await request("workspace-commit-status", { session: sessionId });
    const recovery = Boolean(outcome?.settlement_required);
    const fields = [];
    if (recovery) {
      fields.push(
        outcomeCard("결과 불명",
          "세션 브랜치 검사" + (outcome.preview_id ? " 및 미리보기 " + outcome.preview_id.slice(0, 7) : "") +
          " 후에 커밋을 다시 시도하세요.", true),
        node("p", "복구가 필요한 동안 추가 커밋이 차단됩니다.", "editor-dialog-description")
      );
    } else {
      const selector = node("select");
      selector.setAttribute("aria-label", "커밋 상태 세션");
      for (const session of state.sessions) {
        const choice = node("option", session.name);
        choice.value = session.name;
        selector.append(choice);
      }
      selector.value = sessionId;
      selector.addEventListener("change", () => invoke(() => commitStatus(selector.value)));
      const session = state.sessions.find(item => item.name === sessionId);
      fields.push(wrapSelector(selector), outcomeCard(
        (outcome?.commit_id || outcome?.commit) ? "커밋 " + (outcome.commit_id || outcome.commit).slice(0, 7) : "중단된 커밋 없음",
        session?.ready ? "선택한 세션이 준비되었습니다." : "선택한 세션에 확인이 필요합니다."
      ));
    }
    show({
      title: recovery ? "커밋 상태 확인 필요" : "커밋 상태",
      description: recovery ? sessionId + ": 마지막 시도에서 최종 결과를 확인하지 못했습니다." :
        "선택한 세션의 마지막 로컬 커밋 결과를 확인하세요.",
      view: recovery ? "commit-recovery" : "commit-status",
      fields, controls: [["닫기", close]]
    });
  }

  function help(back = close) {
    const keys = node("dl", undefined, "editor-help-keys");
    for (const [action, key] of [
      ["문서", "Ctrl+G / F2"], ["도구", "Ctrl+R / F8"], ["파일 메뉴", "Ctrl+X / F10"],
      ["저장", "Ctrl+S / F9"], ["편집기 닫기", "Ctrl+Q"], ["전문가", "F3"], ["질문", "F4"],
      ["검토", "F5"], ["참고 자료", "F6"], ["에이전트", "F7"], ["에이전트 메뉴", "Ctrl+O"]
    ]) {
      const pair = node("div");
      pair.append(node("dt", action), node("dd", key));
      keys.append(pair);
    }
    show({
      title: "집필 및 편집기 도움말",
      view: "editor-help",
      description: "집필 중에는 Ctrl 단축키를 사용하세요. 메뉴를 연 상태에서는 작업 옆의 키로 선택하세요.",
      fields: [keys, node("p", "문서 선택기에서 모드와 파일을 선택하세요. 파일 메뉴에는 원고 변경 및 로컬 커밋이 있습니다.", "editor-dialog-description")],
      controls: [["뒤로", () => { close(); back(); }, "", false, "Escape"], ["편집기로 이동", close, "primary"]],
      cancel: () => { close(); back(); }
    });
  }

  return {
    reset, close, closeWindow, documents, sessions, preview, leave, perform, fileOptions, edit,
    revisionConflict, confirmRevisionReload, commits, commitStatus, help, pause: pauseSession, closeEditor, committing: () => commitView, showingDecision: () => dialog.open && Boolean(cancelAction)
  };
}
