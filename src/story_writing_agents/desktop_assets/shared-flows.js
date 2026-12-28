"use strict";

function writingProgressLabel(activity) {
  return {
    "Reasoning observed": "추론 확인됨",
    "Response received": "응답 수신됨",
    "Source read": "원본 읽기 완료",
    "Source delivered": "원본 전달됨"
  }[activity] || activity;
}

function writingStatusLabel(status) {
  return {
    absent: "없음", provisioning: "준비 중", ready: "준비됨",
    outcome_unknown: "결과 불명", recovery_required: "복구 필요",
    completed: "완료", needs_input: "입력 필요", awaiting_decision: "결정 대기",
    cancelled: "취소됨", stale: "유효하지 않음", failed: "실패",
    cancel: "취소", ignore: "한 번 무시", detach: "연결 해제",
    blocked: "차단됨", followup_started: "후속 요청 시작됨", reused: "재사용됨",
    local_completed: "로컬 완료됨", detached: "연결 해제됨",
    waiting: "대기 중", sending: "전송 중", in_progress: "진행 중",
    open: "미완료", closed: "닫힘", archived: "보관됨", unavailable: "사용 불가", interrupted: "중단됨", paused: "일시 중지됨", submitted: "제출됨", unsent: "미전송", reserved: "준비 중"
  }[status] || (status ? "상태: " + status : "상태 알 수 없음");
}

function writingWarningLabel(code) {
  return {
    missing_document: "문서 누락",
    missing_section: "항목 누락",
    empty_section: "빈 항목",
    missing_evidence: "근거 누락",
    broken_reference: "참조 깨짐"
  }[code] || "알 수 없는 경고";
}

// Readiness produces canonical English criterion names, not user headings.
function writingWarningHeading(heading) {
  return {
    "Plot Progression": "줄거리 전개", "Conflict": "갈등", "Ending": "결말",
    "Required Setup": "필수 설정", "All Units": "전체 구성", "Transitions": "전환",
    "Late Progression": "후반부 전개", "Roles": "역할", "Relationships": "관계",
    "Motivation": "동기", "Character Settings": "인물 설정", "Character Change": "인물 변화",
    "Point Of View": "시점", "Tone": "어조", "Expression": "표현", "Narration": "서술",
    "Exceptions": "예외", "Evidence": "근거"
  }[heading] || heading;
}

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
  label.textContent = omitted ? "추론 요약 · …" : "추론 요약";
  copy.scrollTop = copy.scrollHeight;
}

function responseMetadataFooter(metadata) {
  const field = name => typeof metadata?.[name] === "string" && metadata[name] ? metadata[name] : "미확인";
  const footer = document.createElement("div");
  footer.className = "response-metadata";
  footer.setAttribute("role", "group");
  footer.setAttribute("aria-label", "응답 실행 정보");
  const configuration = document.createElement("span");
  configuration.textContent = field("model") + "/" + field("effort");
  const elapsed = document.createElement("span");
  elapsed.textContent = field("elapsed");
  footer.append(configuration, document.createTextNode("  "), elapsed);
  return footer;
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
    input.placeholder = "사용자 지정 언어 코드";
    input.setAttribute("aria-label", "사용자 지정 언어 코드");
    label.append(input);
    const cancel = () => openSettings("language");
    const apply = async value => {
      await request("language", { value });
      cancel();
    };
    const options = [["기본값 사용", () => apply("default")], ["한국어 (ko)", () => apply("ko")]];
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
      heading: "답변 언어",
      intro: "기본값을 선택하거나 지원되는 언어 코드를 입력하세요.",
      contents: [choices(options, selected), label],
      buttons: [["취소", cancel, "", "Escape"], ["입력한 언어 코드 사용", applyInput, "primary", "F9"]],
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
      heading: "도움말 및 작업",
      intro: "버튼 옆에 표시된 키를 눌러 실행하세요. 숫자나 문자를 누르기 전 Tab으로 입력란에서 벗어나세요.",
      contents: [choices([
        ["집필 및 편집기", () => { close(); writingHelp(help); }],
        ["설정 및 Codex", () => openSettings()],
        ["읽기 전용 v2 보관함", go("archive")]
      ])],
      buttons: [["뒤로", close, "", "Escape"]]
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
    const refreshButton = ["상태 새로고침", refresh, "", "F8"];
    const closeButton = ["닫기", closeSignIn, "", "Escape"];
    if (status.status === "signing_in") {
      const cancel = () => readStatus("auth-cancel", { token: status.pending });
      const next = document.createElement("p");
      next.textContent = "로그인한 후 Story로 돌아와 상태를 새로고침하세요.";
      show({
        view: "auth-pending",
        heading: "Codex에서 계속",
        intro: "로그인을 선택하면 Codex 인증 절차를 엽니다.",
        contents: [next],
        buttons: [["취소", cancel, "", "Escape"], ["상태 새로고침", refresh, "primary", "F8"]],
        cancel
      });
      return;
    }
    if (status.status === "authenticated") {
      show({
        view: "auth-connected",
        heading: "Codex 연결됨",
        intro: "Story에서 Codex 로그인 상태를 확인했습니다.",
        contents: [details("로그인됨", "Codex 에이전트를 사용할 수 있습니다.", "success")],
        buttons: [["설정", () => openSettings(authFromSettings ? "auth" : undefined)], ["집필로 돌아가기", close, "primary", "Escape"]]
      });
      return;
    }
    const missing = status.status === "unavailable";
    function unavailable() {
      const cancel = () => renderSignIn(status, true);
      show({
        view: "auth-unavailable",
        heading: missing ? "Codex를 사용할 수 없습니다" : "Codex를 사용할 수 없는 경우",
        intro: missing ? "Story에서 네이티브 Codex CLI를 찾지 못했습니다." : "Story에서 네이티브 Codex CLI를 찾았습니다.",
        contents: [details("에이전트 사용 불가", "질문 또는 검토를 사용하려면 Codex CLI를 설치하세요.", "danger")],
        buttons: [["뒤로", cancel, "", "Escape"], ["집필 계속", close, "primary"]],
        cancel
      });
    }
    if (missing && !showSummary) return unavailable();
    const signedOut = status.status === "unauthenticated";
    const buttons = [closeButton];
    if (missing || signedOut) buttons.push(["Codex 사용 불가", unavailable, "quiet"]);
    buttons.push(refreshButton);
    if (signedOut) buttons.push(["Codex 로그인", () => readStatus("auth-start"), "primary", "F9"]);
    show({
      view: "auth",
      heading: "Codex 로그인 상태",
      intro: "로컬 편집, 저장 및 Git 작업을 계속 사용할 수 있습니다.",
      contents: [details(
        signedOut ? "로그인 필요" : "상태를 확인할 수 없음",
        signedOut ? "질문, 검토 및 총괄의 경고 설명을 사용하려면 로그인하세요." : "상태를 새로고침하여 네이티브 Codex CLI를 다시 확인하세요.",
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
      heading: "Codex 로그인 상태",
      intro: "네이티브 Codex CLI를 확인 중입니다.",
      buttons: [["닫기", closeSignIn, "", "Escape"]],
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
    const label = !override && effective ? "기본값 (" + effective + ")" : "기본값";
    const options = [{ value: "", label }, ...choices];
    if (override && !choices.some(choice => choice.value === override)) {
      options.push({ value: override, label: override + " · 지원 여부 미확인", disabled: true });
    }
    setOptions(control, options, override || "");
  }

  function render() {
    const agents = snapshot?.agents || [];
    const profile = agents.find(item => item.agent === selected) || agents[0];
    selected = profile?.agent || selected;
    const hasWorkspace = typeof workspace === "string";
    setOptions(agent, agents.length ? agents.map(item => ({ value: item.agent, label: item.label })) :
      [{ value: "", label: "에이전트 선택" }], profile?.agent || "");
    agent.disabled = !hasWorkspace || Boolean(error && !profile);

    const codex = profile?.provider === "codex";
    setChoices(fields.provider, [
      { value: "codex", label: "Codex" },
      { value: "antigravity", label: "AGY · 지원하지 않음", disabled: true }
    ], profile?.providerOverride, profile && (codex ? "Codex" : "AGY · 지원하지 않음"));
    fields.provider.disabled = pending || !profile;

    const models = snapshot?.models || [];
    const model = models.find(item => item.identity === profile?.model);
    setChoices(fields.model, models.map(item => ({ value: item.identity, label: item.label })),
      profile?.modelOverride, model?.label || profile?.model);
    fields.model.disabled = pending || !codex || (!models.length && !profile?.modelOverride);

    const efforts = model?.efforts || [];
    setChoices(fields.effort, efforts.map(item => ({ value: item.identity, label: item.label })),
      profile?.effortOverride, profile?.effort);
    fields.effort.disabled = pending || !codex || (!efforts.length && !profile?.effortOverride);

    const warnings = [error, snapshot?.refreshWarning, snapshot?.cleanupWarning].filter(Boolean).join(" ");
    const message = warnings || (
      !hasWorkspace ? "에이전트 설정을 변경하려면 v3 집필 워크스페이스를 여세요." :
      profile && !codex ? "모델과 추론 수준을 선택하려면 Codex를 선택하세요." :
      !snapshot || snapshot.catalogState === "loading" ? "Codex 모델 불러오는 중…" :
      snapshot.catalogState !== "ready" ? "Codex 모델 목록을 사용할 수 없습니다." :
      !model ? "목록에서 모델을 선택하여 추론 수준을 확인하세요." :
      !efforts.length ? "이 모델에는 표시할 추론 수준이 없습니다." : ""
    );
    status.textContent = message;
    status.hidden = !message;
  }

  async function refresh(read, afterEdit = false, recheck = false) {
    if (!isCurrent(read)) return;
    try {
      const result = await request("advice-settings", recheck ? { recheck: true } : {});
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
    if (workspace !== null) refresh(read, false, true);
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
