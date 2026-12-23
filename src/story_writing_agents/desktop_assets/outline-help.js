"use strict";

function createOutlineHelp({ element, button, request, editorBuffer, replaceEditorBuffer, report, reportHistoryWarning, updateControls }) {
  const dialog = element("outline-help");
  const draft = element("outline-draft");
  const original = element("outline-original");
  const originalSource = element("outline-original-source");
  const reply = element("outline-reply");
  const status = element("outline-status");
  const chooser = element("outline-preset");
  const presetFields = element("outline-preset-fields");
  const answers = element("outline-answers");
  const todoList = element("outline-todo-list");
  const workingArea = element("outline-working-area");
  const sectionReview = element("outline-section-review");
  const sectionToggle = element("outline-section-toggle");
  const sectionContent = element("outline-section-content");
  const sectionList = element("outline-section-states");
  const sectionDetail = element("outline-assessment-detail");
  const decisionReason = element("outline-todo-decision-reason");
  const controls = Object.fromEntries(
    [...dialog.querySelectorAll("[data-outline-action]")].map(control => [control.dataset.outlineAction, control])
  );
  const views = [...dialog.querySelectorAll("[data-outline-view]")];
  const compareButtons = [...dialog.querySelectorAll("[data-outline-compare]")];
  const recoverySources = [...dialog.querySelectorAll("[data-outline-recovery-source]")];
  const recoveryChoices = [...dialog.querySelectorAll("[data-outline-recovery-choice]")];
  const compact = window.matchMedia("(max-width: 900px)");
  const presetLabels = { novel: "소설", essay: "에세이", commentary: "논평" };
  const sectionLabels = {
    overall: "전체 개요", intent: "주제 및 기획 의도", characters: "주요 인물", plot: "줄거리 전개",
    ending: "결말", world: "세계관 개요", experience: "경험 또는 관찰",
    reflection: "성찰", issue: "쟁점", claim: "주장", evidence: "근거",
    background: "배경", analysis: "분석", implications: "시사점"
  };
  const writingLabels = {
    unwritten: "미작성", evaluation_needed: "평가 필요", in_progress: "작성 중",
    required_deferred: "필수 작업 보류 중", required_met: "필수 충족 · 개선 가능",
    complete: "완료"
  };
  const compactWritingLabels = { required_deferred: "필수 보류", required_met: "개선 가능" };
  const needLabels = { required: "필수", conditional: "조건부 필수", optional: "선택" };
  const compactNeedLabels = { conditional: "조건부" };
  const todoLabels = { open: "미완료", deferred: "보류", completed: "완료됨", excluded: "제외", withdrawn: "철회" };
  const actionLabels = { start: "시작", complete: "완료", defer: "보류", exclude: "제외", reopen: "다시 열기",
    keep_detail: "세부 내용 유지", omit_optional: "선택 사항 생략" };
  const providerActions = new Set(["guide", "propose", "reevaluate", "start-todo", "discuss", "follow-up", "resume-work", "confirm-completion", "add", "transform"]);
  const automaticWrites = new Set(["add", "transform"]);
  const evaluations = new Set(["reevaluate", "confirm-completion", "transform"]);
  const histories = new Map();
  const documentPanel = element("outline-document-panel");
  const overlay = element("outline-evaluation-overlay");
  const composerPending = element("outline-composer-pending");
  const transcript = element("outline-transcript");
  const guideScroll = element("outline-guide-scroll");
  let wasProtected = false;
  let current;

  const call = (operation, args = {}) => request("editor-outline", { operation, arguments: args });
  const live = s => current === s;
  const writing = s => Boolean(s.view?.writing || automaticWrites.has(s.pending) || automaticWrites.has(s.action));
  const evaluating = s => Boolean(s.evaluating || s.view?.evaluating || evaluations.has(s.pending) ||
    evaluations.has(s.action) || (s.opening && s.view?.needs_initial_evaluation));
  const protectedDraft = s => writing(s) || evaluating(s);
  const pendingProvider = s => Boolean(s.pending || providerActions.has(s.action) ||
    (s.opening && s.view?.needs_initial_evaluation));
  const conflict = s => s.view?.recovery === "conflict";
  const busy = s => Boolean(!s.view || s.opening || s.action || s.loadingDraft || protectedDraft(s));
  const qualified = s => ({ revision: s.view.revision, state_revision: s.view.state_revision });
  const sectionState = (s, key) => s.view?.section_states?.find(item => item.section === key);
  const sectionName = (s, key) => {
    if (!s.view?.structured && Object.hasOwn(sectionLabels, key)) return sectionLabels[key];
    return sectionState(s, key)?.label || s.scopeLabels.get(key) || sectionLabels[key] || key || "";
  };
  const sectionDeferred = (s, key) => Boolean(sectionState(s, key)?.deferred || s.view?.deferred.includes(key));
  const remaining = todo => todo.status === "open" || todo.status === "deferred";
  const evidenceText = (s, evidence) => Array.isArray(evidence)
    ? evidence.map(item => "근거 · " + sectionName(s, item.section) + ": " + item.quote).join("\n")
    : evidence ? "근거: " + evidence : "";
  const put = (id, text) => {
    const item = element(id);
    if (item.textContent !== (text || "")) item.textContent = text || "";
    item.hidden = !text;
  };
  const node = (tag, content, className) => {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (content) item.textContent = content;
    return item;
  };

  function proposalCurrent(s, id = s.view?.proposed_edit?.id) {
    const proposal = s.view?.proposed_edit;
    return Boolean(proposal && proposal.id === id && !s.dirty && !s.edit && !conflict(s) &&
      proposal.basis_revision === s.view.revision && proposal.basis_sha256 === s.view.draft_sha256);
  }

  function countsText(counts, { compact = false, includeZero = false, related } = {}) {
    const values = [["필수", counts.required_remaining], ["개선", counts.improvement_remaining],
      ["보류", counts.deferred_remaining]];
    if (related !== undefined) values.push(["관련", related]);
    return values.filter(([, count]) => includeZero || count)
      .map(([label, count]) => label + " " + count + (compact ? "" : "건")).join(" · ");
  }

  function sectionStatus(s, item, currentEvaluation) {
    const state = item.content_status !== "present" ? "unwritten" :
      currentEvaluation ? item.status : "evaluation_needed";
    const legacyNeed = item.required === true ? "required" : item.required === false ? "optional" : undefined;
    const need = item.need || legacyNeed;
    const fullState = writingLabels[state] || writingLabels.evaluation_needed;
    const parts = [
      needLabels[need] && [compactNeedLabels[need] || needLabels[need], needLabels[need]],
      [compactWritingLabels[state] || fullState, fullState],
      item.deferred && state !== "required_deferred" && ["보류", "작성 보류"],
      item.actual_required_unmet && ["필수 미충족", "필수 내용 미충족"],
      item.local_incomplete && ["기록 미완", "선택 기록 세부 내용 미완료"],
      item.optional_action === "reopen" && ["의도적 생략", "의도적 작성 생략"]
    ].filter(Boolean);
    const related = (s.view.todos || []).filter(todo => item.related_todo_ids?.includes(todo.id) && remaining(todo)).length;
    return {
      compact: [...parts.map(([label]) => label), countsText(item.counts, { compact: true, related })].filter(Boolean).join(" · "),
      full: [...parts.map(([, label]) => label), countsText(item.counts, { related })].filter(Boolean).join(" · ")
    };
  }

  function visibleTodos(s) {
    return (s.view?.todos || []).filter(todo => s.showResolved || remaining(todo));
  }

  function selectTodo(s, identity, focus = false) {
    if (s.selectedTodoId !== identity) {
      s.selectedTodoId = identity;
      s.reasonOpen = false;
      decisionReason.value = "";
    }
    render(s);
    if (focus) todoList.querySelectorAll("[data-outline-todo-id]").forEach(row => {
      if (row.dataset.outlineTodoId === identity) row.focus();
    });
  }

  function renderTodos(s) {
    const visible = visibleTodos(s);
    const selected = visible.find(todo => todo.id === s.selectedTodoId);
    const listKey = JSON.stringify([s.todoSignature, s.sectionSignature, s.labelSignature, s.showResolved,
      s.selectedTodoId, evaluating(s), s.view?.evaluation_state]);
    if (listKey !== s.todoListKey) {
      s.todoListKey = listKey;
      const active = document.activeElement?.dataset.outlineTodoId;
      const groups = new Map();
      for (const todo of visible) {
        if (!groups.has(todo.scope)) groups.set(todo.scope, []);
        groups.get(todo.scope).push(todo);
      }
      const rows = [];
      const scopeOrder = s.view?.structured ? (s.view.section_states || []).map(item => item.section) : Object.keys(sectionLabels);
      for (const scope of new Set(["overall", ...scopeOrder, ...groups.keys()])) {
        const todos = groups.get(scope);
        if (!todos?.length) continue;
        const group = node("section", null, "outline-todo-group");
        group.toggleAttribute("data-selected", todos.some(todo => todo.id === s.selectedTodoId));
        const activeTodos = todos.filter(remaining);
        const required = activeTodos.filter(todo => todo.importance === "required").length;
        const improvements = activeTodos.length - required;
        const held = activeTodos.filter(todo => todo.status === "deferred").length;
        const count = countsText({
          required_remaining: required, improvement_remaining: improvements, deferred_remaining: held
        });
        group.append(node("h4", sectionName(s, scope) + (scope !== "overall" && count ? " · " + count : "")));
        if (scope === "overall" && count) {
          const summary = node("p", count);
          summary.toggleAttribute("data-held", held > 0);
          group.append(summary);
        }
        for (const todo of todos) {
          const importance = todo.importance === "required" ? "필수" : "개선";
          const row = button(todo.task + " · " + importance + " · " + todoLabels[todo.status], () => selectTodo(s, todo.id, true), "quiet outline-todo-row");
          row.dataset.outlineTodoId = todo.id;
          row.dataset.importance = todo.importance;
          row.setAttribute("aria-pressed", String(todo.id === s.selectedTodoId));
          row.toggleAttribute("data-held", todo.status === "deferred");
          group.append(row);
        }
        rows.push(group);
      }
      if (!rows.length) rows.push(node("p", evaluating(s) ? "평가 대기 중입니다." :
        s.view?.evaluation_state !== "current" ? "평가가 필요합니다." : "남은 작업이 없습니다.", "outline-todo-empty"));
      todoList.replaceChildren(...rows);
      if (active) {
        [...todoList.querySelectorAll("[data-outline-todo-id]")].find(row => row.dataset.outlineTodoId === active)?.focus();
      }
    }
    element("outline-todo-details").hidden = !selected;
    controls["show-resolved"].textContent = s.showResolved ? "해결된 항목 숨기기" : "해결된 항목 표시";
    controls["show-resolved"].setAttribute("aria-pressed", String(s.showResolved));
    controls["show-resolved"].disabled = !s.view;
    if (!selected) return;
    put("outline-todo-reason", "이유: " + selected.reason);
    put("outline-todo-evidence", evidenceText(s, selected.evidence));
    put("outline-todo-related", selected.related_sections?.length ?
      "관련:" + selected.related_sections.map(key => sectionName(s, key)).join(", ") : "");
    const reconsider = selected.reopen_suggestion;
    put("outline-todo-reconsideration", reconsider ?
      ["재검토: " + reconsider.reason, evidenceText(s, reconsider.evidence)].filter(Boolean).join("\n") : "");
    const decision = selected.author_decision;
    controls["todo-reason"].textContent = "작가 결정: " + (decision ?
      (actionLabels[decision.action] || todoLabels[decision.action] || decision.action) + (decision.reason ? " · " + decision.reason : "") : "없음");
    controls["todo-reason"].setAttribute("aria-expanded", String(s.reasonOpen));
    controls["todo-reason"].title = "다음 결정의 이유 추가 (선택)";
    controls["todo-reason"].disabled = busy(s) || conflict(s);
    decisionReason.hidden = !s.reasonOpen;
    decisionReason.disabled = busy(s) || conflict(s);
    const actions = element("outline-todo-actions");
    const actionKey = JSON.stringify([selected.id, selected.actions]);
    if (actionKey !== s.todoActionKey) {
      s.todoActionKey = actionKey;
      actions.replaceChildren(...selected.actions.map(action => {
        const control = button(actionLabels[action], () => {
          if (action === "start") perform("start-todo", { todo_id: selected.id });
          else perform("decide-todo", { todo_id: selected.id, action, reason: decisionReason.value.trim() || null });
        }, action === "start" ? "primary" : "");
        control.dataset.outlineTodoAction = action;
        return control;
      }));
    }
    for (const control of actions.querySelectorAll("button")) {
      control.disabled = busy(s) || conflict(s) || (control.dataset.outlineTodoAction === "start" && Boolean(s.pending));
    }
  }

  const sectionControlSelector = "[data-outline-section], [data-outline-group-toggle]";
  const sectionControls = () => [...sectionList.querySelectorAll(sectionControlSelector)];

  function sectionControlId(control) {
    if (!control) return undefined;
    return control.dataset.outlineGroupToggle !== undefined
      ? "group:" + control.dataset.outlineGroupToggle : "section:" + control.dataset.outlineSection;
  }

  function sectionRow(key) {
    return sectionControls().find(row => row.dataset.outlineSection === key);
  }

  function sectionTabStop(row) {
    const previous = sectionList.querySelector('[tabindex="0"]');
    if (previous && previous !== row) previous.tabIndex = -1;
    row.tabIndex = 0;
  }

  function focusedSectionRow() {
    const row = document.activeElement;
    return sectionList.contains(row) && row?.matches(sectionControlSelector) ? row : null;
  }

  function sectionRowVisible(row) {
    if (!row || !sectionList.clientHeight) return false;
    const viewport = sectionList.getBoundingClientRect();
    const bounds = row.getBoundingClientRect();
    return bounds.bottom > viewport.top && bounds.top < viewport.bottom;
  }

  function revealSectionRow(row) {
    if (!row || !sectionList.clientHeight) return;
    const viewport = sectionList.getBoundingClientRect();
    const bounds = row.getBoundingClientRect();
    // For rows taller than the viewport, align the nearest edge instead of
    // repeatedly trying to expose the entire row.
    const taller = bounds.height > viewport.height;
    const top = bounds.top - viewport.top;
    const bottom = bounds.bottom - viewport.bottom;
    if (taller ? top > 0 : top < 0) sectionList.scrollTop += top;
    else if (taller ? bottom < 0 : bottom > 0) sectionList.scrollTop += bottom;
  }

  let sectionViewport;
  function rememberSectionViewport() {
    const row = focusedSectionRow();
    sectionViewport = {
      width: sectionList.clientWidth, height: sectionList.clientHeight,
      row, visible: sectionRowVisible(row)
    };
  }

  function sectionViewportChanged() {
    return !sectionViewport || sectionList.clientWidth !== sectionViewport.width ||
      sectionList.clientHeight !== sectionViewport.height;
  }

  function focusSection(s, key) {
    if (!live(s) || sectionReview.hidden || sectionContent.hidden || protectedDraft(s)) return;
    s.selectedSection = key;
    s.requestedSection = key;
    s.caretRequested = false;
    s.targetSerial++;
    s.reader = "draft";
    s.pane = "draft";
    render(s);
    const row = sectionRow(key);
    if (row) sectionTabStop(row);
    const section = s.view?.sections?.find(item => item.key === key);
    if (!section || !s.draftLoaded || s.loadedRevision !== s.view.revision || s.dirty || s.edit ||
        draft.hidden || draft.readOnly || protectedDraft(s)) {
      row?.focus();
      return;
    }
    const caret = normalizeLineEndings([...s.raw].slice(0, section.start).join("")).length;
    draft.focus();
    draft.setSelectionRange(caret, caret);
  }

  function sectionHierarchy(items, structured) {
    const memberships = new Map();
    const groups = new Map();
    if (!structured) return { memberships, groups };
    const byKey = new Map(items.map(item => [item.section, item]));
    for (const item of items) {
      if (item.parent == null || item.section === "overall") continue;
      let ancestor = item;
      let depth = 0;
      const seen = new Set();
      // Only a complete, acyclic parent chain to a non-overall root
      // establishes membership. Unresolved items remain selectable on their own.
      while (ancestor?.parent != null && ancestor.section !== "overall" && !seen.has(ancestor.section)) {
        seen.add(ancestor.section);
        ancestor = byKey.get(ancestor.parent);
        depth++;
      }
      if (!ancestor || ancestor.parent != null || ancestor.section === "overall") continue;
      const root = ancestor.section;
      memberships.set(item.section, { root, depth });
      if (!groups.has(root)) groups.set(root, []);
      groups.get(root).push(item);
    }
    return { memberships, groups };
  }

  function ownSectionName(s, item, grouped) {
    const full = sectionName(s, item.section);
    if (!grouped) return full;
    // A record's full bridge label may omit the record-group name. The
    // stable record identity contains its exact title (JSON Pointer escaping).
    const record = /^[^/]+\/r:[^/:]+:([^/]+)$/.exec(item.section);
    if (record) return record[1].replaceAll("~1", "/").replaceAll("~0", "~");
    const prefix = sectionName(s, item.parent) + " › ";
    return full.startsWith(prefix) ? full.slice(prefix.length) : full;
  }

  function createSectionRow(s, item, currentEvaluation, membership) {
    const row = button("", () => focusSection(s, item.section), "quiet outline-section-row");
    row.dataset.outlineSection = item.section;
    row.dataset.outlineDepth = String(membership?.depth || 0);
    row.style.setProperty("--outline-section-depth", row.dataset.outlineDepth);
    if (membership) row.dataset.outlineGroup = membership.root;
    row.dataset.state = currentEvaluation ? item.status : "evaluation_needed";
    const unwritten = item.content_status !== "present";
    row.toggleAttribute("data-unwritten", unwritten);
    row.setAttribute("aria-pressed", String(item.section === s.selectedSection));
    row.tabIndex = -1;
    const labels = sectionStatus(s, item, currentEvaluation);
    row.setAttribute("aria-label", sectionName(s, item.section) + " · " + labels.full);
    row.append(node("span", ownSectionName(s, item, Boolean(membership)), "outline-section-name"),
      node("span", labels.compact, "outline-section-state"));
    return row;
  }

  function createSectionGroupToggle(s, item, count) {
    const open = s.expandedSectionGroups.has(item.section);
    const control = button("", () => {
      if (!live(s) || sectionReview.hidden || sectionContent.hidden || protectedDraft(s)) return;
      if (s.expandedSectionGroups.has(item.section)) s.expandedSectionGroups.delete(item.section);
      else s.expandedSectionGroups.add(item.section);
      render(s);
    }, "quiet outline-section-group-toggle");
    control.dataset.outlineGroupToggle = item.section;
    control.tabIndex = -1;
    control.setAttribute("aria-expanded", String(open));
    control.setAttribute("aria-label", sectionName(s, item.section) + (open ? " 접기" : " 펼치기 (하위 항목 " + count + "개)"));
    const chevron = node("span", open ? "▾" : "▸");
    chevron.setAttribute("aria-hidden", "true");
    control.append(chevron);
    if (!open) control.append(node("span", count + "개"));
    return control;
  }

  function groupFocusIds(control) {
    const root = control?.dataset.outlineGroup || control?.dataset.outlineGroupToggle;
    return root === undefined ? [] : ["group:" + root, "section:" + root];
  }

  function renderSectionList(s, currentEvaluation) {
    const listKey = () => JSON.stringify([s.sectionSignature, s.todoSignature, s.selectedSection,
      currentEvaluation, [...s.expandedSectionGroups]]);
    if (listKey() === s.sectionListKey) return;
    const items = s.view?.section_states || [];
    const { memberships, groups } = sectionHierarchy(items, s.view?.structured);
    for (const root of s.expandedSectionGroups) {
      if (!groups.has(root)) s.expandedSectionGroups.delete(root);
    }
    s.sectionListKey = listKey();

    const activeRow = focusedSectionRow();
    const active = sectionControlId(activeRow);
    const revealActive = sectionRowVisible(activeRow) || (sectionViewportChanged() &&
      sectionViewport?.row === activeRow && sectionViewport.visible);
    const previousTabStop = sectionList.querySelector('[tabindex="0"]');
    const selectedGroup = memberships.get(s.selectedSection)?.root;
    const focusIds = [active, ...groupFocusIds(activeRow), "section:" + s.selectedSection,
      "group:" + selectedGroup, sectionControlId(previousTabStop), ...groupFocusIds(previousTabStop)];
    const scrollTop = sectionList.scrollTop;
    const visible = [];
    for (const item of items) {
      if (memberships.has(item.section)) continue;
      const row = createSectionRow(s, item, currentEvaluation);
      const descendants = groups.get(item.section);
      if (!descendants) {
        visible.push(row);
        continue;
      }
      const group = node("div", undefined, "outline-section-group");
      group.append(row, createSectionGroupToggle(s, item, descendants.length));
      visible.push(group);
      if (s.expandedSectionGroups.has(item.section)) {
        for (const child of descendants) {
          visible.push(createSectionRow(s, child, currentEvaluation, memberships.get(child.section)));
        }
      }
    }
    sectionList.replaceChildren(...visible);
    const controls = sectionControls();
    const row = focusIds.map(id => controls.find(control => sectionControlId(control) === id)).find(Boolean) || controls[0];
    if (row) sectionTabStop(row);
    sectionList.scrollTop = scrollTop;
    if (active && sectionContent.getClientRects().length && !sectionContent.closest("[inert]")) {
      (row || sectionToggle).focus({ preventScroll: true });
      if (row && (revealActive || sectionControlId(row) !== active)) revealSectionRow(row);
      rememberSectionViewport();
    }
  }

  function renderSections(s, currentEvaluation) {
    renderSectionList(s, currentEvaluation);
    const selected = sectionState(s, s.selectedSection);
    const assessment = s.view?.assessment?.find(item => item.section === s.selectedSection);
    const detail = sectionDetail;
    const relatedIds = selected?.related_todo_ids || [];
    const related = (s.view?.todos || []).filter(todo => remaining(todo) &&
      (relatedIds.includes(todo.id) || (s.view.structured && todo.scope === s.selectedSection)));
    const assessmentKey = JSON.stringify([selected, assessment, currentEvaluation, s.view?.evaluation?.overall_observation, related]);
    if (assessmentKey !== s.assessmentKey) {
      s.assessmentKey = assessmentKey;
      const sameSection = s.assessmentSection === s.selectedSection;
      const scrollTop = sameSection ? detail.scrollTop : 0;
      if (!sameSection) s.assessmentScroll = 0;
      const hadFocus = detail.contains(document.activeElement);
      s.assessmentSection = s.selectedSection;
      const children = [];
      if (selected) {
        children.push(node("strong", sectionName(s, selected.section)),
          node("p", sectionStatus(s, selected, currentEvaluation).full, "outline-section-detail-status"));
      }
      if (s.view?.structured && selected?.rule) {
        if (!assessment?.reason?.startsWith(selected.rule)) children.push(node("p", selected.rule));
        if (selected.actual_required_unmet) children.push(node("p", "필수 내용이 아직 충족되지 않았습니다."));
        if (selected.local_incomplete) children.push(node("p", "선택 기록의 세부 내용이 아직 완성되지 않았습니다."));
        if (selected.optional_action) {
          const omitted = selected.optional_action === "reopen";
          const control = button(omitted ? "선택 항목 작성 다시 시작" : "선택 항목 작성 생략", () =>
            perform("decide-optional", { section: selected.section, action: selected.optional_action }), "quiet");
          control.dataset.outlineOptionalAction = selected.optional_action;
          children.push(control);
        }
      }
      if (assessment) {
        const heading = currentEvaluation ? "평가" : "이전 평가";
        children.push(node("strong", selected ? heading : sectionName(s, assessment.section) + " · " + heading));
        children.push(node("p", assessment.reason));
        if (assessment.evidence) children.push(node("p", "근거: " + assessment.evidence));
      }
      for (const todo of related) {
        const scope = sectionName(s, todo.scope) + (todo.scope === "overall" ? " TODO" : "");
        const link = button(scope + " · " + todo.task, () => {
          s.todosOpen = true;
          s.pane = "todo";
          selectTodo(s, todo.id, true);
        }, "quiet");
        children.push(link);
      }
      if (s.view?.evaluation?.overall_observation) {
        children.push(node("strong", currentEvaluation ? "전체 개요 검토" : "이전 전체 개요 검토"));
        children.push(node("p", s.view.evaluation.overall_observation));
      }
      detail.replaceChildren(...children);
      detail.hidden = !s.selectedSection || !detail.childElementCount;
      detail.scrollTop = scrollTop;
      if (hadFocus && sectionContent.getClientRects().length && !sectionContent.closest("[inert]")) {
        const destination = detail.hidden ? sectionList.querySelector('[tabindex="0"]') || sectionToggle : detail;
        destination.focus();
      }
    }
    detail.querySelectorAll("[data-outline-optional-action]").forEach(control => {
      control.disabled = busy(s) || conflict(s);
    });
    detail.hidden = !s.selectedSection || !detail.childElementCount;
  }

  function renderContext(s) {
    const key = s.contextSignature;
    if (key === s.contextKey) return;
    s.contextKey = key;
    const context = s.view?.working_context;
    const sections = [];
    const add = (title, content) => {
      if (!content.length) return;
      const section = node("section");
      section.append(node("h4", title), ...content);
      sections.push(section);
    };
    if (context?.intent) add("의도", [node("p", context.intent)]);
    for (const [status, title] of [["confirmed", "확정됨"], ["pending", "미확정"], ["rejected", "거절됨"]]) {
      const items = (context?.ideas || []).filter(idea => idea.status === status);
      add(title, items.map(idea => {
        const item = node("div");
        item.append(node("p", idea.text), node("small", idea.reason));
        if (idea.author_evidence) item.append(node("p", "작가 근거: " + idea.author_evidence, "outline-context-evidence"));
        return item;
      }));
    }
    add("미해결 질문", (context?.open_questions || []).map(question => node("p", question)));
    if (context?.next_direction) add("다음 방향", [node("p", context.next_direction)]);
    if (!sections.length) sections.push(node("p", "아직 작업 맥락이 없습니다."));
    element("outline-context-content").replaceChildren(...sections);
  }

  function taskLabel(s) {
    const action = s.pending || s.action;
    if (s.action === "interrupt") return "플롯 설계 요청 중단 중";
    if (action === "transform") return "전체 개요 변환 중";
    if (action === "add") return "전체 개요 업데이트 중";
    if (action === "propose") return evaluating(s) ? "수정 제안을 위한 개요 평가 중" : "수정 제안 준비 중";
    if (action === "reevaluate" && !s.initialEvaluationActive) return "전체 개요 재평가 중";
    if (evaluating(s)) return "전체 개요 평가 중";
    return "플롯 설계 응답 준비 중";
  }

  function progressTime(s) {
    const seconds = s.progress?.elapsed_seconds ?? Math.floor((performance.now() - (s.startedAt || performance.now())) / 1000);
    return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
  }

  function plotCard(who, text, state, style) {
    const card = node("article", undefined, "advice-message " + style);
    const header = node("div", undefined, "advice-message-header");
    header.append(node("strong", who), node("span", state || "", state === "✓ 전송됨" ? "sent-status" : ""));
    card.append(header, node("p", text, "advice-copy"));
    return card;
  }

  function drawTranscript(s) {
    const signature = JSON.stringify(s.turns);
    if (s.transcriptSignature === signature && !(s.scrollResult && guideScroll.clientHeight)) return;
    const top = s.transcriptSignature ? guideScroll.scrollTop : 0;
    let resultCard;
    transcript.replaceChildren();
    for (const turn of [...s.turns].reverse()) {
      if (turn.text) {
        const state = turn.accepted ? "✓ 전송됨" : turn.state === "sending" ? "전송 중…" :
          turn.state === "waiting" ? "전송 확인되지 않음" : turn.state === "completed" ? "완료됨" : "확인되지 않음";
        const card = plotCard("나", turn.text, state, "author");
        card.dataset.state = turn.state;
        transcript.append(card);
      }
      if (turn.response) {
        const card = plotCard("플롯 및 구성 설계", turn.response, "", "agent");
        transcript.append(card);
        if (turn === s.scrollResult) resultCard = card;
      }
      if (turn.error) {
        const card = node("p", turn.error, "error");
        transcript.append(card);
        if (turn === s.scrollResult) resultCard = card;
      }
    }
    guideScroll.scrollTop = top;
    if (resultCard && guideScroll.clientHeight) {
      guideScroll.scrollTop += resultCard.getBoundingClientRect().top - guideScroll.getBoundingClientRect().top;
      s.scrollResult = undefined;
    }
    s.transcriptSignature = signature;
  }

  async function loadDialogue(s) {
    if (!s.historyGroup || histories.has(s.historyGroup)) return;
    const group = s.historyGroup;
    const previous = [];
    let before = null;
    try {
      do {
        const data = await request("editor-outline-dialogue", { group_id: group, before });
        if (!live(s) || s.historyGroup !== group) return;
        previous.push(...(data.turns || []));
        before = data.next_cursor;
      } while (before);
      s.turns.unshift(...previous.reverse());
      histories.set(group, s.turns);
      render(s);
    } catch (_) {
      // Passive history is optional and must not obstruct the working draft.
      if (live(s)) histories.set(group, s.turns);
    }
  }

  function beginTurn(s, operation, args) {
    if (!providerActions.has(operation)) return;
    s.startedAt = performance.now();
    const text = args.answer ?? args.request ?? args.topic ?? null;
    s.currentTurn = { text, response: null, accepted: false, state: "sending", operation, answerCount: s.view.answers.length };
    s.accepted = false;
    s.turns.push(s.currentTurn);
    if (text !== null) {
      reply.value = "";
      guideScroll.scrollTop = 0;
    }
  }

  function finishTurn(s, result) {
    const turn = s.currentTurn;
    if (!turn) return;
    const settled = result.settled_request;
    const matchingSettlement = Boolean(turn.id && settled?.request_id === turn.id);
    if (result.pending && !matchingSettlement) {
      if (!result.request_id || (turn.id && turn.id !== result.request_id)) return;
      turn.id = result.request_id;
      turn.accepted ||= result.accepted === true;
      turn.state = turn.accepted ? "waiting" : "sending";
      return;
    }
    if (!matchingSettlement) return;
    turn.accepted ||= settled.accepted === true;
    turn.state = settled.error || result.error ? "failed" : "completed";
    turn.error = settled.error || result.error || null;
    // Only this request's successful, displayed guidance is a response.
    if (turn.state === "completed" && !["add"].includes(turn.operation)) {
      const guidance = s.view.guidance;
      if (guidance) turn.response = [guidance.message, guidance.question].filter(Boolean).join("\n");
    }
    if (turn.state === "failed" && turn.text && !reply.value && s.view.answers.length <= turn.answerCount) {
      reply.value = turn.text;
    }
    if (turn.state === "completed" && s.requestEdit) s.requestEdit = false;
    if (turn.response || turn.error) s.scrollResult = turn;
    s.currentTurn = undefined;
    s.initialEvaluationActive = false;
    if (result.pending && result.request_id !== turn.id) {
      beginTurn(s, result.pending, {});
      finishTurn(s, result);
    }
  }

  function render(s) {
    const view = s.view;
    const locked = busy(s);
    const reviewing = locked || Boolean(s.pending);
    const evaluation = evaluating(s);
    const protectedTarget = protectedDraft(s);
    const waiting = pendingProvider(s);
    const recovering = conflict(s);
    const opened = Boolean(view?.preview_open);
    const loaded = s.draftLoaded && s.loadedRevision === view?.revision;
    const fresh = view?.evaluation_state === "current" && !s.dirty && !s.edit && !recovering;
    const currentStatus = fresh ? view.status : "evaluation_needed";
    const intro = Boolean(view?.blank && !opened && !view.can_preview && !recovering && s.pane === "guide");
    const currentProposal = proposalCurrent(s);
    const proposal = view?.proposed_edit || s.lastProposal;
    const presetNeeded = Boolean(view?.blank && !view.preset && !opened && view.can_preview && !recovering);
    const draftPrompt = element("outline-draft-prompt");
    const conversion = element("outline-conversion");
    const chooseInDraft = presetNeeded && (!compact.matches || s.pane === "draft");
    const presetPanel = chooseInDraft ? draftPrompt : conversion;
    if (presetFields.parentElement !== presetPanel) presetPanel.insertBefore(presetFields, presetPanel.lastElementChild);

    dialog.dataset.pane = s.pane;
    dialog.dataset.view = s.pane; // existing shortcut observer reacts to pane changes
    dialog.dataset.todos = s.todosOpen ? "open" : "closed";
    dialog.dataset.recovery = view?.recovery || "ready";
    dialog.toggleAttribute("data-intro", intro);
    put("outline-writing-status", recovering ? "복구 필요" :
      view?.structured && view.evaluation_state === "insufficient" ? "평가 미완료 · 평가 필요" :
      writingLabels[currentStatus] || writingLabels.evaluation_needed);
    if (view) {
      const count = countsText(view, { includeZero: true }) +
        (view.structured && view.actual_required_unmet ? " · 필수 내용 미충족" : "");
      put("outline-counts", count + (!fresh && view.evaluation ? " · 이전 검토" : ""));
    } else put("outline-counts", "");
    controls["toggle-todo"].textContent = s.todosOpen ? "할 일 숨기기" : "할 일 표시";
    controls["toggle-todo"].setAttribute("aria-expanded", String(s.todosOpen));
    controls["toggle-todo"].disabled = !view || recovering;
    for (const control of views) {
      control.disabled = !view || recovering;
      control.setAttribute("aria-pressed", String(control.dataset.outlineView === s.pane));
    }

    const draftReader = s.reader === "draft";
    const isContext = s.reader === "context";
    const isOriginal = s.reader === "original";
    const isComparison = s.reader === "comparison";
    put("outline-document-title", recovering ? "개요 복구" : isContext ? "작업 맥락" :
      isComparison ? "제안 비교" : isOriginal ? "원본 개요" : "작업 중인 개요");
    const storageWarning = s.recoveryWarning || s.reviewWarning;
    put("outline-draft-status", recovering ? "" : isContext ? "" : isComparison ?
      (s.comparison?.stale ? "이전 제안 · 초안 변경됨" : "읽기 전용 · 초안 변경은 명시적으로 적용") :
      isOriginal ? "읽기 전용" :
      (view?.restored_work ? "복원된 임시 초안" : "임시 초안") +
        (storageWarning ? " · 저장 상태 확인 필요" : s.dirty || s.edit ? " · 로컬 변경 사항 보존 중…" : " · 자동 보존") + " · 편집기에서 저장");
    const reviewFocused = sectionReview.contains(document.activeElement);
    workingArea.hidden = !draftReader || recovering;
    const sectionCount = view?.section_states?.length || 0;
    const hasSections = draftReader && !recovering && sectionCount > 0;
    sectionReview.hidden = !hasSections;
    sectionContent.hidden = !s.sectionsExpanded;
    const sectionLabel = "항목 상태 " + (s.sectionsExpanded ? "숨기기" : "표시") + " (" + sectionCount + ")";
    if (sectionToggle.textContent !== sectionLabel) sectionToggle.textContent = sectionLabel;
    sectionToggle.setAttribute("aria-expanded", String(s.sectionsExpanded));
    draft.hidden = !draftReader || !s.draftLoaded || recovering || !opened;
    draft.readOnly = !opened || !loaded || protectedTarget || s.loadingDraft || recovering ||
      ["apply", "apply-edit", "preview", "defer", "close", "discard", "resolve-recovery", "interrupt"].includes(s.action);
    draftPrompt.hidden = !draftReader || (opened && loaded) || recovering;
    draftPrompt.querySelector("p").textContent = opened ? "현재 작업 중인 개요를 불러오세요." : "전체 개요를 편집하려면 초안을 여세요.";
    controls.preview.textContent = opened ? "초안 다시 불러오기" : "초안 열기";
    controls.preview.hidden = !view || (opened ? loaded : !view.can_preview) || recovering;
    controls.preview.disabled = locked || s.dirty;
    if (reviewFocused && !hasSections && draftReader && !recovering && !protectedTarget && !draft.hidden) {
      draft.focus();
    }
    original.hidden = !(isOriginal || isComparison || recovering);
    originalSource.hidden = !isOriginal || !view?.has_conversion_original || recovering;
    element("outline-reader-controls").hidden = recovering || (!isOriginal && !isComparison);
    element("outline-comparison-controls").hidden = !isComparison || recovering;
    controls["return-draft"].disabled = !view || recovering;
    for (const control of compareButtons) {
      control.disabled = !s.comparison;
      control.setAttribute("aria-pressed", String(control.dataset.outlineCompare === s.comparisonSide));
    }
    element("outline-recovery").hidden = !recovering;
    element("outline-recovery-actions").hidden = !recovering;
    for (const control of recoverySources) {
      control.disabled = !view || s.loadingDraft || Boolean(s.action);
      control.setAttribute("aria-pressed", String(control.dataset.outlineRecoverySource === s.recoverySource));
    }
    for (const control of recoveryChoices) control.disabled = locked;
    element("outline-context").hidden = !isContext || recovering;
    controls["correct-context"].disabled = locked || recovering;

    const activeTodo = (view?.todos || []).find(todo => todo.id === view.current_todo_id);
    const recommended = (view?.todos || []).find(todo => todo.id === view.recommended_todo_id);
    const selectedFocus = view?.structured ? localFocus(s, true) : null;
    const focus = selectedFocus || s.pendingFocus || view?.current_section || activeTodo?.scope ||
      view?.guidance?.focus?.section || recommended?.scope;
    const focusDetail = s.guidance?.focus?.section === focus ? s.guidance?.focus?.detail : null;
    const focusLabel = selectedFocus ? "선택한 대상 · " :
      s.pendingFocus || view?.current_section || activeTodo || view?.guidance?.focus ? "현재 작업 · " : "권장 · ";
    put("outline-focus", focus ? focusLabel +
      [sectionName(s, focus), activeTodo?.scope === focus ? activeTodo.task : focusDetail].filter(Boolean).join(" › ") : "");
    drawTranscript(s);
    const guidanceText = [s.guidance?.message, s.guidance?.question].filter(Boolean).join("\n");
    const transcriptShowsGuidance = guidanceText && s.turns.some(turn => turn.response === guidanceText);
    put("outline-message", transcriptShowsGuidance ? "" : s.guidance?.message);
    put("outline-question", transcriptShowsGuidance ? "" : s.guidance?.question);
    put("outline-edit-label", currentProposal ? "수정 제안" : s.lastProposalState ||
      (proposal && (s.dirty || proposal.basis_sha256 !== view?.draft_sha256) ? "오래된 제안 · 초안 변경됨" : "이전 제안"));
    put("outline-edit-target", proposal?.section ?
      "대상 · " + sectionName(s, proposal.section) + (proposal.preset && !view?.preset ? " · " + presetLabels[proposal.preset] : "") : "");
    const matchingPreset = !proposal?.preset || view?.preset === proposal.preset ||
      (!view?.preset && chooser.value === proposal.preset);
    put("outline-edit-reason", proposal ? proposal.message + (currentProposal && !matchingPreset ?
      " 이 제안을 적용하려면 " + presetLabels[proposal.preset] + " 유형을 선택하세요." : "") : "");
    put("outline-edit-before", proposal?.original);
    put("outline-edit-after", proposal?.replacement);
    const proposalCard = element("outline-edit-review");
    proposalCard.hidden = !proposal || recovering;
    proposalCard.toggleAttribute("data-previous", !currentProposal);
    for (const action of ["apply-edit", "preview-edit", "discuss-edit", "reject-edit"]) {
      controls[action].hidden = !currentProposal || recovering;
      controls[action].disabled = locked || Boolean(s.pending) || recovering || (action === "apply-edit" && !matchingPreset);
    }
    // Preview is read-only, including during an exclusive automatic write.
    controls["preview-edit"].disabled = !currentProposal || recovering || s.opening || s.loadingDraft || Boolean(s.action);

    const change = !s.dirty && view?.switch_suggestion;
    put("outline-preset-reason", view?.preset_suggestion?.reason);
    put("outline-switch-reason", change?.reason);
    presetFields.hidden = !view || !(presetNeeded || s.showConversion) || recovering;
    conversion.hidden = recovering || !view || !(s.showConversion || (presetNeeded && !chooseInDraft));
    chooser.disabled = locked || recovering;
    controls.transform.hidden = !s.showConversion || !view || recovering;
    controls.transform.textContent = view?.blank ? "유형 사용" : "개요 변환";
    controls.transform.disabled = reviewing || recovering || !view?.can_preview || (!view?.blank && chooser.value === view?.preset);
    controls.keep.hidden = !change || recovering;
    controls.keep.disabled = locked || recovering;
    controls.switch.hidden = !change || recovering;
    controls.switch.disabled = reviewing || recovering;
    controls.switch.textContent = change ? "변경 대상: " + presetLabels[change.preset] : "유형 변경";

    reply.disabled = !view || recovering || waiting;
    reply.parentElement.hidden = waiting;
    reply.readOnly = reviewing;
    reply.placeholder = view?.blank && !view.answers.length ? "아이디어를 한 줄로 작성하세요" : "플롯 설계에 답변";
    put("outline-reply-label", s.requestEdit ? "내 수정 요청" : "내 답변");
    controls.guide.disabled = reviewing || recovering || (Boolean(view?.blank && !view.answers.length) && !reply.value.trim());
    controls.propose.hidden = !s.requestEdit || !opened || recovering || waiting;
    controls.propose.disabled = reviewing || recovering || !reply.value.trim();
    controls["toggle-answers"].hidden = !opened || !view?.answers?.length || recovering;
    controls["toggle-answers"].disabled = reviewing || recovering;
    controls["toggle-answers"].setAttribute("aria-expanded", String(s.showAnswers));
    element("outline-answer-picker").hidden = !opened || !s.showAnswers || !view?.answers?.length || recovering;
    controls.add.disabled = reviewing || recovering || !s.selected.size;
    for (const check of answers.querySelectorAll("input")) check.disabled = reviewing || recovering;

    const viewDisabled = !view || recovering;
    for (const action of ["working-context", "original", "more-original"]) controls[action].disabled = viewDisabled;
    for (const action of ["reevaluate", "more-reevaluate"]) controls[action].disabled = locked || recovering || Boolean(s.queuedReview);
    controls["choose-preset"].disabled = locked || recovering || (!view?.can_preview && view?.blank);
    controls["request-edit"].disabled = reviewing || recovering || !opened;
    controls.interrupt.hidden = !s.pending || !s.requestId;
    controls.interrupt.disabled = Boolean(s.action);
    const deferral = selectedFocus || view?.current_section || view?.guidance?.focus?.section;
    controls.defer.textContent = view?.structured && deferral ? "보류: " + sectionName(s, deferral) : "이 항목 보류";
    controls.defer.hidden = !opened || !deferral || deferral === "overall" || sectionDeferred(s, deferral) || recovering;
    controls.defer.disabled = locked || recovering;
    element("outline-deferred").querySelectorAll("button").forEach(control => { control.disabled = locked || recovering || !opened; });
    controls.more.disabled = !view || recovering;
    controls.more.setAttribute("aria-expanded", String(s.more && !recovering));
    element("outline-more-menu").hidden = !s.more || recovering;
    controls.discard.disabled = locked || recovering;
    element("outline-discard-confirmation").hidden = !s.confirmDiscard;
    controls["confirm-discard"].disabled = locked || recovering;
    controls.close.disabled = !view || s.opening || s.loadingDraft || (locked && !waiting);
    controls.close.textContent = waiting ? "편집기로 돌아가기" : "닫기";
    controls.apply.disabled = locked || !opened || !loaded || recovering || s.confirmDiscard;
    controls["retry-checkpoint"].hidden = recovering || !view || !(s.persistenceNotices || []).some(notice => notice.retryable);
    controls["retry-checkpoint"].disabled = locked || recovering;

    const observedActivity = writingProgressLabel(s.progress?.activity) || (s.progress?.reasoning_observed ? "추론 확인됨" : "");
    const observation = observedActivity ? " " + observedActivity + "." : "";
    element("editor-outline-pending-time").textContent = protectedTarget ? progressTime(s) : "";
    element("editor-outline-pending-reason").textContent = "요청이 끝나면 편집을 재개합니다." +
      (protectedTarget ? observation : "");
    renderWaitingSummary(element("editor-outline-pending-summary"), protectedTarget && waiting ? s.progress?.reasoning_summary : "");
    const showOverlay = protectedTarget && draftReader && !recovering;
    if (showOverlay && !documentPanel.hasAttribute("data-protected")) {
      s.documentTop = documentPanel.scrollTop;
      documentPanel.scrollTop = 0;
    }
    if (!showOverlay && documentPanel.hasAttribute("data-protected")) documentPanel.scrollTop = s.documentTop || 0;
    documentPanel.toggleAttribute("data-protected", showOverlay);
    for (const child of documentPanel.children) if (child !== overlay) child.inert = showOverlay;
    overlay.hidden = !showOverlay;
    if (showOverlay) {
      element("outline-evaluation-label").textContent = taskLabel(s);
      element("outline-evaluation-time").textContent = progressTime(s);
      element("outline-evaluation-reason").textContent = (evaluation ? "평가가 끝나면 편집을 재개합니다." :
        "개요 업데이트가 끝나면 편집을 재개합니다.") + observation;
      if (documentPanel.contains(document.activeElement) && document.activeElement !== overlay) controls.close.focus();
    }
    renderWaitingSummary(element("outline-evaluation-summary"), showOverlay && waiting ? s.progress?.reasoning_summary : "");
    composerPending.hidden = !waiting;
    if (waiting) {
      composerPending.dataset.state = s.accepted ? "waiting" : "sending";
      element("outline-composer-label").textContent = "플롯 및 구성 설계 · " + taskLabel(s);
      element("outline-composer-time").textContent = progressTime(s);
      element("outline-composer-reason").textContent = (evaluation ? "평가가 끝나면 플롯 설계에 질문하세요." :
        "이 요청이 끝나면 다음 메시지를 보내세요.") + observation;
      composerPending.querySelector(".waiting-track").hidden = Boolean(showOverlay && !intro && !documentPanel.hidden &&
        (!compact.matches || s.pane === "draft"));
      controls.guide.textContent = evaluation ? "평가 중…" : "답변 대기 중";
      controls.propose.textContent = "답변 대기 중";
    } else {
      controls.guide.textContent = "플롯 설계에 질문";
      controls.propose.textContent = "수정 요청";
    }
    renderWaitingSummary(element("outline-composer-summary"), waiting ? s.progress?.reasoning_summary : "");
    let info = s.error || (waiting ? "" : view?.notice);
    put(status.id, info);
    status.classList.toggle("error", Boolean(s.error && !protectedTarget));
    put("outline-review-warning", s.reviewWarning);
    put("outline-recovery-warning", s.recoveryWarning);
    put("outline-history-warning", s.historyWarning);
    if (protectedTarget) draft.setAttribute("aria-describedby", overlay.id);
    else draft.removeAttribute("aria-describedby");
    renderTodos(s);
    renderSections(s, fresh);
    renderContext(s);
    if (wasProtected !== protectedTarget) {
      wasProtected = protectedTarget;
      updateControls?.();
    }
  }

  function retainHistory(s, result) {
    const text = result.history_warning || result.historyWarning;
    if (text && !s.historyWarning?.includes(text)) {
      s.historyWarning = s.historyWarning ? s.historyWarning + " " + text : text;
    }
  }

  function retainPersistence(s, result) {
    if (Object.hasOwn(result, "review_warning")) s.reviewWarning = result.review_warning;
    if (Object.hasOwn(result, "recovery_warning")) s.recoveryWarning = result.recovery_warning;
    if (Object.hasOwn(result, "persistence_notices")) s.persistenceNotices = result.persistence_notices;
  }

  function snapshot(s, result) {
    retainHistory(s, result);
    const old = s.view;
    const view = result.outline;
    if (!view || (old && (view.revision < old.revision || view.state_revision < old.state_revision))) return false;
    if ((result.request_id && result.request_id === s.settledRequestId) ||
        (s.requestId && result.request_id !== s.requestId && result.settled_request?.request_id !== s.requestId)) return false;
    retainPersistence(s, result);
    s.view = view;
    for (const [key, label] of Object.entries(view.scope_labels || {})) s.scopeLabels.set(key, label);
    const known = new Set(["overall", ...view.section_states.map(item => item.section), ...view.sections.map(item => item.key)]);
    if ((!view.structured && old && old.current_section !== view.current_section) || !known.has(s.requestedSection)) {
      s.requestedSection = undefined;
    }
    if (!known.has(s.selectedSection)) s.selectedSection = undefined;
    if (view.structured && s.caretRequested && s.draftLoaded && s.loadedRevision === view.revision && !s.dirty) {
      s.selectedSection = draftFocus(s, true);
    }
    s.pending = result.pending;
    s.queuedReview = result.queued_review;
    s.requestId = s.pending ? result.request_id : undefined;
    if (result.settled_request) s.settledRequestId = result.settled_request.request_id;
    s.evaluating = Boolean(result.evaluating || view.evaluating);
    s.accepted = result.accepted === true;
    s.progress = s.pending ? result.progress : undefined;
    if (result.history_group_id && s.historyGroup !== result.history_group_id) {
      s.historyGroup = result.history_group_id;
      s.turns = histories.get(s.historyGroup) || [];
      s.transcriptSignature = undefined;
      s.scrollResult = undefined;
    }
    finishTurn(s, result);
    if (result.error) s.error = result.error;
    if (view.guidance) s.guidance = view.guidance;
    if (view.proposed_edit) {
      if (s.lastProposal?.id !== view.proposed_edit.id) s.lastProposalState = "";
      s.lastProposal = view.proposed_edit;
      s.lastProposalState = "";
    }
    if (s.comparison && (view.proposed_edit?.id !== s.comparison.id || view.draft_sha256 !== s.comparison.digest)) {
      s.comparison.stale = true;
    }
    if (!old || old.preset !== view.preset || old.preset_suggestion?.preset !== view.preset_suggestion?.preset) {
      chooser.value = view.preset || view.preset_suggestion?.preset || "novel";
    }
    const visible = visibleTodos(s);
    if (!visible.some(todo => todo.id === s.selectedTodoId)) {
      s.selectedTodoId = [view.current_todo_id, view.recommended_todo_id, visible[0]?.id]
        .find(id => visible.some(todo => todo.id === id));
      s.reasonOpen = false;
      decisionReason.value = "";
    }
    s.todoSignature = JSON.stringify(view.todos);
    s.sectionSignature = JSON.stringify([view.structured, view.section_states]);
    s.labelSignature = JSON.stringify(view.scope_labels);
    s.contextSignature = JSON.stringify(view.working_context);
    const answerKey = JSON.stringify(view.answers);
    if (answerKey !== s.answerKey) {
      s.answerKey = answerKey;
      const available = new Set(view.answers.map(answer => answer.id));
      s.selected = new Set([...s.selected].filter(id => available.has(id)));
      const fields = view.answers.map(answer => {
        const label = document.createElement("label");
        label.className = "editor-check";
        const check = document.createElement("input");
        check.type = "checkbox";
        check.dataset.outlineAnswerId = answer.id;
        check.checked = s.selected.has(answer.id);
        check.addEventListener("change", () => {
          if (check.checked) s.selected.add(answer.id);
          else s.selected.delete(answer.id);
          render(s);
        });
        label.append(check, answer.text + (answer.applied ? " · 추가됨" : ""));
        return label;
      });
      answers.replaceChildren(...fields);
    }
    if (!old || old.deferred?.join() !== view.deferred?.join() ||
        JSON.stringify(old.scope_labels) !== s.labelSignature || old.structured !== view.structured) {
      element("outline-deferred").replaceChildren(...(view.deferred || []).map(section =>
        button("재개: " + sectionName(s, section), () => perform("defer", { section, deferred: false }), "quiet")
      ));
    }
    render(s);
    return true;
  }

  async function loadDraft(s) {
    if (!live(s) || s.dirty || s.edit || s.loadingDraft || conflict(s) || !s.view.preview_open) return;
    if (s.draftLoaded && s.loadedRevision === s.view.revision) return;
    s.loadingDraft = true;
    render(s);
    try {
      const result = await call("document", { source: "draft" });
      if (!live(s) || s.dirty || s.edit || result.revision !== s.view.revision) return;
      s.raw = result.buffer;
      s.draftLoaded = true;
      s.loadedRevision = result.revision;
      if (draft.value !== normalizeLineEndings(result.buffer)) draft.value = result.buffer;
    } finally {
      s.loadingDraft = false;
      if (live(s)) render(s);
    }
  }

  async function readVersion(s, source) {
    const read = ++s.readSerial;
    const result = await call("document", { source });
    if (!live(s) || read !== s.readSerial || result.revision !== s.view.revision) return;
    if ((s.reader === "original" && originalSource.value === source) ||
        (s.reader === "recovery" && s.recoverySource === source)) {
      original.value = result.buffer;
    }
  }

  async function flushDraft(s) {
    clearTimeout(s.editTimer);
    if (s.edit) await s.edit;
    if (!live(s) || !s.dirty) return;
    if (s.composingDraft) throw new Error("계속하기 전에 개요 작성을 마치세요.");
    if (s.loadedRevision !== s.view.revision) {
      throw new Error("개요가 변경되었습니다. 새로운 로컬 텍스트는 보존됩니다. 교체하기 전에 현재 초안을 다시 여세요.");
    }
    const raw = s.raw;
    const revision = s.loadedRevision;
    s.dirty = false;
    // Text edits are qualified by the document revision. A state-only Plot
    // snapshot may advance without removing the author's right to edit.
    s.edit = call("edit", { revision, buffer: raw }).then(result => {
      if (live(s)) {
        s.loadedRevision = result.outline.revision;
        snapshot(s, result);
      }
    }).catch(error => {
      s.dirty = true;
      throw error;
    }).finally(() => { s.edit = undefined; });
    await s.edit;
    if (s.dirty && s.raw !== raw) await flushDraft(s);
    if (live(s)) render(s);
  }

  function settleRequest(s, prior) {
    if (s.pending) return;
    s.pendingFocus = undefined;
    if (automaticWrites.has(prior) && !s.dirty) {
      s.reader = "draft";
      s.pane = "draft";
    }
  }

  async function refresh(s) {
    const prior = s.pending;
    const result = await call("view");
    if (!live(s) || !snapshot(s, result)) return;
    settleRequest(s, prior);
    if (!s.dirty && !s.edit && !protectedDraft(s) && s.view.preview_open) await loadDraft(s);
    if (live(s)) render(s);
  }

  function schedulePoll(s) {
    clearTimeout(s.poll);
    if (live(s) && s.pending) s.poll = setTimeout(() => observe(s), 250);
  }

  async function observe(s) {
    if (!live(s) || !s.pending) return;
    if (s.edit || s.action || (s.queuedReview && s.composingDraft)) {
      schedulePoll(s);
      return;
    }
    try {
      if (s.queuedReview && s.dirty && !protectedDraft(s)) await flushDraft(s);
      await refresh(s);
    } catch (error) {
      if (live(s)) {
        retainHistory(s, error);
        s.error = error.message;
        render(s);
      }
    } finally {
      schedulePoll(s);
    }
  }

  async function openPreview(s, preset) {
    const result = await call("preview", { ...qualified(s), preset });
    if (!live(s) || !snapshot(s, result)) return false;
    await loadDraft(s);
    return true;
  }

  async function opened(s) {
    if (!live(s)) return;
    const needsInitial = s.view.needs_initial_evaluation;
    s.opening = true;
    render(s);
    try {
      if (conflict(s)) {
        s.reader = "recovery";
        s.pane = "draft";
        s.recoverySource = "recovered";
        render(s);
        await readVersion(s, "recovered");
      } else {
        if (!s.view.preview_open && s.view.can_preview && (!s.view.blank || s.view.preset)) {
          await openPreview(s, null);
        } else if (s.view.preview_open) await loadDraft(s);
        if (!live(s)) return;
        s.reader = "draft";
        s.pane = s.view.blank && !s.view.preview_open ? "guide" : "draft";
      }
    } finally {
      s.opening = false;
      if (live(s)) render(s);
    }
    if (!live(s)) return;
    if (conflict(s)) {
      recoverySources[0]?.focus();
      return;
    }
    if (dialog.open && s.pane === "guide") reply.focus();
    else if (dialog.open && !draft.hidden) draft.focus();
    if (needsInitial && s.view.needs_initial_evaluation && !s.initialEvaluationStarted) {
      s.initialEvaluationStarted = true;
      s.initialEvaluationActive = true;
      await perform("reevaluate");
    }
  }

  async function acceptProposal(s, identity) {
    if (!proposalCurrent(s, identity)) throw new Error("이 제안은 오래되었습니다. 플롯 설계에 새 제안을 요청하세요.");
    if (!s.view.preview_open) {
      const preset = s.view.proposed_edit.preset || s.view.preset;
      if (s.view.proposed_edit.preset && !s.view.preset && chooser.value !== preset) {
        throw new Error("적용하기 전에 제안의 유형을 선택하세요.");
      }
      if (!await openPreview(s, preset || null)) return;
    }
    if (!proposalCurrent(s, identity)) throw new Error("미리보기를 여는 동안 초안이 변경되었습니다. 플롯 설계에 새 제안을 요청하세요.");
    const result = await call("apply-edit", { ...qualified(s), proposal_id: identity });
    if (!live(s)) return;
    if (result.pending === "follow-up") beginTurn(s, "follow-up", {});
    if (!snapshot(s, result)) return;
    s.lastProposalState = "적용된 제안";
    s.comparison = undefined;
    s.reader = "draft";
    s.pane = "draft";
    await loadDraft(s);
    render(s);
    draft.focus();
  }

  async function compareProposal(s, identity) {
    if (!proposalCurrent(s, identity)) throw new Error("이 제안은 오래되었습니다. 플롯 설계에 새 제안을 요청하세요.");
    const basis = qualified(s);
    const digest = s.view.draft_sha256;
    const before = await call("document", { source: "draft" });
    if (!live(s) || before.revision !== basis.revision || before.state_revision !== basis.state_revision) {
      if (live(s)) throw new Error("개요가 변경되었습니다. 현재 제안을 다시 여세요.");
      return;
    }
    const after = await call("preview-edit", { ...basis, proposal_id: identity });
    if (!live(s)) return;
    if (after.revision !== basis.revision || after.state_revision !== basis.state_revision ||
        after.proposal_id !== identity || !proposalCurrent(s, identity)) {
      throw new Error("개요가 변경되었습니다. 현재 제안을 다시 여세요.");
    }
    s.comparison = { id: identity, digest, before: before.buffer, after: after.buffer, stale: false };
    s.comparisonSide = "after";
    s.reader = "comparison";
    s.pane = "draft";
    original.value = after.buffer;
    render(s);
    compareButtons.find(control => control.dataset.outlineCompare === "after")?.focus();
  }

  function reportClosed(s, result) {
    retainHistory(s, result);
    retainPersistence(s, result);
    if (s.historyWarning) reportHistoryWarning?.(s.historyWarning);
    const warning = [s.reviewWarning, s.recoveryWarning].filter(Boolean).join(" ");
    if (warning) report(warning);
  }

  async function perform(action, args = {}) {
    const s = current;
    if (s?.view && action === "reevaluate" && s.pending && !protectedDraft(s) && !s.action && !s.queuedReview) {
      s.action = "queue-review";
      try {
        if (s.composingDraft || s.composingReply) throw new Error("계속하기 전에 작성을 마치세요.");
        await flushDraft(s);
        if (!live(s)) return;
        await refresh(s);
        if (!live(s)) return;
        if (!s.pending) beginTurn(s, action, args);
        const result = await call(action, qualified(s));
        if (live(s)) snapshot(s, result);
      } catch (error) {
        if (live(s)) s.error = error.message;
      } finally {
        if (live(s)) {
          s.action = undefined;
          render(s);
          schedulePoll(s);
        }
      }
      return;
    }
    if (!s?.view || s.opening || s.action || s.loadingDraft ||
        (protectedDraft(s) && !["preview-edit", "interrupt"].includes(action)) ||
        (providerActions.has(action) && s.pending)) return;
    const interruptId = action === "interrupt" ? s.requestId : undefined;
    if (action === "interrupt" && !interruptId) return;
    if (conflict(s) && !["resolve-recovery", "close"].includes(action)) return;
    if (s.composingDraft || s.composingReply) {
      s.error = "계속하기 전에 작성을 마치세요.";
      render(s);
      return;
    }
    const chosenTodo = args.todo_id ? s.view.todos.find(todo => todo.id === args.todo_id) : null;
    s.action = action;
    s.error = "";
    beginTurn(s, action, args);
    if (providerActions.has(action)) {
      s.historyWarning = "";
      reportHistoryWarning?.("");
    }
    render(s);
    let openAfterRecovery = false;
    try {
      if (action === "interrupt") {
        clearTimeout(s.editTimer);
        if (s.edit) await s.edit;
      } else if (action !== "discard") await flushDraft(s);
      if (!live(s)) return;
      // An ordinary Plot turn can advance review state while an action is
      // being selected. Refresh before using its expected state revision.
      if (s.pending) await refresh(s);
      if (!live(s) || (providerActions.has(action) && s.pending)) return;
      if (action === "interrupt") {
        if (!s.pending || s.requestId !== interruptId) return;
        args = { request_id: interruptId };
      }
      if (chosenTodo) {
        const latest = s.view.todos.find(todo => todo.id === chosenTodo.id);
        if (JSON.stringify(latest) !== JSON.stringify(chosenTodo)) {
          throw new Error("이 할 일이 변경되었습니다. 작업을 선택하기 전에 현재 상세 정보를 확인하세요.");
        }
      }
      if (action === "apply-edit") {
        await acceptProposal(s, args.proposal_id);
        return;
      }
      if (action === "preview-edit") {
        await compareProposal(s, args.proposal_id);
        return;
      }
      if (action === "reject-edit" && !proposalCurrent(s, args.proposal_id)) {
        throw new Error("이 제안은 오래되었습니다.");
      }
      if (action === "apply" || action === "resolve-recovery") {
        const entry = editorBuffer();
        if (entry.path !== s.entry.path || entry.session !== s.entry.session) {
          throw new Error("이 작업을 적용하기 전에 전체 개요로 돌아가세요.");
        }
        args = action === "apply" ? { path: entry.path, buffer: entry.buffer } : { ...args, buffer: entry.buffer };
      }
      if (s.view.structured && (action === "guide" || action === "propose")) {
        const local = localFocus(s);
        if (action === "guide") {
          args = { ...args, focus: local || (!args.answer && !s.view.current_section ? draftFocus(s) : null) };
        } else {
          const active = s.view.current_section || s.view.guidance?.focus?.section;
          const focus = local || (active && !sectionDeferred(s, active) ? active : draftFocus(s));
          if (focus) args = { ...args, focus };
        }
      }
      if (action === "decide-optional" && sectionState(s, args.section)?.optional_action !== args.action) {
        throw new Error("이 선택 대상이 변경되었습니다. 현재 작성 상태를 검토하세요.");
      }
      if (action === "defer" && args.deferred && s.view.structured && !sectionState(s, args.section)) {
        throw new Error("이 대상이 변경되었습니다. 현재 작성 상태를 선택하세요.");
      }
      const targetSerial = s.targetSerial;
      const prior = s.pending;
      const result = await call(action, { ...qualified(s), ...args });
      if (!live(s)) return;
      if (action === "close" || action === "discard" || result.closed) {
        close(s, true);
        reportClosed(s, result);
      } else if (action === "apply") {
        close(s, false);
        replaceEditorBuffer(s.entry, result.buffer);
        reportClosed(s, result);
      } else {
        if (action === "reject-edit" && result.pending === "follow-up") beginTurn(s, "follow-up", {});
        if (!snapshot(s, result)) return;
        if (action === "interrupt") {
          settleRequest(s, prior);
          if (!s.dirty && !s.edit && s.view.preview_open) await loadDraft(s);
        }
        if (action === "guide" || (action === "propose" && s.view.structured)) {
          if (s.view.structured) s.pendingFocus = s.pending ? args.focus : undefined;
          if (s.targetSerial === targetSerial) {
            s.requestedSection = undefined;
            s.caretRequested = false;
          }
        }
        if (action === "reject-edit") {
          s.lastProposalState = "거절된 제안";
          s.comparison = undefined;
          if (s.reader === "comparison") s.reader = "draft";
        }
        if (action === "decide-todo") {
          s.reasonOpen = false;
          decisionReason.value = "";
        }
        if (action === "start-todo") {
          if (s.targetSerial === targetSerial) {
            s.requestedSection = undefined;
            s.caretRequested = false;
          }
          if (s.view.structured) s.pendingFocus = s.pending ? chosenTodo?.scope : undefined;
          select("guide");
        }
        if (action === "resolve-recovery") {
          s.draftLoaded = false;
          s.loadedRevision = undefined;
          s.reader = "draft";
          s.pane = "draft";
          s.initialEvaluationStarted = false;
          s.requestedSection = undefined;
          s.selectedSection = undefined;
          s.caretRequested = false;
          s.pendingFocus = undefined;
          original.value = "";
          openAfterRecovery = true;
        }
        if (action === "preview" || action === "defer") {
          s.reader = "draft";
          s.pane = "draft";
          s.showConversion = false;
          await loadDraft(s);
          render(s);
          draft.focus();
        }
        if (s.pending) schedulePoll(s);
        else if (s.currentTurn && providerActions.has(action)) {
          // Provider-free empty/initial paths have no actual transmission.
          const turn = s.currentTurn;
          turn.state = "completed";
          s.currentTurn = undefined;
          s.initialEvaluationActive = false;
        }
      }
    } catch (error) {
      if (live(s)) {
        retainHistory(s, error);
        s.error = error.message;
        if (s.currentTurn && !s.pending) {
          const turn = s.currentTurn;
          turn.state = "failed";
          turn.error = error.message;
          if (turn.error) s.scrollResult = turn;
          if (turn.text && !reply.value) reply.value = turn.text;
          s.currentTurn = undefined;
          s.initialEvaluationActive = false;
        }
        try { await refresh(s); } catch (_) { /* Preserve the original action error and local input. */ }
        render(s);
      } else report(error.message);
    } finally {
      s.action = undefined;
      if (live(s)) {
        render(s);
        schedulePoll(s);
        if (action === "interrupt" && s.dirty && !protectedDraft(s)) scheduleEdit(s);
      }
    }
    if (openAfterRecovery && live(s)) {
      loadDialogue(s);
      try { await opened(s); } catch (error) { s.error = error.message; render(s); }
    }
  }

  function draftFocus(s, includeDeferred = false) {
    if (!s.draftLoaded || s.loadedRevision !== s.view.revision || s.dirty || s.reader !== "draft") return null;
    const offset = rawOffset(s.raw, draft.selectionStart);
    const cursor = [...s.raw.slice(0, offset)].length;
    const matches = (s.view.sections || []).filter(item => item.start <= cursor &&
      (cursor < item.end || (cursor === item.end && offset === s.raw.length)));
    const section = matches.sort((a, b) => (a.end - a.start) - (b.end - b.start) ||
      b.key.split("/").length - a.key.split("/").length)[0];
    return section && (includeDeferred || !sectionDeferred(s, section.key)) ? section.key : null;
  }

  function localFocus(s, includeDeferred = false) {
    // Choosing a row is explicit, including a missing or held target. A
    // caret only supplies a default for a currently available scope.
    return s.requestedSection || (s.caretRequested ? draftFocus(s, includeDeferred) : null);
  }

  function trackCaret(s) {
    if (!s?.view?.structured || s.reader !== "draft" || protectedDraft(s)) return;
    s.requestedSection = undefined;
    s.caretRequested = true;
    s.targetSerial++;
    if (!s.dirty) s.selectedSection = draftFocus(s, true);
    render(s);
  }

  async function select(pane) {
    const s = current;
    if (!s?.view || conflict(s)) return;
    s.pane = pane;
    if (pane === "draft" || pane === "context") s.reader = pane;
    if (pane === "todo" && !compact.matches) s.todosOpen = true;
    render(s);
    if (!dialog.open) return;
    if (pane === "guide") reply.focus();
    else if (pane === "todo") {
      [...todoList.querySelectorAll("[data-outline-todo-id]")].find(row => row.dataset.outlineTodoId === s.selectedTodoId)?.focus();
    } else if (pane === "context") controls["correct-context"].focus();
    else if (pane === "draft" && s.view.preview_open) {
      try { await loadDraft(s); draft.focus(); }
      catch (error) { s.error = error.message; render(s); }
    } else if (pane === "draft" && s.view.can_preview && !busy(s)) {
      if (s.view.blank && !s.view.preset) chooser.focus();
      else perform("preview", { preset: null });
    }
  }

  async function showOriginal() {
    const s = current;
    if (!s?.view || conflict(s)) return;
    s.reader = "original";
    s.pane = "draft";
    originalSource.value = "original";
    original.value = "";
    render(s);
    try { await readVersion(s, "original"); if (live(s)) original.focus(); }
    catch (error) { if (live(s)) { s.error = error.message; render(s); } }
  }

  function showMore(s, open = !s.more) {
    if (!s.view || conflict(s)) return;
    s.more = open;
    render(s);
    if (open) [...element("outline-more-menu").querySelectorAll("button:not([hidden]):not(:disabled)")]
      .find(control => control.getClientRects().length)?.focus();
    else controls.more.focus();
  }

  function close(s, restore) {
    current = undefined;
    renderWaitingSummary(element("editor-outline-pending-summary"), "");
    renderWaitingSummary(element("outline-evaluation-summary"), "");
    renderWaitingSummary(element("outline-composer-summary"), "");
    clearTimeout(s.editTimer);
    clearTimeout(s.poll);
    if (dialog.open) dialog.close();
    wasProtected = false;
    updateControls?.();
    if (restore) s.restore?.();
  }

  function suspend(s) {
    if (!dialog.open) return;
    dialog.close();
    s.restore?.();
    updateControls?.();
  }

  async function open(entry, restore) {
    if (current) {
      if (current.entry.session !== entry.session || current.entry.path !== entry.path) return;
      current.restore = restore;
      if (!dialog.open) dialog.showModal();
      render(current);
      return;
    }
    const s = current = {
      entry, restore, pane: "guide", reader: "draft", selected: new Set(),
      todosOpen: true, sectionsExpanded: false, expandedSectionGroups: new Set(),
      raw: "", readSerial: 0, scopeLabels: new Map(), targetSerial: 0, turns: []
    };
    reply.value = draft.value = original.value = decisionReason.value = "";
    originalSource.value = "original";
    answers.replaceChildren();
    dialog.showModal();
    render(s);
    try {
      const result = await call("start", { path: entry.path, buffer: entry.buffer });
      if (!live(s)) return;
      snapshot(s, result);
      loadDialogue(s);
    } catch (error) {
      if (live(s)) { close(s, true); report(error.message); }
      return;
    }
    try {
      await opened(s);
    } catch (error) {
      if (live(s)) { s.error = error.message; render(s); }
    }
  }

  function scheduleEdit(s) {
    clearTimeout(s.editTimer);
    s.editTimer = setTimeout(() => flushDraft(s).catch(error => {
      if (live(s)) {
        s.error = error.message;
        render(s);
      }
    }), 160);
  }

  function normalClose() {
    const s = current;
    if (!s?.view) return;
    if (s.more) { showMore(s, false); return; }
    if (s.confirmDiscard) { s.confirmDiscard = false; render(s); controls.more.focus(); return; }
    if (pendingProvider(s)) suspend(s);
    else if (conflict(s)) perform("resolve-recovery", { choice: "cancel" });
    else perform("close");
  }

  views.forEach(control => control.addEventListener("click", () => select(control.dataset.outlineView)));
  controls["toggle-todo"].addEventListener("click", () => {
    if (!current) return;
    current.todosOpen = !current.todosOpen;
    render(current);
  });
  sectionToggle.addEventListener("click", () => {
    const s = current;
    if (!s || sectionReview.hidden || protectedDraft(s)) return;
    if (s.sectionsExpanded) {
      s.sectionScroll = sectionList.scrollTop;
      s.assessmentScroll = sectionDetail.scrollTop;
      if (sectionContent.contains(document.activeElement)) sectionToggle.focus();
    }
    s.sectionsExpanded = !s.sectionsExpanded;
    render(s);
    if (s.sectionsExpanded) {
      sectionList.scrollTop = s.sectionScroll || 0;
      sectionDetail.scrollTop = s.assessmentScroll || 0;
    }
  });
  workingArea.addEventListener("focusin", () => {
    const s = current;
    // In a wide window the draft can be focused while Plot is the last
    // active pane. Keep the focused editor visible if the window narrows.
    if (s && s.reader === "draft" && s.pane !== "draft" && !compact.matches) {
      s.pane = "draft";
      render(s);
    }
  });
  sectionList.addEventListener("focusin", event => {
    if (event.target.matches(sectionControlSelector)) {
      sectionTabStop(event.target);
      rememberSectionViewport();
    }
  });
  sectionList.addEventListener("scroll", () => {
    // Keep intentional browsing away from the focused row intact. A scroll
    // caused by a new viewport size must not replace the previous geometry.
    if (!sectionViewportChanged()) rememberSectionViewport();
  }, { passive: true });
  new ResizeObserver(() => {
    const row = focusedSectionRow();
    if (sectionViewportChanged() && sectionViewport?.row === row && sectionViewport.visible) {
      revealSectionRow(row);
    }
    rememberSectionViewport();
  }).observe(sectionList);
  sectionList.addEventListener("keydown", event => {
    if (!event.target.matches(sectionControlSelector) || event.altKey || event.metaKey || event.ctrlKey ||
        event.shiftKey || event.isComposing || event.defaultPrevented) return;
    const rows = sectionControls();
    const index = rows.indexOf(event.target);
    const next = { ArrowUp: Math.max(0, index - 1), ArrowDown: Math.min(rows.length - 1, index + 1),
      Home: 0, End: rows.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    rows[next]?.focus();
  });
  controls["show-resolved"].addEventListener("click", () => {
    const s = current;
    if (!s) return;
    s.showResolved = !s.showResolved;
    if (!visibleTodos(s).some(todo => todo.id === s.selectedTodoId)) {
      selectTodo(s, visibleTodos(s)[0]?.id);
    } else render(s);
  });
  controls["todo-reason"].addEventListener("click", () => {
    const s = current;
    if (!s) return;
    s.reasonOpen = !s.reasonOpen;
    render(s);
    if (s.reasonOpen) decisionReason.focus();
  });
  chooser.addEventListener("change", () => { if (current) render(current); });
  originalSource.addEventListener("change", async () => {
    const s = current;
    if (!s) return;
    original.value = "";
    try { await readVersion(s, originalSource.value); }
    catch (error) { if (live(s)) { s.error = error.message; render(s); } }
  });
  compareButtons.forEach(control => control.addEventListener("click", () => {
    const s = current;
    if (!s?.comparison) return;
    s.comparisonSide = control.dataset.outlineCompare;
    original.value = s.comparison[s.comparisonSide];
    render(s);
  }));
  recoverySources.forEach(control => control.addEventListener("click", async () => {
    const s = current;
    if (!s || !conflict(s)) return;
    s.recoverySource = control.dataset.outlineRecoverySource;
    original.value = "";
    render(s);
    try { await readVersion(s, s.recoverySource); }
    catch (error) { if (live(s)) { s.error = error.message; render(s); } }
  }));
  recoveryChoices.forEach(control => control.addEventListener("click", () =>
    perform("resolve-recovery", { choice: control.dataset.outlineRecoveryChoice })
  ));

  reply.addEventListener("compositionstart", () => { if (current) current.composingReply = true; });
  reply.addEventListener("compositionend", () => { if (current) current.composingReply = false; });
  reply.addEventListener("input", () => { if (current) render(current); });
  draft.addEventListener("pointerup", () => trackCaret(current));
  draft.addEventListener("keyup", event => {
    if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"].includes(event.key)) {
      trackCaret(current);
    }
  });
  draft.addEventListener("compositionstart", () => { if (current) current.composingDraft = true; });
  draft.addEventListener("input", event => {
    const s = current;
    if (!s || draft.readOnly) return;
    s.raw = preserveLineEndings(s.raw, draft.value);
    s.dirty = true;
    if (s.view.structured) {
      s.requestedSection = undefined;
      s.caretRequested = true;
      s.targetSerial++;
    }
    clearTimeout(s.editTimer);
    if (!event.isComposing && !s.composingDraft) scheduleEdit(s);
    render(s);
  });
  draft.addEventListener("compositionend", () => {
    if (!current) return;
    current.composingDraft = false;
    if (current.dirty) scheduleEdit(current);
  });

  controls.guide.addEventListener("click", () => {
    const s = current;
    if (!s?.view) return;
    const answer = reply.value.trim() ? reply.value : null;
    const focus = answer ? null : s.requestedSection || (!s.view.current_section ? draftFocus(s) : null);
    perform("guide", { answer, focus });
  });
  controls.propose.addEventListener("click", () => perform("propose", { request: reply.value }));
  controls.preview.addEventListener("click", async () => {
    const s = current;
    if (!s?.view) return;
    if (!s.view.preview_open) {
      perform("preview", { preset: s.view.blank ? chooser.value : null });
      return;
    }
    try { await refresh(s); if (live(s) && !draft.hidden) draft.focus(); }
    catch (error) { if (live(s)) { s.error = error.message; render(s); } }
  });
  controls["toggle-answers"].addEventListener("click", () => {
    if (!current) return;
    current.showAnswers = !current.showAnswers;
    render(current);
    if (current.showAnswers) answers.querySelector("input")?.focus();
  });
  controls.add.addEventListener("click", () => perform("add", {
    answer_ids: current.view.answers.filter(answer => current.selected.has(answer.id)).map(answer => answer.id)
  }));
  for (const action of ["apply-edit", "preview-edit", "reject-edit"]) {
    controls[action].addEventListener("click", () => {
      if (current?.view?.proposed_edit) perform(action, { proposal_id: current.view.proposed_edit.id });
    });
  }
  controls["discuss-edit"].addEventListener("click", () => {
    const s = current;
    if (!s?.view?.proposed_edit) return;
    s.requestEdit = false;
    select("guide");
    perform("discuss", { topic: reply.value.trim() || null, proposal_id: s.view.proposed_edit.id });
  });
  controls["correct-context"].addEventListener("click", () => {
    const s = current;
    if (!s) return;
    s.requestEdit = false;
    if (s.view?.structured) {
      s.requestedSection = undefined;
      s.caretRequested = false;
      s.targetSerial++;
    }
    select("guide");
  });
  controls["working-context"].addEventListener("click", () => select("context"));
  controls.original.addEventListener("click", showOriginal);
  controls["more-original"].addEventListener("click", () => { showMore(current, false); showOriginal(); });
  controls["return-draft"].addEventListener("click", () => select("draft"));
  controls.reevaluate.addEventListener("click", () => perform("reevaluate"));
  controls["more-reevaluate"].addEventListener("click", () => { showMore(current, false); perform("reevaluate"); });
  controls["retry-checkpoint"].addEventListener("click", () => perform("retry-checkpoint"));
  controls.more.addEventListener("click", () => { if (current) showMore(current); });
  controls["choose-preset"].addEventListener("click", () => {
    const s = current;
    if (!s) return;
    showMore(s, false);
    s.showConversion = true;
    select("guide");
    render(s);
    chooser.focus();
  });
  controls["request-edit"].addEventListener("click", () => {
    const s = current;
    if (!s) return;
    if (s.pane === "draft" && !s.requestedSection) trackCaret(s);
    showMore(s, false);
    s.requestEdit = true;
    select("guide");
  });
  controls.interrupt.addEventListener("click", () => {
    const s = current;
    if (!s?.pending || !s.requestId || s.action) return;
    showMore(s, false);
    perform("interrupt");
  });
  controls.defer.addEventListener("click", () => {
    const s = current;
    const section = (s?.view?.structured ? localFocus(s, true) : null) ||
      s?.view.current_section || s?.view.guidance?.focus?.section;
    if (section && section !== "overall") {
      showMore(s, false);
      perform("defer", { section, deferred: true });
    }
  });
  controls.transform.addEventListener("click", () => {
    if (current.view.blank) perform("preview", { preset: chooser.value });
    else perform("transform", { preset: chooser.value, proposal_id: null });
  });
  controls.switch.addEventListener("click", () => {
    const suggestion = current.view.switch_suggestion;
    perform("transform", { preset: suggestion.preset, proposal_id: suggestion.id });
  });
  controls.keep.addEventListener("click", () => perform("decline", { proposal_id: current.view.switch_suggestion.id }));
  controls.apply.addEventListener("click", () => perform("apply"));
  controls.close.addEventListener("click", normalClose);
  controls.discard.addEventListener("click", () => {
    if (!current) return;
    showMore(current, false);
    current.confirmDiscard = true;
    render(current);
    controls["cancel-discard"].focus();
  });
  controls["confirm-discard"].addEventListener("click", () => perform("discard"));
  controls["cancel-discard"].addEventListener("click", () => {
    if (!current) return;
    current.confirmDiscard = false;
    render(current);
    controls.more.focus();
  });
  dialog.addEventListener("cancel", event => { event.preventDefault(); normalClose(); });
  dialog.addEventListener("keydown", event => {
    const s = current;
    if (!s?.view || event.defaultPrevented || event.isComposing || event.keyCode === 229 ||
        s.composingDraft || s.composingReply || event.repeat || event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return;
    const actions = {
      F2: () => select("guide"), F3: () => select("draft"), F4: showOriginal,
      F5: () => {
        if (s.pane === "draft" && !s.requestedSection) trackCaret(s);
        select("guide");
        controls.guide.click();
      },
      F6: () => compact.matches ? select("todo") : controls["toggle-todo"].click(),
      F8: () => controls.more.click(), F9: () => controls.apply.click(), Escape: normalClose
    };
    const action = actions[event.key];
    if (!action) return;
    event.preventDefault();
    action();
  });
  compact.addEventListener("change", () => { if (current) render(current); });

  // The working draft's inert region blocks pointer, wheel, focus, selection,
  // copy and keyboard editing without changing the actual source bytes.
  for (const eventName of ["wheel", "touchmove", "beforeinput", "copy", "cut", "paste", "keydown"]) {
    documentPanel.addEventListener(eventName, event => {
      if (documentPanel.hasAttribute("data-protected")) {
        event.preventDefault();
        event.stopPropagation();
      }
    }, { capture: true, passive: false });
  }
  return { open, showing: () => dialog.open,
    protects: path => Boolean(current && current.entry.path === path && protectedDraft(current)),
    reset: () => { if (current) close(current, false); histories.clear(); } };
}
