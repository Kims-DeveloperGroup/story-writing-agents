"use strict";

function createStoryArchive({ request, button, report, chooseWorkspace, openWorkspace }) {
  const view = document.getElementById("archive-view");
  const rail = element("aside", undefined, "archive-rail");
  rail.setAttribute("aria-label", "보관된 세션");
  const pane = element("section", undefined, "archive-pane");
  pane.setAttribute("aria-labelledby", "archive-heading");
  view.append(rail, pane);

  const footer = element("footer", undefined, "archive-footer");
  footer.hidden = true;
  footer.append(
    element("span", "스키마 v2 (읽기 전용 원본)"),
    element("span", "원본 이벤트 ID 및 순번")
  );
  view.after(footer);

  const dialog = element("dialog");
  dialog.id = "archive-dialog";
  dialog.setAttribute("aria-labelledby", "archive-dialog-title");
  const title = element("h2");
  title.id = "archive-dialog-title";
  const description = element("p", undefined, "archive-dialog-description");
  const content = element("div", undefined, "archive-dialog-content");
  const error = element("p", undefined, "archive-dialog-error error");
  error.setAttribute("role", "alert");
  const actions = element("div", undefined, "archive-dialog-actions");
  dialog.append(title, description, content, error, actions);
  document.body.append(dialog);

  let state;
  let source;
  let sessions = [];
  let activeSession;
  let transcript;
  let filter = "";
  let includeArchived = false;
  let search;
  let matchLimit = 50;
  let loading = false;
  let busy = false;
  let version = 0;
  let cancelDialog;
  let draft;

  function element(tag, label, className) {
    const node = document.createElement(tag);
    if (label !== undefined) node.textContent = label;
    if (className) node.className = className;
    return node;
  }

  function invoke(run) {
    if (busy) return;
    const before = version;
    busy = true;
    showError("");
    return Promise.resolve().then(run).catch(problem => {
      if (version !== before) return;
      if (dialog.open) showError(problem.message);
      else report(problem.message);
    }).finally(() => { busy = false; });
  }

  function control(label, run, style) {
    return button(label, () => invoke(run), style);
  }

  function field(label, value, { type = "text", id, max } = {}) {
    const input = element("input", undefined, "archive-field");
    input.id = id;
    input.type = type;
    input.value = value;
    input.spellcheck = false;
    if (type === "number") {
      input.min = "1";
      if (max) input.max = String(max);
      input.step = "1";
    }
    return labeled(label, input);
  }

  function labeled(label, input) {
    const group = element("div", undefined, "archive-field-group");
    const caption = element("label", label, "eyebrow");
    caption.htmlFor = input.id;
    group.append(caption, input);
    return { group, input };
  }

  function selector(label, run) {
    const choice = control("", run, "selector");
    const text = element("span", label);
    text.title = label;
    const chevron = element("span", "⌄", "chevron");
    chevron.setAttribute("aria-hidden", "true");
    choice.append(text, chevron);
    return choice;
  }

  function showError(message) {
    error.textContent = message;
    error.hidden = !message;
  }

  function dismiss() {
    cancelDialog = undefined;
    if (dialog.open) dialog.close();
  }

  function showDialog({ name, heading, caption, fields, controls, cancel = dismiss, focus }) {
    dialog.dataset.view = name;
    title.textContent = heading;
    description.textContent = caption;
    description.hidden = !caption;
    content.replaceChildren(...fields);
    actions.replaceChildren(...controls.map(({ label, run, style, disabled, shortcut }) => {
      const choice = control(label, run, style);
      choice.disabled = Boolean(disabled);
      if (shortcut || run === cancel) choice.setAttribute("aria-keyshortcuts", shortcut || "Escape");
      return choice;
    }));
    cancelDialog = cancel;
    showError("");
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
    (focus || actions.firstElementChild)?.focus({ preventScroll: true });
  }

  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    if (cancelDialog) invoke(cancelDialog);
  });

  function close() {
    version++;
    source = undefined;
    state = undefined;
    draft = undefined;
    footer.hidden = true;
    dismiss();
  }

  async function loadArchive() {
    const before = version;
    try {
      const info = await request("archive-list");
      if (before !== version) return;
      sessions = info.sessions;
      activeSession = sessions[0]?.id;
    } catch (problem) {
      if (before === version) report(problem.message);
    } finally {
      if (before === version) {
        loading = false;
        render();
      }
    }
  }

  function update(current) {
    state = current;
    if (source === state.workspace.path) return;
    version++;
    source = state.workspace.path;
    footer.hidden = false;
    sessions = [];
    activeSession = undefined;
    transcript = undefined;
    filter = "";
    includeArchived = false;
    search = undefined;
    matchLimit = 50;
    draft = undefined;
    dismiss();
    loading = true;
    render();
    loadArchive();
  }

  function conversation(session, id) {
    return sessions.find(item => item.id === session)?.conversations.find(item => item.id === id);
  }

  function selectSession(id) {
    activeSession = id;
    transcript = undefined;
    search = undefined;
    render();
  }

  function restoreFocus(query) {
    view.querySelector(query)?.focus({ preventScroll: true });
  }

  function renderRail() {
    const path = element("p", source, "path");
    const navigation = element("nav", undefined, "archive-session-list");
    navigation.setAttribute("aria-label", "세션");
    for (const item of sessions) {
      const choice = control(item.id, () => {
        selectSession(item.id);
        restoreFocus('[aria-current="true"]');
      });
      if (item.id === activeSession) choice.setAttribute("aria-current", "true");
      navigation.append(choice);
    }
    const back = control("v3 워크스페이스로 돌아가기", () => {
      const target = state.workspace.returnPath;
      return target ? openWorkspace(target) : chooseWorkspace();
    }, "archive-back-workspace");
    rail.replaceChildren(
      element("p", "보관된 워크스페이스", "eyebrow"),
      path,
      element("p", "세션", "eyebrow archive-session-label"),
      navigation,
      back
    );
  }

  function render() {
    renderRail();
    const heading = element("h2", transcript ? "대화 기록" : "보관된 대화");
    heading.id = "archive-heading";
    const readOnly = element("span", "읽기 전용", "archive-read-only");
    const header = element("div", undefined, "archive-heading");
    const utilities = element("div", undefined, "archive-utilities");

    const exportButton = control("내보내기…", () => showExport(), "archive-export");
    const copyButton = control("Markdown 복사…", beginCopy, "quiet archive-copy");
    exportButton.disabled = loading;
    copyButton.disabled = loading;
    utilities.append(exportButton, copyButton);
    header.append(heading, readOnly, utilities);

    const summary = transcript ? element(
      "p", `${transcript.session} › ${transcript.id}: ${transcript.subject}`, "archive-description path"
    ) : element(
      "p", "세션, 대화 또는 검색어로 v2 원본 기록을 찾아보세요.", "archive-description"
    );
    pane.classList.toggle("archive-transcript", Boolean(transcript));
    pane.replaceChildren(header, summary);
    if (transcript) renderTranscript();
    else renderConversations();
  }

  function renderConversations() {
    const filters = element("div", undefined, "archive-filters");
    const find = control("", () => showFind(false), "archive-find");
    find.append(element("span", search?.query || filter || "대화 찾기…"));
    const toggle = control("보관 항목 포함", () => {
      includeArchived = !includeArchived;
      render();
      restoreFocus(".archive-inclusion");
    }, "quiet archive-inclusion");
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", String(includeArchived));
    const track = element("span", undefined, "switch");
    track.setAttribute("aria-hidden", "true");
    toggle.append(track);
    filters.append(find, toggle, control("기록 검색", () => showFind(true)));
    pane.append(filters);

    const list = element("div", undefined, "archive-conversation-list");
    if (search) {
      const count = search.matches.length;
      const matches = element(
        "p", `“${search.query}” 검색 결과 ${count}건`,
        "archive-match-count"
      );
      matches.setAttribute("role", "status");
      list.append(matches);
      for (const hit of search.matches) {
        const subject = conversation(hit.session, hit.conversation)?.subject || hit.conversation;
        list.append(conversationCard(
          `${subject} (이벤트 #${hit.sequence})`,
          `${hit.session} › ${hit.conversation}: 저장된 이벤트에서 일치`,
          "검색 결과 읽기",
          () => readTranscript(hit.session, hit.conversation, "from", hit.sequence)
        ));
      }
    } else {
      const selected = sessions.find(item => item.id === activeSession);
      const needle = filter.toLowerCase();
      for (const item of selected?.conversations || []) {
        const archived = item.status === "archived";
        if (archived && !includeArchived) continue;
        const identity = `${activeSession} / ${item.id}`;
        const displayIdentity = `${activeSession} › ${item.id}`;
        if (needle && !`${identity} ${item.subject} ${item.status}`.toLowerCase().includes(needle)
          && !displayIdentity.toLowerCase().includes(needle)
          && !`${activeSession}/${item.id}`.toLowerCase().includes(needle)) continue;
        const duplicate = sessions.some(session => session.id !== activeSession
          && session.conversations.some(other => other.id === item.id));
        const count = item.event_count;
        const detail = archived ? "보관됨" : duplicate && selected !== sessions[0]
          ? "다른 세션에 중복 ID 있음" : `이벤트 ${count}개`;
        list.append(conversationCard(
          item.subject || item.id,
          `${displayIdentity}: ${detail}`,
          "대화 기록 열기",
          () => readTranscript(activeSession, item.id)
        ));
      }
      if (!list.childElementCount) {
        list.append(element("p", loading ? "보관된 대화 불러오는 중…" : "조건에 맞는 보관 대화가 없습니다."));
      }
    }
    pane.append(list);
    if (includeArchived && !search) {
      pane.append(element("p", "이 목록에 보관된 대화가 표시됩니다.", "archive-list-note"));
    }
  }

  function conversationCard(heading, details, label, run) {
    const card = element("article", undefined, "archive-conversation");
    const description = element("div");
    description.append(element("h3", heading), element("p", details));
    card.append(description, control(label, run));
    return card;
  }

  async function readTranscript(session, id, mode = "all", value = null, range) {
    const before = version;
    const { events } = await request("archive-read", { session, conversation: id, mode, value });
    if (version !== before) return;
    const selected = conversation(session, id);
    activeSession = session;
    transcript = {
      session, id, status: selected?.status, subject: selected?.subject || id, mode, value, events,
      count: range?.count ?? (mode === "last" ? value : 1),
      start: range?.start ?? (mode === "from" ? value : events[0]?.sequence ?? 1)
    };
    dismiss();
    render();
    restoreFocus(".archive-range-control");
  }

  function renderTranscript() {
    const { mode, value, events, status } = transcript;
    const ranges = element("div", undefined, "archive-range-controls");
    const range = selector({
      all: "모든 기록", from: "순번부터 시작", last: "마지막 N개 이벤트"
    }[mode], showRange);
    range.classList.add("archive-range-control");
    ranges.append(range, control("대화로 돌아가기", backToConversations));
    const list = element("div", undefined, "archive-event-list");
    for (const event of events) list.append(eventCard(event, status));
    if (!events.length) list.append(element("p", "이 대화 범위에 보관된 기록이 없습니다."));
    pane.append(ranges, list);
    if (mode !== "all") {
      const count = `이벤트 ${events.length}개`;
      let text = `순번 ${value}부터 ${count}개를 표시합니다.`;
      if (mode === "last") text = events.length === 1
        ? "대화의 마지막 이벤트를 표시합니다." : `대화의 마지막 ${count}개를 표시합니다.`;
      pane.append(element("p", text, "archive-transcript-note"));
    }
  }

  function eventCard(event, status) {
    const card = element("article", undefined, "archive-event");
    const details = element("div");
    const sender = {
      user: "사용자", lead: "총괄", specialist: "전문가", runtime: "런타임", artifact: "자료", git: "Git",
      lead_orchestrator: "총괄", plot_architect: "플롯 및 구성 설계",
      character_custodian: "인물 및 세계관 관리", execution_specialist: "문체 및 표현 전문가"
    }[event.sender.agent || event.sender.kind] || event.sender.agent || event.sender.kind;
    const kind = {
      lead_task_decision: "총괄 작업 결정", lead_task_transition: "총괄 작업 전환",
      lead_material_capture: "총괄 자료 수집", lead_discussion: "총괄 논의",
      lead_public_response: "총괄 공개 응답", lead_exploration_request: "총괄 탐색 요청",
      lead_exploration_result: "총괄 탐색 결과", exploration_adoption: "탐색 채택",
      editorial_record: "편집 기록", premise_decision: "전제 결정", premise_selection: "전제 선택",
      premise_fresh_work_admission: "전제로 새 작업 수락", message: "메시지",
      assignment_dispatch: "작업 배정", specialist_reply: "전문가 답변",
      lead_synthesis: "총괄 취합", step_state: "단계 상태", confirmation: "확인",
      execution_result: "실행 결과", interruption: "중단", terminal_outcome: "최종 결과",
      provider_call_accounting: "제공자 호출 기록", lead_group_trace: "총괄 그룹 기록",
      lead_outcome_failure: "총괄 작업 실패", artifact_review_candidate: "자료 검토 후보",
      artifact_review_synthesis: "자료 검토 취합", artifact_reviewed_proposal: "검토된 자료 제안",
      artifact_proposal_state: "자료 제안 상태", artifact_review_failure: "자료 검토 실패",
      artifact_application_request: "자료 적용 요청", artifact_application_decision: "자료 적용 결정",
      artifact_application_result: "자료 적용 결과", synchronization: "동기화",
      story_commit_request: "Story 커밋 요청", story_commit_decision: "Story 커밋 결정",
      story_commit_result: "Story 커밋 결과", artifact_objective: "자료 목표",
      lead_recommendation_request: "총괄 추천 요청", lead_recommendation_decision: "총괄 추천 결정",
      lead_recommendation_started: "총괄 추천 시작", lead_recommendation_result: "총괄 추천 결과"
    }[event.kind] || event.kind;
    const label = event.requires_inspection ? "검사 필요" : status === "archived" ? "보관됨" : "기록됨";
    details.append(
      element("h3", `${sender}: ${kind}`),
      element("p", `원본 이벤트 ID ${event.event_id}: ${label}`, "archive-event-meta")
    );
    for (const field of event.fields) {
      const line = element("p", field.text, "archive-event-field");
      line.title = field.key;
      details.append(line);
    }
    card.append(element("span", `#${event.sequence}`, "path"), details);
    return card;
  }

  function backToConversations() {
    transcript = undefined;
    dismiss();
    render();
    restoreFocus(".archive-find");
  }

  function positiveInteger(input, label, max = Number.MAX_SAFE_INTEGER) {
    const number = Number(input.value);
    if (!/^[0-9]+$/.test(input.value) || !Number.isSafeInteger(number) || number < 1 || number > max) {
      throw new Error(`${label}은(는) 1부터 ${max} 사이의 정수여야 합니다.`);
    }
    return number;
  }

  function showFind(records) {
    const keyword = field("검색", search?.query || filter, { id: "archive-keyword" });
    const max = field("최대 검색 결과 수", matchLimit, {
      id: "archive-max-matches", type: "number", max: 200
    });
    const hint = element("span", "1–200개 입력", "archive-limit-hint");
    hint.id = "archive-limit-hint";
    max.input.setAttribute("aria-describedby", hint.id);
    max.group.append(hint);
    async function submitSearch() {
      const query = keyword.input.value.trim();
      if (!query) throw new Error("저장된 기록을 검색할 단어나 구문을 입력하세요.");
      const limit = positiveInteger(max.input, "최대 검색 결과 수", 200);
      const before = version;
      const { matches } = await request("archive-search", { query, limit });
      if (version !== before) return;
      matchLimit = limit;
      search = { query, matches };
      dismiss();
      render();
      restoreFocus(".archive-find");
    }
    function submitFind() {
      filter = keyword.input.value.trim();
      search = undefined;
      dismiss();
      render();
      restoreFocus(".archive-find");
    }
    keyword.input.addEventListener("keydown", event => {
      if (event.key !== "Enter" || event.isComposing || event.keyCode === 229 || event.repeat) return;
      event.preventDefault();
      invoke(records ? submitSearch : submitFind);
    });
    showDialog({
      name: "find",
      heading: "v2 보관함에서 찾기",
      caption: "대화 제목 또는 원본 기록 필드에서 검색하세요.",
      fields: [keyword.group, max.group],
      controls: [
        { label: "취소", run: dismiss },
        { label: "대화 찾기", run: submitFind },
        { label: "기록 검색", run: submitSearch, style: "primary" }
      ],
      focus: keyword.input
    });
  }

  function showRange() {
    const { session, id, count, start } = transcript;
    const chooseConversation = selector(`${session} › ${id}`, backToConversations);
    const last = field("개수", count, { id: "archive-count", type: "number" });
    const from = field("시작 순번", start, { id: "archive-start", type: "number" });
    const columns = element("div", undefined, "archive-range-fields");
    columns.append(last.group, from.group);
    const retain = (input, previous) => input.validity.valid && Number.isSafeInteger(input.valueAsNumber)
      ? input.valueAsNumber : previous;
    const all = () => readTranscript(session, id, "all", null, {
      count: retain(last.input, count), start: retain(from.input, start)
    });
    const selectLast = () => {
      const n = positiveInteger(last.input, "개수");
      return readTranscript(session, id, "last", n, { count: n, start: retain(from.input, start) });
    };
    const selectFrom = () => {
      const seq = positiveInteger(from.input, "시작 순번");
      return readTranscript(session, id, "from", seq, { count: retain(last.input, count), start: seq });
    };
    showDialog({
      name: "range",
      heading: "대화 범위",
      caption: "v2 원본 이벤트 순번을 사용하세요.",
      fields: [chooseConversation, columns],
      controls: [
        { label: "모든 기록", run: all },
        { label: count === 1 ? "마지막 이벤트 1개 표시" : `마지막 이벤트 ${count}개 표시`, run: selectLast },
        { label: `순번 ${start}부터 읽기`, run: selectFrom, style: "primary" }
      ]
    });
    last.input.addEventListener("input", () => {
      const value = last.input.value;
      actions.children[1].textContent = value === "1" ? "마지막 이벤트 1개 표시" :
        value ? `마지막 이벤트 ${value}개 표시` : "마지막 N개 이벤트 표시";
    });
    from.input.addEventListener("input", () => {
      actions.children[2].textContent = from.input.value ? `순번 ${from.input.value}부터 읽기` : "순번부터 읽기";
    });
  }

  function showExport(destination) {
    const choose = control(destination || "새 내보내기 파일 선택…", async () => {
      const before = version;
      const result = await request("choose-export", { path: destination || source + ".jsonl" });
      if (version === before && result?.path) showExport(result.path);
    }, "archive-export-path");
    choose.id = "archive-export-destination";
    const file = labeled("대상 파일", choose);
    showDialog({
      name: "export",
      heading: "v2 보관함 내보내기",
      caption: "원본 워크스페이스 외부의 기존 폴더에서 새 파일을 선택하세요.",
      fields: [file.group, element("p", "내보낸 바이트는 보관함 원본 데이터를 보존합니다.", "archive-guidance")],
      controls: [
        { label: "취소", run: dismiss },
        { label: "보관함 내보내기", disabled: !destination, style: "primary", run: async () => {
          const before = version;
          const receipt = await request("archive-export", { destination });
          if (version === before) exportReceipt(receipt);
        } }
      ]
    });
  }

  function successBox(heading, message) {
    const summary = element("div", undefined, "archive-success");
    summary.append(element("strong", heading), element("p", message));
    return summary;
  }

  function exportReceipt(receipt) {
    showDialog({
      name: "exported",
      heading: "보관함 내보내기 완료",
      caption: receipt.path,
      fields: [
        successBox("내보내기 완료", "내보내기 확인 내역에 전체 SHA-256이 포함됩니다."),
        element("p", `SHA-256 ${receipt.sha256}`, "path archive-digest")
      ],
      controls: [{ label: "닫기", run: dismiss }]
    });
  }

  function documentName(path) {
    return path.replace(/^manuscript\//, "").replace(/\.md$/, "").split("/").map(segment => {
      const text = segment.replaceAll("_", " ").replaceAll("-", " ");
      return text.charAt(0).toUpperCase() + text.slice(1);
    }).join(" › ");
  }

  async function beginCopy() {
    const before = version;
    const { paths } = await request("archive-copy-sources");
    if (version !== before) return;
    const initial = paths.find(path => path.startsWith("manuscript/")) || paths[0];
    draft = { paths, source: initial, destination: initial || "", workspace: undefined, session: undefined };
    copyForm();
    if (state.workspace.returnPath) {
      try {
        await setCopyWorkspace(state.workspace.returnPath);
      } catch (problem) {
        if (version === before) showError(problem.message);
      }
    }
  }

  async function setCopyWorkspace(path) {
    const pending = draft;
    const workspace = await request("archive-copy-sessions", { path });
    if (draft !== pending) return;
    draft.workspace = workspace;
    draft.session = workspace.sessions.find(session => session.ready)?.name;
    copyForm();
  }

  async function cancelCopy() {
    await request("archive-copy-cancel");
    draft = undefined;
    dismiss();
  }

  function copyForm() {
    const path = field("대상 Markdown 경로", draft.destination, { id: "archive-copy-target" });
    const sourceChoice = selector(draft.source ? documentName(draft.source) : "저장된 Markdown 선택", pickSource);
    sourceChoice.id = "archive-copy-source";
    const workspaceChoice = selector(draft.workspace?.name || "v3 워크스페이스 선택", pickWorkspace);
    workspaceChoice.id = "archive-copy-workspace";
    const sessionChoice = selector(draft.session || "집필 세션 선택", pickSession);
    sessionChoice.id = "archive-copy-session";
    sessionChoice.disabled = !draft.workspace;
    const columns = element("div", undefined, "archive-copy-fields");
    columns.append(labeled("v3 워크스페이스", workspaceChoice).group, labeled("대상 세션", sessionChoice).group);
    const selectable = Boolean(draft.source && draft.workspace && draft.session);
    showDialog({
      name: "copy",
      heading: "저장된 Markdown을 v3로 복사",
      caption: "Story에서 선택한 저장 텍스트를 지정한 대상으로 복사합니다.",
      fields: [
        labeled("v2 원본 문서", sourceChoice).group,
        columns,
        path.group,
        element("p", "새 원고 또는 비어 있는 핵심 문서를 사용하세요.", "archive-guidance")
      ],
      controls: [
        { label: "취소", run: cancelCopy },
        { label: "복사 검토", run: reviewCopy, style: "primary", disabled: !selectable || !draft.destination.trim() }
      ],
      cancel: cancelCopy
    });
    path.input.addEventListener("input", () => {
      draft.destination = path.input.value;
      actions.lastElementChild.disabled = !selectable || !draft.destination.trim();
    });
  }

  function copyPicker(heading, choices) {
    const list = element("div", undefined, "archive-picker-list");
    for (const item of choices) {
      const choice = control(item.label, item.run, item.selected ? "archive-selected" : "quiet");
      if (item.selected) choice.setAttribute("aria-current", "true");
      choice.disabled = Boolean(item.disabled);
      if (item.path) choice.title = item.path;
      list.append(choice);
    }
    if (!choices.length) list.append(element("p", "선택 가능한 항목이 없습니다."));
    showDialog({
      name: "copy-picker",
      heading,
      caption: "복사할 대상 또는 원본을 선택하세요.",
      fields: [list],
      controls: [{ label: "취소", run: copyForm }],
      cancel: copyForm
    });
  }

  function pickSource() {
    copyPicker("저장된 v2 Markdown 선택", draft.paths.map(path => ({
      label: documentName(path), path, selected: path === draft.source,
      run: () => {
        if (!draft.destination || draft.destination === draft.source) draft.destination = path;
        draft.source = path;
        copyForm();
      }
    })));
  }

  function pickWorkspace() {
    const known = new Map(
      (state.workspace.locations || []).filter(entry => entry.kind === "writing").map(entry => [entry.path, entry])
    );
    if (draft.workspace && !known.has(draft.workspace.path)) known.set(draft.workspace.path, draft.workspace);
    const choices = [...known.values()].map(workspace => ({
      label: workspace.name, path: workspace.path, selected: workspace.path === draft.workspace?.path,
      run: () => setCopyWorkspace(workspace.path)
    }));
    choices.push({
      label: "다른 폴더 선택…",
      run: async () => {
        const result = await request("choose-folder", { path: draft.workspace?.path || state.workspace.returnPath || source });
        if (result?.path) await setCopyWorkspace(result.path);
      }
    });
    copyPicker("v3 워크스페이스 선택", choices);
  }

  function pickSession() {
    copyPicker("v3 집필 세션 선택", draft.workspace.sessions.map(session => ({
      label: session.name, selected: session.name === draft.session, disabled: !session.ready,
      run: () => { draft.session = session.name; copyForm(); }
    })));
  }

  async function reviewCopy() {
    const pending = draft;
    const preview = await request("archive-copy-preview", {
      source: pending.source, workspace: pending.workspace.path, session: pending.session,
      destination: pending.destination.trim()
    });
    if (draft !== pending) return;
    const paths = element("div", undefined, "archive-copy-paths path");
    paths.append(
      element("p", `V2 원본: ${preview.source}`),
      element("p", `V3 대상: ${preview.target}`)
    );
    const back = async () => {
      await request("archive-copy-cancel");
      if (draft === pending) copyForm();
    };
    showDialog({
      name: "copy-check",
      heading: "Markdown 복사 확인",
      caption: preview.destination.startsWith("manuscript/")
        ? "대상은 아직 없는 v3 원고로 저장할 수 있습니다."
        : "대상은 비어 있는 v3 핵심 문서로 저장할 수 있습니다.",
      fields: [paths, element("p", `대상 세션: ${preview.session}`, "archive-guidance")],
      controls: [
        { label: "뒤로", run: back },
        { label: "v3로 복사 확인", style: "primary", shortcut: "F9", run: async () => {
          const result = await request("archive-copy-confirm", { token: preview.token });
          if (draft === pending) receiveCopy(result, preview);
        } }
      ],
      cancel: back
    });
  }

  function receiveCopy(result, preview) {
    if (result.status === "command_pending") {
      waitForCopy(result, preview, draft);
    } else if (result.status === "completed") {
      draft = undefined;
      copyReceipt(result);
    } else if (result.status === "warning" || result.status === "awaiting_decision") {
      copyWarning(result, preview);
    } else if (result.status === "canceled" || result.status === "cancelled") {
      copyForm();
      if (result.cleanup_warning) showError(result.cleanup_warning);
    } else {
      throw new Error([result.message || "Story에서 보관함 복사본을 저장할 수 없습니다.",
        result.cleanup_warning].filter(Boolean).join(" "));
    }
  }

  function waitForCopy(initial, preview, owner) {
    const operationId = initial.operation_id;
    let state = initial;
    let visible = "";
    let cancelling = false;

    async function cancel() {
      if (cancelling) return;
      cancelling = true;
      try {
        await request("archive-copy-interrupt", { operation_id: operationId });
      } catch (problem) {
        cancelling = false;
        throw problem;
      }
    }

    function display(status) {
      let caption = "이 복사 요청의 경고를 확인하고 있습니다.";
      const fields = [];
      const controls = [{ label: "취소", run: cancel }];
      let focus;
      if (cancelling) caption = "요청을 안전하게 중단하고 있습니다.";
      else if (status === "required") {
        caption = "이 요청을 계속하려면 Google 로그인이 필요합니다.";
        controls.push({ label: "Google 로그인", style: "primary", run: () =>
          request("archive-copy-sign-in", { operation_id: operationId }) });
      } else if (status === "signing_in") {
        caption = "Google 로그인을 진행하고 있습니다. 브라우저의 안내를 확인하세요.";
      } else if (status === "code_required") {
        caption = "Google에서 발급한 인증 코드를 입력하세요.";
        const code = field("인증 코드", "", { type: "password", id: "archive-auth-code" });
        code.input.autocomplete = "off";
        code.input.maxLength = 2048;
        fields.push(code.group);
        focus = code.input;
        const submitCode = () => {
          const value = code.input.value.trim();
          code.input.value = "";
          return request("archive-copy-sign-in-code", { operation_id: operationId, code: value });
        };
        code.input.addEventListener("keydown", event => {
          if (event.key === "Enter") { event.preventDefault(); invoke(submitCode); }
        });
        controls.push({ label: "코드 확인", style: "primary", run: submitCode });
      } else if (status === "authenticated") {
        caption = "Google 로그인을 완료했습니다. 원래 요청을 확인하고 있습니다.";
      }
      showDialog({ name: "copy-authentication", heading: "파일 요청", caption, fields, controls, cancel, focus });
    }

    async function poll() {
      try {
        if (draft !== owner || !dialog.open || dialog.dataset.view !== "copy-authentication") {
          await cancel();
        }
        state = await request("archive-copy-poll", { operation_id: operationId });
        if (state.state !== "running") {
          if (draft === owner) receiveCopy(state.result, preview);
          return;
        }
        const status = cancelling ? "cancelling" : state.authentication?.status || "running";
        if (draft === owner && status !== visible) {
          visible = status;
          display(status);
        }
        setTimeout(poll, 150);
      } catch (problem) {
        if (draft === owner) {
          try { await request("archive-copy-cancel"); } catch (_) { /* attachment may already have closed */ }
          copyForm();
          showError(problem.message);
        }
      }
    }

    visible = initial.authentication?.status || "running";
    display(visible);
    setTimeout(poll, 150);
  }

  function copyWarning(result, preview) {
    const list = element("div", undefined, "archive-copy-warnings");
    for (const warning of result.warnings) {
      const card = element("div", undefined, "archive-copy-warning");
      const reason = writingWarningLabel(warning.code);
      const location = warning.line == null ? warning.path : `${warning.path}:${warning.line}`;
      card.append(
        element("strong", [reason, writingWarningHeading(warning.heading)].filter(Boolean).join(", ")),
        element("p", [location, warning.related_path].filter(Boolean).join(", "), "path")
      );
      list.append(card);
    }
    if (result.advisory_text) list.append(element("p", result.advisory_text));
    const decide = async choice => {
      const pending = draft;
      try {
        const response = await request("archive-copy-decide", { token: result.token, choice });
        if (draft === pending) receiveCopy(response, preview);
      } catch (problem) {
        if (draft !== pending) return;
        await request("archive-copy-cancel");
        if (draft === pending) {
          copyForm();
          showError(problem.message);
        }
      }
    };
    showDialog({
      name: "copy-warning",
      heading: "이 경고 확인",
      caption: `한 번 무시하면 ${preview.target}로의 복사를 계속합니다.`,
      fields: [list],
      controls: [
        { label: "취소", run: () => decide("cancel") },
        { label: "한 번 무시", style: "primary", run: () => decide("ignore") }
      ],
      cancel: () => decide("cancel")
    });
  }

  function copyReceipt(receipt) {
    showDialog({
      name: "copied",
      heading: "Markdown을 v3로 복사함",
      caption: "보관함은 원래 위치에서 계속 사용할 수 있습니다.",
      fields: [successBox(`저장한 세션: ${receipt.session}`, receipt.destination),
        ...(receipt.cleanup_warning ? [element("p", receipt.cleanup_warning, "archive-guidance")] : [])],
      controls: [
        { label: "보관함으로 돌아가기", run: dismiss },
        { label: "v3 워크스페이스 열기", style: "primary", run: async () => {
          await openWorkspace(receipt.workspace);
          dismiss();
        } }
      ]
    });
  }

  return { update, close };
}
