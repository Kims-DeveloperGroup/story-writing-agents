"use strict";

// Advice and Outline select saved paths through the same accessible checkbox
// and range controls. Each caller owns staged choices and its focus lifecycle.
function savedReferenceCheckbox(makeOption, label, path, checked, change, description = "") {
  const row = makeOption(label, change);
  row.setAttribute("role", "checkbox");
  row.setAttribute("aria-checked", String(checked));
  row.title = path;
  if (description) {
    const title = document.createElement("strong");
    title.textContent = label;
    const details = document.createElement("span");
    details.textContent = description;
    row.replaceChildren(title, details);
  }
  return row;
}

function savedReferenceUsage(count) {
  return {
    summary: count ? count + "개의 저장 파일을 선택했습니다." : "추가 파일을 보내지 않습니다.",
    action: count ? "참고 자료 " + count + "개 사용" : "참고 자료 사용 안 함",
  };
}

function savedReferenceRangeFields(saved, range, node, field) {
  const start = node("input");
  const end = node("input");
  for (const input of [start, end]) {
    input.type = "number";
    input.min = "1";
    input.max = String(saved.lines);
    input.step = "1";
  }
  start.value = String(range?.start ?? 1);
  end.value = String(range?.end ?? saved.lines);
  const read = () => {
    const a = start.valueAsNumber, b = end.valueAsNumber;
    const outside = value => !Number.isInteger(value) || value < 1 || value > saved.lines;
    const startInvalid = outside(a), endInvalid = outside(b);
    if (startInvalid || endInvalid) {
      return { error: "줄 번호는 1부터 다음 값 사이의 정수로 선택하세요: " + saved.lines + ".", startInvalid, endInvalid };
    }
    if (b < a) return { error: "끝 줄은 시작 줄과 같거나 그 이후여야 합니다.", endInvalid: true };
    return { start: a, end: b };
  };
  return { start, end, fields: [field("시작 줄", start), field("끝 줄", end)], read };
}

function createAdvicePanel({ element, button, request, getDocument, openDocument, documentName,
  captureFocus, focusWriter, reveal, visible, updateControls, clearHistoryWarning, showProviderSignIn }) {
  const rail = element("editor-advice");
  const panel = element("advice-panel");
  const fields = element("advice-panel-fields");
  const actions = element("advice-panel-actions");
  const error = element("advice-panel-error");
  const scroll = panel.querySelector(".advice-panel-scroll");
  const panelWarning = element("advice-panel-history-warning");
  const readyWarning = element("advice-ready-history-warning");
  let operationWarnings = [];
  let warningConversationId = null;
  let warningRequestId = null;
  let warningResultCompleted = false;
  let moreReturn;
  let moreRequestKey;
  let moreAgent;
  let footerAgent;
  let footerRevision = 0;
  let attachment = 0;
  let revision = 0;
  let writerFocus;
  let panelFocus;
  let selected;
  let references;
  const composer = element("advice-composer");
  const providerLabel = element("editor-advice-provider");
  const providerNames = new Map([["codex", "Codex"], ["antigravity", "AGY"]]);
  const evidenceLabels = new Map([
    ["acp_same_turn", "같은 턴에서 도구 결과 확인"],
    ["model_delivery", "모델 입력 확인"],
  ]);
  const evidenceLabel = evidence => evidenceLabels.get(evidence) || "미확인";
  const evidenceStyle = evidence => evidenceLabels.has(evidence) ? "advice-evidence-confirmed" : "advice-evidence-unconfirmed";
  const requests = new Map();
  const decidingIds = new Set();
  const inProgress = item => ["sending", "waiting", "awaiting_decision"].includes(item.state);
  const keyFor = (path, agent, conversation) => conversation ? "conversation:" + conversation : JSON.stringify([path, agent]);
  const keyOf = item => keyFor(item.document_path, item.agent_id, item.conversation_id);
  const laneRequests = key => [...requests.values()].filter(item => keyOf(item) === key);
  const activeRequest = key => laneRequests(key).find(inProgress);
  let laneView;
  let pollTimer;
  let polling = false;
  let hydrated = false;
  let hydration;
  let provisional = 0;
  let readySignature;
  let updateSubmit;

  function node(tag, text, style) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (style) item.className = style;
    return item;
  }

  const eyebrow = text => node("p", text, "advice-caption");
  const note = text => node("p", text, "advice-note");
  const rangeLabel = range => range ? "줄 " + range.start + "–" + range.end : "전체 문서";
  const shortRevision = sha => sha?.slice(0, 7) || "사용 불가";
  const nameOf = path => coreDocuments.find(item => item[1] === path)?.[0] || documentName(path);
  function specialistLabel(id, fallback) {
    const labels = { execution_specialist: "문체 및 표현 전문가", plot_architect: "플롯 및 구성 설계", character_custodian: "인물 및 세계관 관리" };
    return labels[id] || fallback;
  }

  function detail(label, value, valueStyle) {
    const group = node("div", undefined, "advice-detail");
    group.append(node("span", label), node("strong", value, valueStyle));
    return group;
  }

  function control(label, run, key, style = "") {
    const item = button(label, () => {
      if (item.disabled || !item.isConnected) return;
      const owner = attachment;
      const shown = revision;
      Promise.resolve().then(run).catch(problem => {
        if (owner === attachment && shown === revision) message(problem.message);
      });
    }, style);
    if (key) item.setAttribute("aria-keyshortcuts", key);
    return item;
  }

  function option(label, run, key, pressed) {
    const row = control(label, run, key, "advice-option");
    if (pressed !== undefined) row.setAttribute("aria-pressed", String(pressed));
    return row;
  }

  function field(label, input) {
    const wrapper = node("label", undefined, "advice-field");
    wrapper.append(node("span", label), input);
    return wrapper;
  }

  function message(text) {
    error.textContent = text || "";
    error.hidden = !text;
  }

  function renderHistoryWarning(text) {
    readyWarning.textContent = operationWarnings.join(" ");
    readyWarning.hidden = !readyWarning.textContent;
    const resultView = ["advice-warning", "advice-error"].includes(rail.dataset.view);
    const current = text ?? (resultView ? operationWarnings.join(" ") : "");
    panelWarning.textContent = current;
    panelWarning.hidden = !current || rail.dataset.view?.startsWith("history-");
  }

  function showHistoryWarning(text) {
    operationWarnings = text ? [text] : [];
    warningConversationId = null;
    warningRequestId = null;
    warningResultCompleted = false;
    renderHistoryWarning();
  }

  function collectHistoryWarnings(result) {
    const warnings = result.history_warnings || result.historyWarnings || [];
    for (const warning of warnings) {
      const stage = { workflow_advice: "총괄 설명", ask: "질문", review: "검토" }[warning.activity];
      const text = stage ? stage + ": " + warning.message : warning.message;
      if (text && !operationWarnings.includes(text)) operationWarnings.push(text);
    }
    const fallback = result.history_warning || result.historyWarning;
    if (!warnings.length && fallback && !operationWarnings.includes(fallback)) operationWarnings.push(fallback);
    renderHistoryWarning();
  }

  function ready(restore = true) {
    laneView = undefined;
    updateProvider();
    composer.hidden = true;
    composer.replaceChildren();
    revision++;
    updateSubmit = undefined;
    panel.hidden = true;
    delete rail.dataset.view;
    renderHistoryWarning();
    fields.replaceChildren();
    actions.replaceChildren();
    panelFocus = undefined;
    if (restore) (writerFocus || focusWriter)();
    writerFocus = undefined;
  }

  function page({ view, title, items = [], back = ready, backLabel = "뒤로", primary, focus, skipFocus = false }) {
    laneView = undefined;
    composer.hidden = true;
    composer.replaceChildren();
    if (panel.hidden) {
      writerFocus = captureFocus() || writerFocus || focusWriter;
      reveal();
    }
    revision++;
    updateSubmit = undefined;
    rail.dataset.view = view;
    panel.hidden = false;
    element("advice-panel-title").textContent = title;
    fields.replaceChildren(...items);
    message("");
    const goBack = control(backLabel, back, "Escape");
    actions.replaceChildren(goBack);
    if (primary) {
      const [label, run, disabled] = primary;
      const commit = control(label, run, "F9", "primary");
      commit.disabled = Boolean(disabled);
      actions.append(commit);
    }
    scroll.scrollTop = 0;
    renderHistoryWarning();
    panelFocus = focus || fields.querySelector("button:not(:disabled), input, textarea") || goBack;
    if (!skipFocus && visible() && !document.querySelector("dialog:modal")) focusControl(panelFocus);
    return actions.lastElementChild;
  }

  function markField(control) {
    if (control.matches("input, textarea")) control.dataset.fieldFocus = "true";
  }

  function focusControl(control) {
    control.focus({ preventScroll: true });
    if (document.activeElement === control) markField(control);
  }

  panel.addEventListener("focusin", event => {
    panelFocus = event.target;
    markField(panelFocus);
  });
  panel.addEventListener("focusout", event => { delete event.target.dataset.fieldFocus; });

  function suspend() {
    if (panel.hidden) return;
    (writerFocus || focusWriter)();
  }

  function resume(restore) {
    if (panel.hidden) return false;
    if (restore) writerFocus = restore;
    if (panelFocus?.isConnected) focusControl(panelFocus);
    return true;
  }

  async function load(view, title, back, operation, draw) {
    page({ view, title, items: [note("불러오는 중…")], back });
    const shown = revision;
    try {
      const data = await operation();
      if (shown === revision) draw(data);
    } catch (problem) {
      if (shown === revision) message(problem.message);
    }
  }

  function refCount() {
    const n = references.size;
    return n ? n + "개의 저장된 참고 자료를 선택했습니다." : "선택한 참고 자료가 없습니다.";
  }

  function updateProvider(agent = laneView?.context.expert.id || selected?.id) {
    if (!providerLabel) return;
    const activeAgent = getDocument()?.path ? agent : undefined;
    if (footerAgent === activeAgent) return;
    footerAgent = activeAgent;
    const shown = ++footerRevision;
    providerLabel.textContent = "미확인";
    if (!activeAgent) return;
    request("advice-provider", { agent: activeAgent }).then(({ provider }) => {
      if (shown === footerRevision) providerLabel.textContent = providerNames.get(provider) || "미확인";
    }).catch(() => {});
  }

  function refreshProvider() {
    const current = footerAgent;
    footerAgent = undefined;
    updateProvider(current);
  }

  function updateReady() {
    updateProvider();
    element("editor-specialist").textContent = selected.label;
    element("editor-references").textContent = references.size ? refCount().replace(/\.$/, "") : "선택한 참고 자료 없음";
    const list = element("advice-history-results");
    const path = getDocument()?.path;
    const key = keyFor(path, selected.id, null);
    const records = laneRequests(key);
    const signature = JSON.stringify([key, records.map(item => [item.request_id, item.state])]);
    if (signature === readySignature) return;
    readySignature = signature;
    if (!records.length) {
      list.replaceChildren(note("아직 에이전트 응답이 없습니다."),
        note("질문은 저장된 참고 자료를 사용합니다. 검토는 선택한 저장 문서 또는 줄 범위를 사용합니다."));
      return;
    }
    const pending = activeRequest(key);
    list.replaceChildren(option(pending ? "요청으로 돌아가기: " + pendingLabel(pending) : "대화 열기",
      () => showLane({ key, path, expert: selected })));
  }

  function reset() {
    attachment++;
    clearTimeout(pollTimer);
    requests.clear();
    decidingIds.clear();
    polling = false;
    readySignature = undefined;
    selected = { id: "execution_specialist", label: "문체 및 표현 전문가" };
    references = new Set();
    moreReturn = moreRequestKey = moreAgent = footerAgent = undefined;
    footerRevision++;
    if (providerLabel) providerLabel.textContent = "미확인";
    showHistoryWarning("");
    ready(false);
    updateReady();
  }

  function hydrateRequests() {
    if (hydrated) return Promise.resolve();
    if (hydration) return hydration;
    const owner = attachment;
    hydration = request("editor-advice-list").then(result => {
      if (owner !== attachment) return;
      for (const item of result.requests || []) {
        if (!requests.has(item.request_id)) requests.set(item.request_id, item);
      }
      hydrated = true;
      updateReady();
      schedulePoll();
    }).finally(() => {
      if (owner === attachment) hydration = undefined;
    });
    return hydration;
  }

  function withRequests(run) {
    return (...args) => {
      if (hydrated) return run(...args);
      const owner = attachment;
      const path = getDocument()?.path;
      const shown = revision;
      return hydrateRequests().then(() => {
        if (owner === attachment && shown === revision && path === getDocument()?.path) return run(...args);
      }).catch(problem => {
        if (owner === attachment && shown === revision) message(problem.message);
      });
    };
  }

  function pickSpecialist(back = ready, current = selected, choose = expert => {
    selected = expert;
    updateProvider(expert.id);
    updateReady();
    const path = getDocument()?.path;
    const key = keyFor(path, selected.id, null);
    if (laneRequests(key).length) showLane({ key, path, expert: selected });
    else back();
  }) {
    const title = "전문가 선택";
    return load("specialist", title, back, () => request("editor-references"), inventory => {
      const specialists = inventory.specialists.map(expert => ({ ...expert, label: specialistLabel(expert.id, expert.label) })).sort((a, b) =>
        Number(b.id === "execution_specialist") - Number(a.id === "execution_specialist"));
      const items = specialists.map(expert => option(expert.label, () => choose(expert), undefined, current.id === expert.id));
      if (back === ready) items.unshift(note("각 질문이나 검토는 전문가 한 명에게 전달됩니다."));
      page({ view: "specialist", title, items, back });
    });
  }

  function pickReferences(back = ready) {
    return load("references", "참고 자료 선택", back, () => request("editor-references"), inventory => {
      const chosen = new Set([...references].filter(path => inventory.paths.includes(path)));
      const summary = note("");
      const rows = inventory.paths.map(path => {
        const row = savedReferenceCheckbox(option, nameOf(path), path, chosen.has(path), () => {
          if (chosen.has(path)) chosen.delete(path);
          else chosen.add(path);
          row.setAttribute("aria-checked", String(chosen.has(path)));
          refresh();
        });
        return row;
      });
      const apply = page({ view: "references", title: "참고 자료 선택",
        items: [eyebrow("저장된 문서"), ...rows, summary], back, primary: ["참고 자료 사용", () => {
          references = chosen;
          updateReady();
          back();
        }] });
      function refresh() {
        const usage = savedReferenceUsage(chosen.size);
        summary.textContent = usage.summary;
        apply.textContent = usage.action;
      }
      refresh();
    });
  }

  function ask(thread, retry, initialText = "") {
    const target = thread?.conversation;
    const expert = target ? { id: target.agent_id, label: specialistLabel(target.agent_id, target.specialist) } : selected;
    const path = getDocument()?.path;
    const key = keyFor(path, expert.id, target?.id);
    if (activeRequest(key) || (!thread && !retry && !initialText && laneRequests(key).length)) {
      return showLane({ key, path, expert, thread });
    }
    const back = retry ? () => pendingPage(thread) : target ? () => threadPage(thread) : ready;
    const input = node("textarea");
    input.rows = 3;
    input.placeholder = "무엇을 질문하시겠습니까?";
    input.value = retry?.question || initialText;
    const title = retry ? "후속 질문 다시 시도" : target ? "후속 질문 보내기" : "전문가에게 질문";
    const label = retry ? "다시 보내기" : target ? "계속" : "질문 보내기";
    function send(backTo) {
      if (!input.value.trim()) return;
      const data = { agent_id: expert.id, question: input.value, sources: [...references],
        mode: retry ? retry.mode : getDocument()?.mode ?? null };
      if (target) Object.assign(data, { conversation_id: target.id,
        retry_of_request_id: retry ? thread.pending?.request_id ?? null : null });
      return submit(target ? "editor-conversation-ask" : "editor-ask", data, {
        expert, path, key, thread, back: backTo
      });
    }
    function confirm() {
      const submitButton = page({ view: "conversation-confirm", title: "후속 질문 보내기",
        items: [eyebrow(expert.label), detail("질문", input.value),
          option("참고 자료 선택", () => pickReferences(confirm), "F6"), note(refCount())],
        back: display, backLabel: "취소", primary: ["보내기", () => send(confirm), Boolean(activeRequest(key))] });
      updateSubmit = () => { submitButton.disabled = Boolean(activeRequest(key)); };
    }
    function display() {
      const items = [eyebrow(expert.label), field(target && !retry ? "후속 질문" : "질문", input)];
      if (retry) items.push(note("다시 보내기 전에 원래 질문을 확인하세요."));
      else items.push(option("참고 자료 선택", () => pickReferences(display), "F6"), note(refCount()));
      const next = page({ view: "ask", title, items, back, focus: input,
        primary: [label, target && !retry ? confirm : () => send(display), !input.value.trim() || Boolean(activeRequest(key))] });
      input.oninput = updateSubmit = () => { next.disabled = !input.value.trim() || Boolean(activeRequest(key)); };
    }
    display();
  }

  function review(thread, prior, retry) {
    const active = getDocument();
    const target = thread?.conversation;
    const path = prior?.request.target_path || retry?.target_path || active?.path;
    const expert = target ? { id: target.agent_id, label: specialistLabel(target.agent_id, target.specialist) } : selected;
    const key = keyFor(path, expert.id, target?.id);
    if (activeRequest(key)) return showLane({ key, path, expert, thread });
    const back = target ? () => threadPage(thread) : ready;
    if (!path || !target && !active.sha256) {
      return page({ view: "review", title: "저장본 검토", back, items: [
        detail("문서", path ? nameOf(path) : "저장된 문서 없음"), note("검토를 요청하기 전에 이 원고를 저장하세요.")
      ], primary: ["검토 요청", () => {}, true] });
    }
    if (target) return load("review", "저장 버전 검토", back,
      () => request("editor-conversation-revision", { path }), saved => showReview(saved));
    const lines = active.text ? active.text.replace(/(?:\r\n|\r|\n)$/, "").split(/\r\n|\r|\n/u).length : 0;
    return showReview({ sha256: active.sha256, lines });

    function showReview(saved) {
      if (!saved.sha256) return page({ view: "review", title: "저장된 문서 사용 불가", items: [note(path)], back });
      const old = prior?.request || retry;

      const range = retry ? retry.target_range : old?.target_range;
      const rangeOutsideSaved = Boolean(range && range.end > saved.lines);
      let selectedRange = range && range.end <= saved.lines ? range : null;
      let scopeConfirmed = !rangeOutsideSaved;
      const controls = savedReferenceRangeFields(saved, selectedRange, node, field);
      if (rangeOutsideSaved) controls.start.value = controls.end.value = "";
      function send(span) {
        if (!scopeConfirmed) return;
        const data = { agent_id: target?.agent_id || selected.id, path, expected_sha256: saved.sha256,
          sources: [...references], line_range: span };
        if (target) Object.assign(data, { conversation_id: target.id, prior_review_id: prior?.request_id ?? null,
          retry_of_request_id: retry ? thread.pending?.request_id ?? null : null });
        return submit(target ? "editor-conversation-review" : "editor-review", data, {
          expert, path, key, thread, back: display
        });
      }
      function scope(backTo = display) {
        page({ view: "review-scope", title: "검토 범위", back: backTo, items: [
          option("저장 문서 전체", () => { selectedRange = null; scopeConfirmed = true; display(); },
            undefined, scopeConfirmed && !selectedRange),
          option("저장본 줄 범위", linePage, undefined, scopeConfirmed && Boolean(selectedRange))
        ] });
        if (!saved.lines) fields.lastElementChild.disabled = true;
      }
      function linePage() {
        const hint = note(target ? "시작 줄과 끝 줄을 포함합니다." : "줄 1–" + saved.lines + " 사용 가능.");
        const items = [detail(target ? "현재" : "문서", nameOf(path) + ", 저장 버전 " + shortRevision(saved.sha256))];
        if (!target) items.push(option("저장본 줄 범위", () => scope(linePage), "F8"));
        items.push(...controls.fields, hint);
        const approve = page({ view: "range", title: target ? "검토 범위" : "저장본 줄 검토", items,
          back: scope, focus: controls.start, primary: [target ? "이 줄 사용" : "줄 검토", () => {
            const result = controls.read();
            if (result.error) return;
            selectedRange = result;
            scopeConfirmed = true;
            return target ? display() : send(result);
          }] });
        function validate() {
          const result = controls.read();
          approve.disabled = Boolean(result.error) || Boolean(activeRequest(key));
          if (!target) approve.textContent = result.error ? "줄 검토" : "검토할 줄 " + result.start + "–" + result.end;
          hint.hidden = Boolean(result.error);
          message(result.error);
        }
        controls.start.oninput = controls.end.oninput = updateSubmit = validate;
        validate();
      }
      function display() {
        if (!target && selectedRange) return linePage();
        const items = [detail("문서", nameOf(path))];
        if (old) items.push(detail("이전", "버전 " + shortRevision(old.expected_sha256) + ", " + rangeLabel(old.target_range)));
        if (rangeOutsideSaved && retry && retry !== old) {
          items.push(detail("이전 요청", "버전 " + shortRevision(retry.expected_sha256) + ", " + rangeLabel(range)));
        }
        items.push(detail(target ? "현재" : "저장 버전",
          shortRevision(saved.sha256) + (target ? ", " + (scopeConfirmed ? rangeLabel(selectedRange) : "범위 선택 필요") : "")));
        if (!scopeConfirmed) items.push(note("이전 줄 범위가 현재 저장본을 벗어났습니다. 범위를 다시 선택하세요."));
        items.push(option(target ? (scopeConfirmed ? "범위 변경" : "범위 다시 선택") : "저장 문서 전체", scope, "F8"));
        if (target) items.push(option("참고 자료 선택", () => pickReferences(display), "F6"), note(refCount()));
        else items.push(note("저장하지 않은 편집 내용은 원고에 남습니다."));
        const approve = page({ view: "review", title: prior ? "수정된 문단 검토" : target ? "저장 버전 검토" : "저장본 검토",
          items, back, primary: ["검토 요청", () => send(selectedRange), !scopeConfirmed || Boolean(activeRequest(key))] });
        updateSubmit = () => { approve.disabled = !scopeConfirmed || Boolean(activeRequest(key)); };
      }
      display();
    }
  }

  function openMore() {
    if (laneView) {
      const context = laneView.context;
      const draft = laneView.input.value;
      moreRequestKey = context.key;
      moreAgent = context.expert.id;
      moreReturn = () => {
        showLane(context);
        if (draft && !activeRequest(context.key)) {
          laneView.input.value = draft;
          laneView.submitButton.disabled = !draft.trim();
        }
      };
      more();
      return;
    }
    moreRequestKey = undefined;
    moreAgent = footerAgent || selected.id;
    if (panel.hidden) {
      moreReturn = ready;
    } else {
      // A tucked-away panel can still hold an unsent form. Return its live
      // controls, values and selection instead of rebuilding the form.
      const saved = { view: rail.dataset.view, title: element("advice-panel-title").textContent,
        items: [...fields.childNodes], controls: [...actions.childNodes], focus: panelFocus,
        top: scroll.scrollTop, error: error.textContent, submit: updateSubmit };
      if (!visible()) writerFocus = captureFocus() || writerFocus;
      moreReturn = () => {
        revision++;
        rail.dataset.view = saved.view;
        element("advice-panel-title").textContent = saved.title;
        fields.replaceChildren(...saved.items);
        actions.replaceChildren(...saved.controls);
        message(saved.error);
        updateSubmit = saved.submit;
        panelFocus = saved.focus;
        scroll.scrollTop = saved.top;
        if (visible() && panelFocus?.isConnected) focusControl(panelFocus);
        renderHistoryWarning();
      };
      if (!visible()) reveal();
    }
    more();
  }

  function more() {
    const leave = () => {
      const restore = moreReturn || ready;
      moreReturn = moreRequestKey = moreAgent = undefined;
      restore();
    };
    const items = [option("대화", conversations), option("이력", sessionHistory),
      option("로그인 상태", signIn)];
    const item = moreRequestKey ? activeRequest(moreRequestKey) : undefined;
    if (item && !item.local) items.push(option("현재 요청 중단", async () => {
      const owner = attachment;
      try {
        const result = await request("editor-advice-cancel", { request_id: item.request_id });
        if (owner !== attachment) return;
        requests.set(item.request_id, result);
        schedulePoll();
        leave();
      } catch (problem) { if (owner === attachment) message(problem.message); }
    }));
    page({ view: "advice-more", title: "에이전트 메뉴", back: leave, items });
  }

  function conversations() {
    return load("conversations", "대화", more, () => request("editor-conversations"), data => {
      const rows = data.conversations.map(item => option(item.title, () => openThread(item.id)));
      page({ view: "conversations", title: "대화", back: more, items: [
        option("새 대화", newThread, "F8"), eyebrow("현재 집필 세션"),
        ...(rows.length ? rows : [note("아직 대화가 없습니다.")])
      ] });
    });
  }

  function newThread() {
    const title = node("input");
    title.maxLength = 120;
    let expert = selected;
    function display() {
      const create = page({ view: "conversation-new", title: "새 대화", focus: title, back: conversations,
        items: [field("대화 제목", title), option(expert.label,
          () => pickSpecialist(display, expert, next => { expert = next; display(); }), "F3"),
          note("선택한 전문가를 이 대화에서 계속 사용합니다.")],
        primary: ["대화 만들기", async () => {
          const name = title.value.trim();
          if (!name || create.disabled) return;
          create.disabled = true;
          const shown = revision;
          try {
            const result = await request("editor-conversation-new", { title: name, agent_id: expert.id });
            if (shown === revision) return openThread(result.conversation.id);
          } finally { create.disabled = !title.value.trim(); }
        }, !title.value.trim()] });
      title.oninput = () => { create.disabled = !title.value.trim(); };
    }
    display();
  }

  function openThread(id) {
    return load("conversation", "대화", conversations,
      () => request("editor-conversation-read", { conversation_id: id }), threadPage);
  }

  const isReview = turn => turn.request.purpose === "specialist_review";

  function threadPage(thread) {
    const conversation = thread.conversation;
    const path = getDocument()?.path;
    const expert = { id: conversation.agent_id, label: specialistLabel(conversation.agent_id, conversation.specialist) };
    return showLane({ key: keyFor(path, expert.id, conversation.id), path, expert, thread });
  }

  function pendingTitle(pending) {
    const titles = { reserved: "요청 준비 중", submitted: "요청 진행 중", unsent: "전송되지 않은 요청",
      interrupted: "중단된 요청", failed: "실패한 요청" };
    return titles[pending.state] || "요청 상태";
  }

  function pendingPage(thread) {
    const { pending } = thread;
    const data = pending.request;
    const reviewRequest = isReview(pending);
    const retry = ["unsent", "interrupted", "failed"].includes(pending.state);
    const items = [eyebrow(reviewRequest ? "검토" : "후속 질문"),
      note(retry ? "전문가가 이 요청을 완료하지 못했습니다." : "전문가의 응답을 기다리는 중입니다."),
      detail(reviewRequest ? "문서" : "질문", reviewRequest ? nameOf(data.target_path) : data.question)];
    if (retry) items.push(option("다시 시도", () => {
      if (!reviewRequest) return ask(thread, data);
      const prior = thread.turns.find(turn => turn.request_id === data.prior_review_id);
      if (data.prior_review_id && !prior) return message("이전 검토를 사용할 수 없습니다.");
      return review(thread, prior, data);
    }, "F8"));
    else items.push(option("상태 새로고침", () => openThread(thread.conversation.id), "F8"));
    page({ view: "conversation-pending", title: pendingTitle(pending), items, back: () => threadPage(thread) });
    renderHistoryWarning(warningConversationId === thread.conversation.id && !warningResultCompleted && warningRequestId === pending.request_id
      ? operationWarnings.join(" ") : "");
  }

  function pendingLabel(item) {
    if (item.authentication?.status === "required") return "Google 로그인 필요";
    if (item.authentication?.status === "signing_in") return "Google 로그인 진행 중";
    if (item.authentication?.status === "code_required") return "Google 인증 코드 필요";
    if (item.authentication?.status === "authenticated") return "Google 로그인이 완료되었습니다. 요청을 준비 중입니다.";
    if (item.state === "awaiting_decision") return "워크플로 경고 확인";
    if (item.state === "sending") return "요청 전송 중";
    return item.review ? "저장 원고 검토 중" : "응답 준비 중";
  }

  function timeLabel(seconds) {
    const time = Math.max(0, Number(seconds) || 0);
    return Math.floor(time / 60) + ":" + String(Math.floor(time % 60)).padStart(2, "0");
  }

  function messageCard(who, text, state, style) {
    const card = node("article", undefined, "advice-message " + style);
    const header = node("div", undefined, "advice-message-header");
    header.append(node("strong", who), node("span", state || "", state === "✓ 전송됨" ? "sent-status" : ""));
    card.append(header, node("p", text || "", "advice-copy"));
    return card;
  }

  function requestText(item) {
    const target = item.review_target;
    return item.review ? "검토: " + nameOf(target?.path || item.document_path) + ", " +
      rangeLabel(target?.line_range) + ", 버전 " + shortRevision(target?.expected_sha256) : item.question;
  }

  function evidenceRequest(item, agentId) {
    return {
      request_id: item.response?.request_id || item.outcome?.recorded_advice?.request_id || item.request_id,
      conversation_id: item.conversation_id ?? null,
      agent_id: agentId,
    };
  }

  function addResponse(transcript, item, expert, back, compare) {
    const response = item.outcome?.advice || item.outcome?.recorded_advice || item.response;
    if (!response) return;
    const card = messageCard(expert.label, response.response_text, response.previous_revision ? "이전 저장 버전" : "", "agent");
    card.append(option("근거 보기", () => openAnswer({ ...response, review: item.review, expert: expert.label,
      historyWarning: item.outcome?.history_warning || "", compare,
      evidenceRequest: evidenceRequest(item, expert.id) }, back)));
    card.append(responseMetadataFooter(response.response_metadata));
    transcript.append(card);
  }

  function showLane(context, skipFocus = false) {
    const transcript = node("div", undefined, "advice-transcript");
    transcript.setAttribute("aria-label", "대화 메시지");
    const input = node("textarea");
    input.rows = 2;
    input.placeholder = "메시지 작성";
    input.setAttribute("aria-label", "메시지 작성");
    input.maxLength = 32768;
    const pending = node("div", undefined, "advice-composer-pending");
    const status = node("strong", "");
    status.setAttribute("role", "status");
    const elapsed = node("span", "", "advice-pending-time");
    const head = node("div", undefined, "advice-composer-head");
    head.append(status, elapsed);
    const track = node("div", undefined, "waiting-track");
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", "요청 진행 상황");
    const reason = note("");
    const summary = node("div", undefined, "waiting-summary");
    summary.hidden = true;
    const authentication = node("div");
    pending.append(head, track, reason, summary, authentication);
    const back = context.thread ? conversations : ready;
    const submitButton = page({ view: "advice-conversation", title: context.thread?.conversation.title || context.expert.label,
      items: [transcript], back, skipFocus, primary: ["질문 보내기", send, true] });
    const backButton = actions.firstElementChild;
    // Keep the composer outside the scrolling transcript and footer controls.
    composer.hidden = false;
    composer.replaceChildren(pending, field("내 메시지", input));
    laneView = { context, transcript, input, pending, status, elapsed, track, reason, summary, authentication,
      authKey: "", backButton, submitButton, signature: "" };
    updateProvider(context.expert.id);
    input.addEventListener("input", () => { submitButton.disabled = Boolean(activeRequest(context.key)) || !input.value.trim(); });
    function send() {
      if (activeRequest(context.key) || !input.value.trim()) return;
      if (context.thread) return ask(context.thread, null, input.value);
      return submit("editor-ask", { agent_id: context.expert.id, question: input.value, sources: [...references],
        mode: getDocument()?.mode ?? null }, context);
    }
    drawLane(true);
  }

  function drawLane(initial = false) {
    const view = laneView;
    if (!view) return;
    const { context, transcript, input, pending, status, elapsed, track, reason, summary, submitButton } = view;
    const records = laneRequests(context.key);
    const active = activeRequest(context.key);
    const signature = JSON.stringify([records.map(item =>
      [item.request_id, item.state, item.accepted, item.outcome, item.lead_explanation, item.error, item.authentication]),
      context.thread?.turns, context.thread?.pending, [...decidingIds]]);

    if (signature !== view.signature || initial) {
      const atBottom = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 30;
      const top = scroll.scrollTop;
      transcript.replaceChildren();
      const savedTurns = context.thread?.turns || [];
      const recorded = new Set(records.map(item => item.outcome?.recorded_advice?.request_id).filter(Boolean));
      const back = () => showLane(context);
      for (const turn of savedTurns) {
        if (recorded.has(turn.request_id)) continue;
        const isReviewTurn = isReview(turn);
        transcript.append(messageCard("나", isReviewTurn ? "검토: " + nameOf(turn.request.target_path) +
          ", " + rangeLabel(turn.request.target_range) : turn.request.question, "✓ 전송됨", "author"));
        const item = { review: isReviewTurn, response: turn, conversation_id: context.thread.conversation.id };
        addResponse(transcript, item, context.expert, back,
          isReviewTurn && !active ? () => review(context.thread, turn) : undefined);
      }
      for (const item of records) {
        const awaitingAuthentication = ["required", "signing_in", "code_required"].includes(item.authentication?.status);
        const label = item.accepted ? "✓ 전송됨" : item.state === "sending"
          ? (awaitingAuthentication ? "인증 대기 중" : "전송 중…") :
          item.state === "awaiting_decision" ? "결정 대기 중" :
          item.state === "cancelled" ? "취소됨" : item.state === "failed" ? "확인되지 않음" : "완료됨";
        const card = messageCard("나", requestText(item), label, "author");
        card.dataset.requestId = item.request_id;
        card.dataset.state = item.state;
        if (!context.thread && !active && ["failed", "cancelled"].includes(item.state)) {
          card.append(option(item.review ? "다시 검토" : "수정하여 다시 보내기", () => {
            if (item.review) return review();
            // A retry creates a new message. The original transcript entry
            // stays read-only, including when transmission was not confirmed.
            input.value = item.question || "";
            submitButton.disabled = !input.value.trim();
            input.focus();
          }));
        }
        transcript.append(card);
        if (item.authentication?.status === "authenticated") transcript.append(note("Google 로그인을 완료했습니다."));
        if (item.error) transcript.append(node("p", item.error, "error"));
        if (item.outcome?.history_warning) transcript.append(node("p", item.outcome.history_warning, "history-recording-warning"));
        if (item.state === "awaiting_decision") {
          const result = item.outcome;
          const warning = node("section", undefined, "advice-message");
          warning.append(eyebrow("워크플로 경고"));
          for (const w of result.warnings || []) {
            warning.append(note([writingWarningLabel(w.code), w.heading].filter(Boolean).join(", ")));
            if (w.path) warning.append(detail("참고 자료", w.path + (w.line ? ":" + w.line : "")));
            if (w.related_path) warning.append(note(w.related_path));
          }
          warning.append(note(result.advisory_text || result.message || "요청을 보내기 전에 경고를 확인하세요."));
          const ignore = control("한 번 무시", () => decideRequest(item, "ignore"), undefined, "primary");
          const cancel = control("취소", () => decideRequest(item, "cancel"));
          ignore.disabled = cancel.disabled = decidingIds.has(item.request_id);
          warning.append(ignore, cancel);
          if (result.advice?.response_text) {
            warning.append(responseMetadataFooter(result.advice.response_metadata));
          }
          transcript.append(warning);
        } else {
          if (item.lead_explanation?.response_text) {
            const lead = messageCard("총괄 설명", item.lead_explanation.response_text, "", "agent");
            lead.append(responseMetadataFooter(item.lead_explanation.response_metadata));
            transcript.append(lead);
          }
          if (item.state === "completed") {
            const previous = item.outcome?.recorded_advice;
            addResponse(transcript, item, context.expert, back,
              previous && item.review && context.thread && !active ? () => review(context.thread, previous) : undefined);
          }
        }
      }
      const pendingLegacy = context.thread?.pending;
      if (pendingLegacy && !active && !records.some(item => item.outcome?.recorded_advice?.request_id === pendingLegacy.request_id)) {
        transcript.append(option(pendingTitle(pendingLegacy), () => pendingPage(context.thread)));
      }
      if (!transcript.childElementCount) transcript.append(note("아직 메시지가 없습니다."));
      if (context.thread && !active) {
        const previous = [...savedTurns, ...records.map(item => item.outcome?.recorded_advice).filter(Boolean)].filter(isReview).at(-1);
        transcript.append(option(previous ? "수정된 문단 검토" : "저장본 검토", () => review(context.thread, previous), "F5"));
      }
      view.signature = signature;
      scroll.scrollTop = initial || atBottom ? scroll.scrollHeight : top;
    }
    const legacyBusy = !active && ["reserved", "submitted"].includes(context.thread?.pending?.state);
    const busy = Boolean(active || legacyBusy);
    pending.hidden = !busy;
    input.disabled = busy;
    input.parentElement.hidden = busy;
    submitButton.disabled = busy || !input.value.trim();
    submitButton.textContent = busy ? "답변 대기 중" : context.thread ? "계속" : "질문 보내기";
    if (busy) {
      pending.dataset.state = active?.state || "waiting";
      status.textContent = context.expert.label + ": " + (active ? pendingLabel(active) : "응답 대기 중");
      elapsed.textContent = active ? timeLabel(active.elapsed_seconds) : "";
      track.hidden = active?.state === "awaiting_decision";
      reason.textContent = active?.state === "awaiting_decision" ? "다른 요청을 보내기 전에 한 번 무시 또는 취소를 선택하세요." :
        "이 요청이 끝나면 다음 메시지를 보낼 수 있습니다.";
      if (active?.state === "waiting") {
        const activity = writingProgressLabel(active.activity) || (active.reasoning_observed ? "추론 확인됨" : "");
        if (activity) reason.textContent += " " + activity + ".";
      }
    }
    renderWaitingSummary(summary, active?.state === "waiting" ? active.reasoning_summary : "");
    renderRequestAuthentication(view, active);
  }

  function renderRequestAuthentication(view, item) {
    const state = item?.authentication?.status;
    const key = item ? item.request_id + ":" + (state || "") : "";
    if (view.authKey === key) return;
    view.authKey = key;
    const box = view.authentication;
    box.replaceChildren();
    view.backButton.setAttribute("aria-keyshortcuts", "Escape");
    if (!item || !["required", "signing_in", "code_required", "authenticated"].includes(state)) return;
    if (state === "authenticated") {
      box.append(note("원래 요청을 다시 확인하고 있습니다."));
      return;
    }
    if (state === "required") {
      box.append(note("이 요청을 계속하려면 Google 로그인이 필요합니다."),
        control("Google로 로그인", () => requestAuthentication(item, "editor-advice-sign-in"), undefined, "primary"));
    } else if (state === "signing_in") {
      box.append(note("브라우저에서 Google 로그인을 진행하세요."));
    } else {
      const code = node("input");
      code.type = "password";
      code.autocomplete = "off";
      code.maxLength = 2048;
      const submit = control("코드 확인", () => {
        const value = code.value.trim();
        code.value = "";
        if (value) requestAuthentication(item, "editor-advice-sign-in-code", value);
      }, undefined, "primary");
      code.addEventListener("keydown", event => {
        if (event.key !== "Enter" || event.isComposing || event.keyCode === 229 || event.repeat) return;
        event.preventDefault();
        submit.click();
      });
      box.append(note("Google에서 발급한 인증 코드를 입력하세요."), field("Google 인증 코드", code), submit);
      if (visible() && !document.querySelector("dialog:modal")) focusControl(code);
    }
    view.backButton.removeAttribute("aria-keyshortcuts");
    box.append(control("취소", () => requestAuthentication(item, "editor-advice-cancel"), "Escape"));
  }

  async function requestAuthentication(item, action, code) {
    if (decidingIds.has(item.request_id)) return;
    decidingIds.add(item.request_id);
    const owner = attachment;
    try {
      const data = { request_id: item.request_id };
      if (code !== undefined) data.code = code;
      const result = await request(action, data);
      if (owner === attachment) requests.set(result.request_id, result);
    } catch (problem) {
      if (owner === attachment) message(problem.message);
    } finally {
      decidingIds.delete(item.request_id);
      if (owner === attachment) { if (laneView) laneView.authKey = ""; drawLane(); schedulePoll(); }
    }
  }

  async function decideRequest(item, choice) {
    if (decidingIds.has(item.request_id)) return;
    decidingIds.add(item.request_id);
    drawLane();
    const owner = attachment;
    try {
      const result = await request("editor-advice-decide", { request_id: item.request_id,
        pending_id: item.outcome.pending_id, choice });
      if (owner === attachment) {
        requests.set(result.request_id, result);
        if (!inProgress(result)) await refreshNamedThread(result, owner);
      }
    } catch (problem) {
      if (owner === attachment) message(problem.message);
    } finally {
      decidingIds.delete(item.request_id);
      if (owner === attachment) { drawLane(); schedulePoll(); updateReady(); }
    }
  }

  async function refreshNamedThread(item, owner) {
    if (!item.conversation_id || laneView?.context.thread?.conversation.id !== item.conversation_id) return;
    const currentView = laneView;
    try {
      const thread = await request("editor-conversation-read", { conversation_id: item.conversation_id });
      if (owner === attachment && laneView === currentView) currentView.context.thread = thread;
    } catch (problem) {
      if (owner === attachment && laneView === currentView) message(problem.message);
    }
  }

  function schedulePoll() {
    clearTimeout(pollTimer);
    if (!polling && [...requests.values()].some(item => inProgress(item) && !item.local && item.state !== "awaiting_decision")) {
      pollTimer = setTimeout(pollRequests, 250);
    }
  }

  async function pollRequests() {
    if (polling) return;
    const owner = attachment;
    polling = true;
    try {
      const active = [...requests.values()].filter(item => inProgress(item) && !item.local && item.state !== "awaiting_decision");
      for (const item of active) {
        try {
          const result = await request("editor-advice-poll", { request_id: item.request_id });
          if (owner !== attachment) return;
          requests.set(result.request_id, result);
          if (!inProgress(result)) await refreshNamedThread(result, owner);
        } catch (problem) {
          if (owner === attachment && laneView?.context.key === keyOf(item)) message(problem.message);
        }
      }
      if (owner === attachment) { drawLane(); updateReady(); }
    } finally {
      if (owner === attachment) { polling = false; schedulePoll(); }
    }
  }

  async function submit(action, data, context) {
    const path = data.path || context.path || getDocument()?.path;
    const key = keyFor(path, data.agent_id, data.conversation_id);
    if (activeRequest(key)) return;
    const owner = attachment;
    const localId = "local-" + (++provisional);
    const local = { request_id: localId, document_path: path, agent_id: data.agent_id,
      conversation_id: data.conversation_id || null, question: data.question || null, review: action.endsWith("review"),
      review_target: data.path ? { path: data.path, line_range: data.line_range, expected_sha256: data.expected_sha256 } : null,
      state: "sending", elapsed_seconds: 0, accepted: false, outcome: null, local: true };
    requests.set(localId, local);
    const lane = { ...context, path, key };
    showHistoryWarning("");
    clearHistoryWarning?.();
    showLane(lane);
    const shown = revision;
    try {
      const result = await request("editor-advice-start", { action, arguments: data, document_path: path });
      if (owner !== attachment) return;
      requests.delete(localId);
      requests.set(result.request_id, result);
      if (!inProgress(result)) await refreshNamedThread(result, owner);
    } catch (problem) {
      if (owner !== attachment) return;
      requests.set(localId, { ...local, state: "failed", error: problem.message });
      if (shown === revision) message(problem.message);
    } finally {
      if (owner === attachment) { drawLane(); updateReady(); schedulePoll(); }
    }
  }

  function latestAdvice() {
    const item = [...requests.values()].reverse().find(item => item.outcome?.advice || item.outcome?.recorded_advice);
    if (!item) return undefined;
    return { ...(item.outcome.advice || item.outcome.recorded_advice), review: item.review,
      expert: specialistLabel(item.agent_id, item.agent_id), historyWarning: item.outcome.history_warning || "",
      evidenceRequest: evidenceRequest(item, item.agent_id) };
  }

  function sessionHistory() {
    const filters = { conversation_id: null, agent_id: null, activity: null };
    const labels = { conversation_id: "모든 대화", agent_id: "모든 에이전트", activity: "모든 활동" };
    let cursors = [null];
    const limit = 20;
    const selection = () => ({ ...filters, limit, before: cursors.at(-1) });

    function position(draw, focus) {
      const top = scroll.scrollTop;
      return () => {
        draw(focus);
        scroll.scrollTop = top;
      };
    }

    function drawPage(view, title, items, back, focusKey) {
      const focus = items.find(item => focusKey && item.dataset.historyKey === focusKey);
      page({ view: "history-" + view, title, items, back, focus });
    }

    function query(view, title, back, run, draw) {
      drawPage(view + "-loading", title, [note("불러오는 중…")], back);
      const shown = revision;
      return run().then(data => {
        if (shown === revision) draw(data);
      }).catch(problem => {
        if (shown !== revision) return;
        const retry = () => query(view, title, back, run, draw);
        const items = [node("p", "이력을 읽을 수 없습니다.", "history-recording-warning"),
          note(problem.message), option("다시 시도", retry, "F8")];
        currentAdvice(items, () => drawPage(view + "-error", title, items, back));
        drawPage(view + "-error", title, items, back);
      });
    }

    function keyed(label, run, key, pressed) {
      const row = option(label, run, undefined, pressed);
      row.dataset.historyKey = key;
      return row;
    }

    function historyRow(title, metadata, run, key) {
      const row = keyed("", run, key);
      row.classList.add("history-record-row");
      row.append(node("strong", title), node("span", metadata, "history-row-meta"));
      return row;
    }

    function recordRow(entry, run) {
      const metadata = [entry.activity_label, entry.agent_label, entry.group_id ? entry.group_label : "",
        entry.status_label, entry.started_label].filter(Boolean).join(", ");
      const row = historyRow(entry.display_title || entry.title || entry.agent_label, metadata, run, entry.record_id);
      row.title = entry.group_label;
      return row;
    }

    function readIssues(items, issues, unavailable = false) {
      if (unavailable) items.push(node("p", "일부 활동의 이력 기록을 사용할 수 없습니다.", "history-recording-warning"));
      if (issues.length) {
        items.push(node("p", "일부 이력 기록 또는 상세 정보를 읽을 수 없습니다.", "history-recording-warning"));
        for (const issue of issues) {
          items.push(note([issue.message, issue.section, issue.record_id].filter(Boolean).join(", ")));
        }
      }
    }

    function currentAdvice(items, back) {
      const latest = latestAdvice();
      if (latest) items.push(keyed("최근 응답 (편집기)", () => openAnswer(latest, back, true), "current-advice"));
    }

    function choose(filter, label, value) {
      filters[filter] = value;
      labels[filter] = label;
      cursors = [null];
      return loadList(filter);
    }

    function pickFilter(filter, title, choices, all, back) {
      const items = [keyed(all, () => choose(filter, all, null), "all", filters[filter] === null)];
      for (const [id, label] of Object.entries(choices)) {
        items.push(keyed(label, () => choose(filter, label, id), id, filters[filter] === id));
      }
      drawPage("filter", title, items, back, filters[filter] ?? "all");
    }

    function pickConversation(back) {
      const groups = new Map();
      let cursor = null;
      let issues = [];
      let unavailable = false;
      function next() {
        return query("groups", "대화", back, () => request("editor-history-list", {
          conversation_id: null, agent_id: null, activity: null, limit, before: cursor
        }), data => {
          for (const entry of data.entries) {
            if (entry.group_id) groups.set(entry.group_id, entry.group_label);
          }
          cursor = data.next_cursor;
          issues = data.read_issues;
          unavailable ||= data.recording_unavailable;
          draw();
        });
      }
      function draw(focusKey) {
        const items = [keyed("모든 대화", () => choose("conversation_id", "모든 대화", null),
          "all", filters.conversation_id === null)];
        readIssues(items, issues, unavailable);
        for (const [id, label] of groups) {
          const row = keyed("", () => choose("conversation_id", label + " (" + id + ")", id), id, filters.conversation_id === id);
          row.classList.add("history-record-row");
          row.append(node("strong", label), node("span", id, "history-row-meta"));
          items.push(row);
        }
        if (!groups.size && !cursor) items.push(note("기록된 대화가 없습니다."));
        if (cursor) items.push(keyed("대화 더 보기", next, "more"));
        drawPage("groups", "대화", items, back, focusKey || filters.conversation_id || "all");
      }
      next();
    }

    function loadList(focusKey) {
      return query("list", "이력", more, () => request("editor-history-list", selection()),
        data => drawList(data, focusKey));
    }

    function drawList(data, focusKey) {
      const items = [
        keyed("대화: " + labels.conversation_id, () => pickConversation(position(draw, "conversation_id")), "conversation_id"),
        keyed("에이전트: " + labels.agent_id, () => pickFilter("agent_id", "에이전트", data.agent_options, "모든 에이전트",
          position(draw, "agent_id")), "agent_id"),
        keyed("활동: " + labels.activity, () => pickFilter("activity", "활동", data.activity_options, "모든 활동",
          position(draw, "activity")), "activity")
      ];
      function draw(key) { drawList(data, key); }
      if (Object.values(filters).some(value => value !== null)) items.push(keyed("필터 지우기", () => {
        Object.assign(filters, { conversation_id: null, agent_id: null, activity: null });
        Object.assign(labels, { conversation_id: "모든 대화", agent_id: "모든 에이전트", activity: "모든 활동" });
        cursors = [null];
        loadList();
      }, "clear"));
      readIssues(items, data.read_issues, data.recording_unavailable);
      items.push(eyebrow("기록된 활동"));
      if (!data.entries.length) {
        const filtered = Object.values(filters).some(value => value !== null);
        const text = data.read_issues.length
          ? (filtered ? "조건에 맞는 읽을 수 있는 기록이 없습니다." : "이 페이지에 확인된 기록이 없습니다.")
          : data.has_records ? "조건에 맞는 기록이 없습니다."
          : data.recording_unavailable ? "이 세션에 기록된 이력이 없습니다." : "이 세션에는 아직 이력이 없습니다.";
        items.push(note(text));
      } else {
        items.push(...data.entries.map(entry => recordRow(entry,
          () => openRecord(entry.record_id, position(draw, entry.record_id)))));
      }
      if (data.recording_unavailable || data.read_issues.length || !data.has_records || operationWarnings.length) {
        const latest = latestAdvice();
        if (latest) items.push(keyed("최근 응답 (편집기)",
          () => openAnswer(latest, position(draw, "current-advice"), true), "current-advice"));
      }
      if (cursors.length > 1) items.push(keyed("더 최신 활동", () => { cursors.pop(); loadList(); }, "newer"));
      if (data.next_cursor) items.push(keyed("더 오래된 활동", () => { cursors.push(data.next_cursor); loadList(); }, "older"));
      drawPage("list", "이력", items, more, focusKey);
    }

    function openRecord(recordId, back) {
      return query("transcript", "대화 기록", back, () => request("editor-history-read", { record_id: recordId }),
        data => transcript(data, back));
    }

    function transcript(data, back, focusKey) {
      const entry = data.entry;
      function draw(key) { transcript(data, back, key); }
      const items = [eyebrow(entry.agent_label + ": " + entry.activity_label),
        keyed("참고 자료 및 근거", () => referencesPage(data, position(draw, "references")), "references"),
        keyed("통신 기록", () => exchanges(data, position(draw, "exchanges")), "exchanges"),
        keyed("실행 상세", () => executionDetails(data, position(draw, "execution")), "execution"),
        detail("활동", entry.title || entry.activity_label),
        detail("대화", entry.group_label), detail("제출", entry.started_label),
        detail("전송", entry.transmission_label), detail("접수", entry.acceptance_label),
        detail("결과", entry.status_label), detail("이력 기록", entry.recording_label)];
      for (const row of data.execution_metadata) items.push(detail(row.label, row.value));
      if (data.authoritative_state) items.push(detail("저장된 대화 상태", writingStatusLabel(data.authoritative_state)));
      if (data.disposition) items.push(detail("결정", writingStatusLabel(data.disposition.choice)),
        detail("결정 결과", writingStatusLabel(data.disposition.outcome)),
        detail("명령 결과", writingStatusLabel(data.disposition.command_status)));
      readIssues(items, data.read_issues);
      if (data.related_entries.length) {
        items.push(eyebrow("관련 활동"), ...data.related_entries.map(related => recordRow(related,
          () => openRecord(related.record_id, position(draw, related.record_id)))));
      }
      for (const section of data.transcript) {
        const copy = node("p", section.text, "advice-copy");
        items.push(eyebrow(section.label));
        if (section.response_metadata) {
          const response = node("div", undefined, "history-transcript-response");
          response.append(copy, responseMetadataFooter(section.response_metadata, { usageOnly: true }));
          items.push(response);
        } else {
          items.push(copy);
        }
      }
      drawPage("transcript", "대화 기록", items, back, focusKey);
    }

    function exchanges(data, back, focusKey) {
      const { entry, model_exchanges: events } = data;
      function draw(key) { exchanges(data, back, key); }
      const items = [eyebrow(entry.activity_label + " (" + entry.agent_label + ")")];
      if (!events.length) {
        const noDetails = entry.sequence === null ? "이전 모델 입출력 상세 정보를 사용할 수 없습니다."
          : entry.status === "in_progress" ? "모델 입출력 상세 정보가 아직 없습니다."
          : (!entry.recording_complete || data.read_issues.length)
            ? "기록된 모델 입출력 상세 정보가 없거나 불완전합니다." : "확인된 모델 입출력이 없습니다.";
        items.push(note(noDetails));
      } else {
        if (data.read_issues.length) items.push(node("p", "일부 기록 상세를 읽을 수 없습니다.", "history-recording-warning"));
        if (!entry.recording_complete && entry.status !== "in_progress") items.push(note("이력 기록이 불완전합니다."));
      }
      items.push(...historyEventRows(entry, events, draw));
      drawPage("exchanges", "통신 기록", items, back, focusKey);
    }

    function executionDetails(data, back, focusKey) {
      const { entry, execution_events: events } = data;
      function draw(key) { executionDetails(data, back, key); }
      const items = [eyebrow(entry.activity_label + " (" + entry.agent_label + ")"),
        detail("전송", entry.transmission_label), detail("접수", entry.acceptance_label),
        detail("결과", entry.status_label), detail("이력 기록", entry.recording_label)];
      for (const row of data.execution_metadata) items.push(detail(row.label, row.value));
      readIssues(items, data.read_issues);
      if (!events.length) {
        const noDetails = entry.sequence === null ? "이전 실행 상세 정보를 사용할 수 없습니다."
          : entry.status === "in_progress" ? "실행 상세 정보가 아직 없습니다."
          : (!entry.recording_complete || data.read_issues.length)
            ? "기록된 실행 상세가 없거나 불완전합니다." : "기록된 실행 이벤트가 없습니다.";
        items.push(note(noDetails));
      }
      items.push(...historyEventRows(entry, events, draw));
      drawPage("execution-details", "실행 상세", items, back, focusKey);
    }

    function historyEventRows(entry, events, draw) {
      return events.map(event => {
        const key = String(event.ordinal);
        const direction = event.direction === "input" ? "입력" : event.direction === "output" ? "출력" : "";
        const metadata = [event.ordinal + 1, direction, event.label].filter(Boolean).join(", ");
        return historyRow(event.title || event.label, metadata,
          () => openEvent(entry.record_id, event.ordinal, position(draw, key)), key);
      });
    }

    function referencesPage(data, back) {
      const items = [];
      for (const reference of data.reference_evidence) {
        items.push(eyebrow(reference.label), detail("경로", reference.path),
          detail("범위", reference.range_label),
          detail("저장 버전", reference.sha256 || "사용 불가"),
          detail("근거", evidenceLabel(reference.evidence), evidenceStyle(reference.evidence)));
      }
      if (!items.length) items.push(note("확인된 참고 자료 상세가 없습니다."));
      readIssues(items, data.read_issues);
      drawPage("references", "참고 자료 및 근거", items, back);
    }

    function exchangeBody(text, isJson) {
      if (!isJson) return node("p", text, "advice-copy");
      const body = node("pre", undefined, "advice-copy path history-json");
      // Highlight only bounded content. Large documents still show the complete
      // literal text without creating a DOM node for every lexical token.
      if (text.length > 512 * 1024) {
        body.textContent = text;
        return body;
      }
      const fragment = document.createDocumentFragment();
      const tokens = /"(?:[^"\\]|\\[\s\S])*(?:"|\\?$)|[{}\[\],:]|[^"{}\[\],: \t\r\n]+/g;
      let cursor = 0;
      let highlighted = 0;
      for (const match of text.matchAll(tokens)) {
        const start = match.index;
        const token = match[0];
        const end = start + token.length;
        let type;
        if (token.startsWith('"')) {
          let next = end;
          while (next < text.length && " \t\r\n".includes(text[next])) next++;
          type = text[next] === ":" ? "key" : "string";
        } else if (token === "-" || /^-?(?:0|[1-9][0-9]*)(?:\.[0-9]*)?(?:[eE][+-]?[0-9]*)?$/.test(token)) {
          type = "number";
        } else if ("true".startsWith(token) || "false".startsWith(token)) {
          type = "boolean";
        } else if ("null".startsWith(token)) {
          type = "null";
        }
        if (!type) continue;
        if (++highlighted > 9999) {
          body.textContent = text;
          return body;
        }
        fragment.append(text.slice(cursor, start), node("span", token, "history-json-" + type));
        cursor = end;
      }
      fragment.append(text.slice(cursor));
      body.append(fragment);
      return body;
    }

    function eventDetail(event, back, focusKey) {
      function draw(key) { eventDetail(event, back, key); }
      const displayed = event.message || event;
      const items = [node("h3", event.title || displayed.label), eyebrow((event.ordinal + 1) + ": " + displayed.label)];
      if (displayed.original_text != null) {
        const title = event.message
          ? (event.kind === "agent_message_delta" ? "부분 응답 원문" : "응답 원문") : "이벤트 원문";
        items.push(keyed(title, () => drawPage("original-event", title,
          [exchangeBody(displayed.original_text, displayed.original_is_json)], position(draw, "original")), "original"));
      }
      items.push(exchangeBody(displayed.text, displayed.is_json));
      drawPage("event", "통신 상세", items, back, focusKey);
    }

    function openEvent(recordId, ordinal, back) {
      return query("event", "통신 상세", back, () => request("editor-history-event", {
        record_id: recordId, event_index: ordinal
      }), event => eventDetail(event, back));
    }

    return loadList();
  }

  function receiptView(receipt) {
    const revision = "저장 버전 " + shortRevision(receipt.source_sha256);
    const group = detail(nameOf(receipt.path), rangeLabel(receipt.line_range) + ", " + revision);
    group.append(node("strong", evidenceLabel(receipt.evidence), evidenceStyle(receipt.evidence)));
    return group;
  }

  function openAnswer(item, back, historyOnly = false) {
    if (!item.evidenceRequest || (!item.read_sources?.length && !item.cited_sources?.length)) {
      return answer(item, back, historyOnly);
    }
    return load("advice-evidence-loading", "응답 및 근거", back,
      () => request("editor-advice-evidence", item.evidenceRequest).catch(() => ({})),
      receipts => answer({ ...item, ...receipts }, back, historyOnly));
  }

  function answer(item, back, historyOnly) {
    const receipts = item.cited_sources || [];
    let chosen = receipts[0];
    function read(backTo = display) {
      const items = item.review ? [eyebrow("저장된 원본")] : [];
      items.push(...(item.read_sources?.length ? item.read_sources.map(receiptView) : [note("원본 기록이 없습니다.")]));
      if (item.review) items.push(option("인용 근거", cited));
      page({ view: "advice-read", title: "읽은 원본", items, back: backTo });
    }
    function cited() {
      const items = [];
      if (chosen) {
        items.push(detail("문서", nameOf(chosen.path)), detail("저장 버전", shortRevision(chosen.source_sha256)),
          detail("선택한 범위", rangeLabel(chosen.line_range)),
          detail("근거", evidenceLabel(chosen.evidence), evidenceStyle(chosen.evidence)));
      } else items.push(note("원본 기록이 없습니다."));
      if (receipts.length > 1) items.push(...receipts.map(receipt => option(
        nameOf(receipt.path) + ", " + rangeLabel(receipt.line_range),
        () => { chosen = receipt; cited(); }, undefined, chosen === receipt)));
      items.push(option("읽은 원본", () => read(cited), "2"));
      page({ view: "advice-citations", title: "인용 근거", items, back: display,
        primary: chosen && !historyOnly ? ["인용 파일 열기", () => open(cited)] : undefined });
    }
    function open(backTo = display) {
      if (!chosen) return;
      const { path, source_sha256: sha } = chosen;
      const shown = revision;
      const mode = coreDocuments.some(item => item[1] === path) ? path : "manuscript";
      return openDocument(mode, path, { citedRevision: sha, originCurrent: () => shown === revision, onOpened(saved) {
        page({ view: "cited-file", title: "인용 파일을 열었습니다", items: [
          detail("원고", nameOf(path)), detail("저장 버전", shortRevision(saved.sha256)),
          detail("인용 범위", rangeLabel(chosen.line_range))
        ], back: backTo });
      } });
    }
    function display() {
      const response = messageCard((item.review ? "검토: " : "") + item.expert, item.response_text, "", "agent");
      response.append(responseMetadataFooter(item.response_metadata));
      const items = [response];
      if (item.review) {
        items.push(option("인용 근거", cited), option("읽은 원본", read));
        if (chosen) items.push(receiptView(chosen));
        if (item.compare && !historyOnly) items.push(option("수정된 문단 검토", item.compare, "F5"));
      } else {
        items.push(eyebrow("인용 근거"), ...(receipts.length ? receipts.map(receiptView) : [note("원본 기록이 없습니다.")]),
          option("인용 근거", cited), option("읽은 원본", read, "F8"));
      }
      page({ view: item.review ? "advice-evidence" : "advice-answer", title: item.review ? "응답 및 근거" : "에이전트 응답",
        items, back, primary: item.review && chosen && !historyOnly ? ["인용 파일 열기", open] : undefined });
      renderHistoryWarning(item.historyWarning ?? "");
    }
    display();
  }

  function signIn() {
    const agent = moreAgent || selected.id;
    return load("auth-checking", "상태 확인 중", more, () => request("advice-provider", { agent }), ({ provider }) => {
      if (provider === "codex") return codexSignIn();
      if (provider !== "antigravity" || !showProviderSignIn) {
        message("제공자 로그인 상태를 확인할 수 없습니다.");
        return;
      }
      const shown = revision;
      showProviderSignIn(provider, () => {
        if (shown === revision) more();
      });
    });
  }

  function codexSignIn() {
    function check(operation = "auth-refresh", data) {
      return load("auth-checking", "상태 확인 중", more, () => {
        const shown = revision;
        return readCodexStatus(request, operation, data, () => shown === revision);
      }, status => { if (status) display(status); });
    }
    function display(status) {
      const refresh = option("상태 새로고침", () => check(), "F8");
      const unavailable = () => page({ view: "auth-unavailable", title: "Codex 사용 불가",
        items: [detail("제공자", "Codex"), note("질문 또는 검토를 사용하려면 Codex CLI를 설치하세요."), refresh], back: () => display(status) });
      if (status.status === "signing_in") {
        return page({ view: "auth-pending", title: "Codex에서 계속", items: [
          detail("로그인", "Codex 대기 중"), note("Codex에서 로그인을 완료한 후 Story로 돌아와 새로고침하세요."), refresh
        ], backLabel: "취소", back: () => check("auth-cancel", { token: status.pending }) });
      }
      if (status.status === "authenticated") {
        return page({ view: "auth-connected", title: "Codex 연결됨",
          items: [detail("제공자", "Codex"), note("로그인되었습니다. 에이전트를 사용할 수 있습니다."), refresh], back: more });
      }
      const signedOut = status.status === "unauthenticated";
      const missing = status.status === "unavailable";
      const items = [eyebrow("제공자"), detail("Codex", signedOut ? "로그인 필요" : missing ? "Codex를 사용할 수 없습니다" : "상태 알 수 없음"),
        note(signedOut ? "질문을 보내거나 검토를 요청하려면 로그인하세요." :
          missing ? "질문 또는 검토를 사용하려면 Codex CLI를 설치하세요." : "상태를 새로고침하여 Codex를 다시 확인하세요."), refresh];
      if (signedOut || missing) items.push(option("Codex 사용 불가", unavailable));
      page({ view: "auth", title: "Codex 로그인 상태", items, back: more,
        primary: signedOut ? ["Codex 로그인", () => check("auth-start")] : undefined });
    }
    return check();
  }

  function documentChanged() {
    ready(false);
    updateReady();
    const path = getDocument()?.path;
    const key = keyFor(path, selected.id, null);
    if (laneRequests(key).length && visible()) showLane({ key, path, expert: selected }, true);
  }

  function askSelected() { return ask(laneView?.context.thread); }
  function reviewSelected() {
    const thread = laneView?.context.thread;
    return review(thread, thread?.turns.filter(isReview).at(-1));
  }

  return { reset, ready, documentChanged, refreshProvider, ask: withRequests(askSelected), review: withRequests(reviewSelected), pickSpecialist, pickReferences, more: withRequests(openMore), suspend, resume,
    showHistoryWarning,
    deciding: () => false, active: () => !panel.hidden, conversing: () => Boolean(laneView) };
}
