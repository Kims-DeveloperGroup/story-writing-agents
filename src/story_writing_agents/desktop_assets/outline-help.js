"use strict";

function createOutlineHelp({ element, button, request, editorBuffer, replaceEditorBuffer, report, reportHistoryWarning, updateControls }) {
  const dialog = element("outline-help");
  const draft = element("outline-draft");
  const original = element("outline-original");
  const originalSource = element("outline-original-source");
  const reply = element("outline-reply");
  const referencePanel = element("outline-reference-picker");
  const referenceOpen = element("outline-reference-picker-open");
  const referenceFields = element("outline-reference-fields");
  const referenceBack = element("outline-reference-back");
  const referenceUse = element("outline-reference-use");
  const referenceScroll = referencePanel.querySelector(".advice-panel-scroll");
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
  const providerActions = new Set(["guide", "propose", "reevaluate", "start-todo", "discuss", "follow-up", "add", "transform"]);
  const automaticWrites = new Set(["add", "transform"]);
  const evaluations = new Set(["reevaluate", "transform"]);
  const reviewActions = new Set(["reevaluate", "confirm-completion"]);
  const checkpointFailureCodes = new Set(["unavailable", "unsaved_checkpoint", "checkpoint_changed", "checkpoint_unavailable"]);
  const providerAction = (s, action) => providerActions.has(action) ||
    (action === "confirm-completion" && (s.view?.evaluation_state !== "current" || hasLocal(s) || s.edit));
  const documentPanel = element("outline-document-panel");
  const referenceBackground = [documentPanel, ...dialog.querySelectorAll(".outline-header, .outline-footer, .outline-todo")];
  const overlay = element("outline-evaluation-overlay");
  const composerPending = element("outline-composer-pending");
  const transcript = element("outline-transcript");
  const guideScroll = element("outline-guide-scroll");
  const proposalCard = element("outline-edit-review");
  const proposalFallback = element("outline-proposal-fallback");
  const rejectChoice = element("outline-reject-choice");
  const rejectCustom = element("outline-reject-custom");
  let wasProtected = false;
  let current;

  const call = (operation, args = {}) => request("editor-outline", { operation, arguments: args });
  const live = s => current === s;
  const hasLocal = s => Boolean(s.dirty || s.fieldEdits.size);
  const draftComposition = s => Boolean(s.composingDraft || s.composingRecord);
  const writing = s => Boolean(s.view?.writing || automaticWrites.has(s.pending) || automaticWrites.has(s.action));
  const evaluating = s => Boolean(s.evaluating || s.view?.evaluating || evaluations.has(s.pending) ||
    evaluations.has(s.action) || (s.opening && s.view?.needs_initial_evaluation));
  const protectedDraft = s => writing(s) || evaluating(s);
  const pendingProvider = s => Boolean(s.pending || providerAction(s, s.action) ||
    (s.opening && s.view?.needs_initial_evaluation));
  const conflict = s => s.view?.recovery === "conflict";
  const structuredMode = s => s.draftMode === "structured";
  const editorNode = (s, key) => s.editorNodes.get(key);
  const editorPath = (s, key) => structuredEditor.path(key) || sectionName(s, key);
  const busy = s => Boolean(!s.view || s.opening || s.action || s.loadingDraft || protectedDraft(s));
  const qualified = s => ({ revision: s.view.revision, state_revision: s.view.state_revision });
  const sectionState = (s, key) => s.view?.section_states?.find(item => item.section === key);
  const sectionName = (s, key) => {
    if (!s.view?.structured && Object.hasOwn(sectionLabels, key)) return sectionLabels[key];
    return sectionState(s, key)?.label || s.scopeLabels.get(key) || sectionLabels[key] || key || "";
  };
  const sectionDeferred = (s, key) => Boolean(sectionState(s, key)?.deferred || s.view?.deferred.includes(key));
  const todoTitle = todo => todo.display_task ?? todo.task;
  const todoReason = todo => todo.display_reason ?? todo.reason;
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

  const structuredEditor = createOutlineEditor({
    element, button,
    onInput: (key, value, composing) => fieldInput(current, key, value, composing),
    onComposition: (key, active, value) => fieldComposition(current, key, active, value),
    onFocus: key => {
      const s = current;
      if (s && s.editorFocus !== key) {
        if (key && !s.restoringReferenceFocus) s.targetSerial++;
        s.editorFocus = key;
        render(s);
      }
    },
    onSelect: key => selectEditorField(current, key),
    onRaw: key => switchDraftMode("markdown", key),
    onRecord: editRecord,
    onCancelRecord: cancelRecord,
    onRecordComposition: active => {
      const s = current;
      if (!s) return;
      s.composingRecord = active;
      if (!active) {
        render(s);
        schedulePoll(s);
        if (!protectedDraft(s) && s.fieldEdits.size && [...s.fieldEdits.values()].every(entry => !entry.error)) scheduleEdit(s);
      }
    },
    onRelated: key => {
      const s = current;
      if (!s?.view || !editorNode(s, key) || !navigateEditor(s, key, true)) return;
      s.targetSerial++;
      s.relatedFocus = key;
      render(s);
    },
    onPrimary: () => {
      const s = current;
      const primary = s && primaryScope(s);
      if (primary && navigateEditor(s, primary.key, true)) {
        s.targetSerial++;
        s.relatedFocus = undefined;
        render(s);
      }
    },
    onToggleRelated: () => {
      const s = current;
      if (s) { s.relatedOpen = !s.relatedOpen; render(s); }
    },
    onRetry: key => {
      const s = current;
      const edit = s?.fieldEdits.get(key);
      if (!edit || edit.stale) return;
      edit.error = "";
      s.error = "";
      scheduleEdit(s);
      render(s);
    },
    onDiscardInput: key => {
      const s = current;
      if (!s || !s.fieldEdits.delete(key)) return;
      s.error = "";
      if (!s.fieldEdits.size && s.draftProjection !== s.loadedProjection) {
        s.draftProjection = s.loadedProjection;
        if (!s.draftProjection?.available) s.draftMode = "markdown";
      }
      render(s);
      if (s.fieldEdits.size && !protectedDraft(s)) scheduleEdit(s);
    }
  });

  function primaryScope(s) {
    const view = s.view;
    if (!view) return null;
    if (evaluating(s)) return { key: "overall", kind: "evaluation" };
    if (!view.work_paused) {
      const todo = view.todos.find(item => item.id === view.current_todo_id && remaining(item));
      const key = view.current_section || todo?.scope;
      if (key === "overall" || editorNode(s, key)) return { key, kind: "work", todo };
    }
    const direct = s.directTarget;
    if (!direct || !(direct.key === "overall" || editorNode(s, direct.key))) return null;
    const todo = direct.todoId && view.todos.find(item => item.id === direct.todoId && item.scope === direct.key);
    if (direct.todoId && !todo) return null;
    return { key: direct.key, kind: "selection", todo };
  }

  function navigateEditor(s, key, focus = false) {
    if (!live(s) || !structuredMode(s) || s.reader !== "draft" || s.referencePicker || draftComposition(s) || hasLocal(s) ||
        s.edit || protectedDraft(s) || s.loadedRevision !== s.view?.revision) return false;
    return structuredEditor.jump(key, focus);
  }

  function revealWhenReady(s) {
    const jump = s.editorJump;
    if (!jump) return false;
    if (jump.serial !== s.targetSerial) { s.editorJump = undefined; return false; }
    if (s.reader !== "draft" || (compact.matches && s.pane !== "draft")) return false;
    if (!editorNode(s, jump.key) && jump.key !== "overall" && s.loadedRevision === s.view?.revision) {
      s.editorJump = undefined;
      return false;
    }
    if (!navigateEditor(s, jump.key, jump.focus)) return false;
    s.editorJump = undefined;
    return true;
  }

  function queueEditorJump(s, key, focus = false) {
    s.editorJump = { key, focus, serial: s.targetSerial };
    revealWhenReady(s);
  }

  function acceptWorkJump(s) {
    const intent = s.startIntent;
    if (!intent) return;
    if (intent.serial !== s.targetSerial) { s.startIntent = undefined; return; }
    const view = s.view;
    if (view.current_todo_id === intent.id && !view.work_paused) {
      const todo = view.todos.find(item => item.id === intent.id);
      s.startIntent = undefined;
      if (todo) queueEditorJump(s, view.current_section || todo.scope);
    } else if (!s.pending) s.startIntent = undefined;
  }

  function selectEditorField(s, key) {
    if (!s?.view || !structuredMode(s) || !editorNode(s, key) || protectedDraft(s)) return;
    s.directTarget = { key };
    s.requestedSection = key;
    s.caretRequested = false;
    s.selectedSection = key;
    s.targetSerial++;
    render(s);
  }

  function fieldComposition(s, key, active, value) {
    if (!s) return;
    s.composingDraft = active;
    if (active) clearTimeout(s.editTimer);
    else {
      fieldInput(s, key, value, false);
      if (s.pending) schedulePoll(s);
    }
  }

  function fieldInput(s, key, value, composing) {
    if (!s?.view || !structuredMode(s) || protectedDraft(s)) return;
    const item = editorNode(s, key);
    if (!item) return;
    let entry = s.fieldEdits.get(key);
    const committed = !composing && !s.composingDraft;
    const changed = value !== item.value || (entry && value !== entry.value);
    if (committed && !entry?.stale && !s.edit && value === item.value) {
      s.fieldEdits.delete(key);
      entry = undefined;
    } else if (entry?.value !== value) {
      const basis = entry?.revision ?? s.loadedRevision;
      const stale = entry?.stale || basis !== s.view.revision && !s.edit;
      entry = { value, revision: basis, label: editorPath(s, key), stale,
        error: stale ? "현재 초안이 변경되었습니다. 이 입력을 복사해 현재 대상에 붙여 넣을 수 있습니다." : "" };
      s.fieldEdits.set(key, entry);
    }
    if (committed && !entry?.stale && !entry?.error && !entry?.applied && s.fieldEdits.size) scheduleEdit(s);
    // Selecting a field redraws the document. Publish its native input first
    // so that redraw keeps the value and caret in the focused textarea.
    if (committed && changed && s.directTarget?.key !== key) selectEditorField(s, key);
    else render(s);
  }

  function proposalCurrent(s, id = s.view?.proposed_edit?.id) {
    const proposal = s.view?.proposed_edit;
    return Boolean(proposal && proposal.id === id && !hasLocal(s) && !s.edit && !conflict(s) &&
      proposal.basis_revision === s.view.revision && proposal.basis_sha256 === s.view.draft_sha256);
  }

  function countsText(counts, { compact = false, includeZero = false, related } = {}) {
    const values = [["필수", counts.required_remaining], ["개선", counts.improvement_remaining],
      ["보류", counts.deferred_remaining]];
    if (related !== undefined) values.push(["관련", related]);
    return values.filter(([, count]) => includeZero || count)
      .map(([label, count]) => label + " " + count + (compact ? "" : "건")).join(" · ");
  }

  const reviewLabels = { current: "현재 평가 유효", previous: "이전 평가 유효", stale: "재검토 필요", missing: "미평가" };
  const wholeReviewLabels = { current: "전체 평가 최신", stale: "전체 평가 갱신 필요", missing: "전체 평가 미실행", insufficient: "전체 평가 미완료" };
  const ideaLabels = { pending: "탐색 중", focused: "집중 논의 중", confirmed: "확정", deferred: "보류", rejected: "거절" };
  const freshness = (s, item, currentEvaluation) => hasLocal(s) || s.edit ? "stale" :
    (item.review_state || (currentEvaluation ? "current" : "missing"));

  function sectionStatus(s, item, currentEvaluation) {
    const reviewed = freshness(s, item, currentEvaluation);
    const state = item.content_status !== "present" ? "unwritten" :
      ["current", "previous"].includes(reviewed) ? item.status : "evaluation_needed";
    const legacyNeed = item.required === true ? "required" : item.required === false ? "optional" : undefined;
    const need = item.need || legacyNeed;
    const fullState = writingLabels[state] || writingLabels.evaluation_needed;
    const parts = [
      needLabels[need] && [compactNeedLabels[need] || needLabels[need], needLabels[need]],
      [compactWritingLabels[state] || fullState, fullState],
      [reviewLabels[reviewed], reviewLabels[reviewed]],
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
    const todo = focus && s.view.todos.find(item => item.id === identity);
    if (todo) {
      s.directTarget = { key: todo.scope, todoId: todo.id };
      s.targetSerial++;
    }
    if (s.selectedTodoId !== identity) {
      s.selectedTodoId = identity;
      s.reasonOpen = false;
      decisionReason.value = "";
    }
    const idleSelection = todo && primaryScope(s)?.kind === "selection";
    const showPosition = idleSelection && compact.matches && structuredMode(s) && s.reader === "draft" &&
      !draftComposition(s) && !hasLocal(s) && !protectedDraft(s);
    if (showPosition) s.pane = "draft";
    render(s);
    if (idleSelection) queueEditorJump(s, todo.scope, showPosition);
    if (focus && !showPosition) todoList.querySelectorAll("[data-outline-todo-id]").forEach(row => {
      if (row.dataset.outlineTodoId === identity) row.focus();
    });
  }

  function renderTodos(s) {
    const visible = visibleTodos(s);
    const selected = visible.find(todo => todo.id === s.selectedTodoId);
    const listKey = JSON.stringify([s.todoSignature, s.sectionSignature, s.labelSignature, s.showResolved,
      s.selectedTodoId, s.view?.current_todo_id, s.view?.recommended_todo_id, evaluating(s), s.view?.evaluation_state]);
    if (listKey !== s.todoListKey) {
      s.todoListKey = listKey;
      const active = document.activeElement?.dataset.outlineTodoId;
      const scrollTop = todoList.scrollTop;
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
        const activeTodos = todos.filter(remaining);
        const required = activeTodos.filter(todo => todo.importance === "required").length;
        const improvements = activeTodos.length - required;
        const held = activeTodos.filter(todo => todo.status === "deferred").length;
        const count = countsText({
          required_remaining: required, improvement_remaining: improvements, deferred_remaining: held
        });
        group.append(node("h4", sectionName(s, scope)));
        if (count) {
          const summary = node("p", count);
          summary.toggleAttribute("data-held", held > 0);
          group.append(summary);
        }
        for (const todo of todos) {
          const importance = todo.importance === "required" ? "필수" : "개선";
          const row = button("", () => selectTodo(s, todo.id, true), "quiet outline-todo-row");
          const markers = [importance, todoLabels[todo.status],
            todo.id === s.view.current_todo_id && "현재 작업", todo.id === s.view.recommended_todo_id && "추천",
            todo.id === s.selectedTodoId && "선택됨"].filter(Boolean);
          row.append(node("span", todoTitle(todo), "outline-todo-task"), node("span", markers.join(" · "), "outline-task-meta"));
          row.toggleAttribute("data-current", todo.id === s.view.current_todo_id);
          row.toggleAttribute("data-recommended", todo.id === s.view.recommended_todo_id);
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
      todoList.scrollTop = scrollTop;
      if (active) {
        const rows = [...todoList.querySelectorAll("[data-outline-todo-id]")];
        (rows.find(row => row.dataset.outlineTodoId === active) ||
          rows.find(row => row.dataset.outlineTodoId === s.selectedTodoId) || controls["show-resolved"]).focus({ preventScroll: true });
      }
    }
    element("outline-todo-details").hidden = !selected;
    controls["show-resolved"].textContent = s.showResolved ? "해결된 항목 숨기기" : "해결된 항목 표시";
    controls["show-resolved"].setAttribute("aria-pressed", String(s.showResolved));
    controls["show-resolved"].disabled = !s.view;
    if (!selected) return;
    if (s.detailTodoId !== selected.id) {
      s.detailTodoId = selected.id;
      element("outline-todo-detail-scroll").scrollTop = 0;
    }
    put("outline-todo-selected-title", todoTitle(selected));
    put("outline-todo-selected-meta", [sectionName(s, selected.scope),
      selected.importance === "required" ? "필수" : "개선", todoLabels[selected.status],
      selected.work_type === "decision" ? "작가 결정 필요" : "작성 작업"].join(" · "));
    put("outline-todo-reason", "이유: " + todoReason(selected));
    put("outline-todo-evidence", evidenceText(s, selected.evidence));
    put("outline-todo-related", selected.related_sections?.length ?
      "관련:" + selected.related_sections.map(key => sectionName(s, key)).join(", ") : "");
    const reconsider = selected.reopen_suggestion;
    put("outline-todo-reconsideration", reconsider ?
      ["재검토: " + reconsider.reason, evidenceText(s, reconsider.evidence)].filter(Boolean).join("\n") : "");
    const decision = selected.author_decision;
    const decisionText = item => (actionLabels[item.action] || todoLabels[item.action] || item.action) + (item.reason ? " · " + item.reason : "");
    controls["todo-reason"].textContent = "작가 결정: " + (decision ? decisionText(decision) : "없음");
    put("outline-todo-decision-history", selected.decision_history?.length ?
      ["이전 결정", ...selected.decision_history.map(decisionText)].join("\n") : "");
    controls["todo-reason"].setAttribute("aria-expanded", String(s.reasonOpen));
    controls["todo-reason"].title = "다음 결정의 이유 추가 (선택)";
    controls["todo-reason"].disabled = busy(s) || conflict(s);
    decisionReason.hidden = !s.reasonOpen;
    decisionReason.disabled = busy(s) || conflict(s);
    const actions = element("outline-todo-actions");
    const actionKey = JSON.stringify([selected.id, selected.actions]);
    if (actionKey !== s.todoActionKey) {
      const focusedAction = document.activeElement?.dataset.outlineTodoAction;
      s.todoActionKey = actionKey;
      actions.replaceChildren(...selected.actions.map(action => {
        const control = button(actionLabels[action], () => {
          if (action === "start") perform("start-todo", { todo_id: selected.id });
          else perform("decide-todo", { todo_id: selected.id, action, reason: decisionReason.value.trim() || null });
        }, action === "start" ? "primary" : "");
        control.dataset.outlineTodoAction = action;
        return control;
      }));
      if (focusedAction) {
        const destination = [...actions.querySelectorAll("button")].find(control => control.dataset.outlineTodoAction === focusedAction) ||
          [...todoList.querySelectorAll("[data-outline-todo-id]")].find(row => row.dataset.outlineTodoId === selected.id);
        destination?.focus({ preventScroll: true });
      }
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
    if (!live(s) || sectionReview.hidden || sectionContent.hidden || protectedDraft(s) || draftComposition(s)) return;
    s.selectedSection = key;
    s.requestedSection = key;
    s.directTarget = { key };
    s.caretRequested = false;
    s.targetSerial++;
    s.reader = "draft";
    s.pane = "draft";
    render(s);
    const row = sectionRow(key);
    if (row) sectionTabStop(row);
    if (structuredMode(s)) {
      if (!navigateEditor(s, key, true)) row?.focus();
      return;
    }
    const section = s.view?.sections?.find(item => item.key === key);
    if (!section || !s.draftLoaded || s.loadedRevision !== s.view.revision || hasLocal(s) || s.edit ||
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
    row.dataset.state = ["current", "previous"].includes(freshness(s, item, currentEvaluation)) ? item.status : "evaluation_needed";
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
      currentEvaluation, Boolean(hasLocal(s) || s.edit), [...s.expandedSectionGroups]]);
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
      (relatedIds.includes(todo.id) || todo.scope === s.selectedSection));
    const assessmentKey = JSON.stringify([selected, assessment, currentEvaluation, Boolean(hasLocal(s) || s.edit),
      s.view?.evaluation_state, s.view?.evaluated_sha256, s.view?.evaluation?.overall_observation, related]);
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
      if (selected?.reviewed_revision != null) {
        children.push(node("p", "평가 기준 초안 v" + selected.reviewed_revision +
          (selected.reviewed_sha256 ? " · " + selected.reviewed_sha256.slice(0, 12) : ""), "outline-task-meta"));
      }
      if (selected?.review_reason) children.push(node("p", selected.review_reason));
      if (assessment) {
        const heading = reviewLabels[freshness(s, selected || {}, currentEvaluation)] || "평가";
        children.push(node("strong", selected ? heading : sectionName(s, assessment.section) + " · " + heading));
        children.push(node("p", assessment.reason));
        if (assessment.evidence) children.push(node("p", "근거: " + assessment.evidence));
      }
      for (const todo of related) {
        const scope = sectionName(s, todo.scope) + (todo.scope === "overall" ? " TODO" : "");
        const link = button(scope + " · " + todoTitle(todo), () => {
          s.todosOpen = true;
          s.pane = "todo";
          selectTodo(s, todo.id, true);
        }, "quiet");
        children.push(link);
      }
      if (s.selectedSection === "overall" && s.view) {
        const state = hasLocal(s) || s.edit ? "stale" : s.view.evaluation_state;
        const reasons = {
          missing: "아직 전체 평가를 실행하지 않았습니다.",
          stale: "현재 원문 또는 검토 조건이 변경되어 전체 평가 갱신이 필요합니다.",
          insufficient: "전체 평가가 완료되지 않았습니다. 이전 정상 평가가 있는 경우 그 결과를 보존합니다."
        };
        children.push(node("strong", wholeReviewLabels[state]));
        if (reasons[state]) children.push(node("p", reasons[state]));
        if (s.view.evaluated_sha256) children.push(node("p", "평가 자료: " + s.view.evaluated_sha256.slice(0, 12), "outline-task-meta"));
        if (s.view.evaluation?.overall_observation) {
          children.push(node("strong", currentEvaluation ? "전체 개요 검토" : "이전 전체 개요 검토"));
          children.push(node("p", s.view.evaluation.overall_observation));
        }
      }
      detail.replaceChildren(...children);
      detail.hidden = !s.selectedSection || !detail.childElementCount;
      detail.scrollTop = scrollTop;
      if (hadFocus && sectionContent.getClientRects().length && !sectionContent.closest("[inert]")) {
        const destination = detail.hidden ? sectionList.querySelector('[tabindex="0"]') || sectionToggle : detail;
        destination.focus({ preventScroll: true });
      }
    }
    detail.querySelectorAll("[data-outline-optional-action]").forEach(control => {
      control.disabled = busy(s) || conflict(s);
    });
    detail.hidden = !s.selectedSection || !detail.childElementCount;
  }

  function renderContext(s) {
    const key = s.contextSignature;
    const content = element("outline-context-content");
    if (key !== s.contextKey) {
      s.contextKey = key;
      const context = s.view?.working_context;
      const sections = [];
      const active = document.activeElement?.dataset.outlineIdeaControl;
      const add = (title, items) => {
        if (!items.length) return;
        const section = node("section");
        section.append(node("h4", title), ...items);
        sections.push(section);
      };
      if (context?.intent) add("의도", [node("p", context.intent)]);
      for (const [state, title] of Object.entries(ideaLabels)) {
        const items = (context?.ideas || []).filter(idea => idea.status === state);
        add(title, items.map(idea => {
          const item = node("article", undefined, "outline-idea");
          item.dataset.outlineIdeaId = idea.id;
          item.append(node("p", idea.text));
          if (idea.source_scope) item.append(node("small", sectionName(s, idea.source_scope)));
          if (idea.reason) item.append(node("small", idea.reason));
          if (idea.author_evidence) item.append(node("p", "작가 근거: " + idea.display_author_evidence, "outline-context-evidence"));
          if (idea.history?.length) {
            const history = node("details");
            history.open = Boolean(s.ideaHistoryOpen?.has(idea.id));
            history.append(node("summary", "결정 이력"));
            history.addEventListener("toggle", () => {
              if (history.open) s.ideaHistoryOpen.add(idea.id);
              else s.ideaHistoryOpen.delete(idea.id);
            });
            for (const version of idea.history) history.append(node("p", [ideaLabels[version.status], version.text,
              version.reason, version.display_author_evidence].filter(Boolean).join(" · ")));
            item.append(history);
          }
          const actions = state === "pending" || state === "focused" ? [
            ...(state === "pending" ? [["focus", "집중 논의"]] : []), ["confirm", "확정"], ["defer", "보류"], ["reject", "거절"]
          ] : [["reopen", state === "confirmed" ? "확정 해제" : "다시 탐색"]];
          const row = node("div", undefined, "outline-actions");
          const reason = node("input");
          reason.type = "text";
          reason.maxLength = 32768;
          reason.placeholder = "결정 이유 (선택)";
          reason.setAttribute("aria-label", "결정 이유 (선택)");
          reason.dataset.outlineIdeaControl = idea.id + ":reason";
          item.append(reason);
          for (const [action, label] of actions) {
            const control = button(label, () => perform("decide-idea", { idea_id: idea.id, action, reason: reason.value.trim() || null }), "quiet");
            control.dataset.outlineIdeaControl = idea.id + ":" + action;
            row.append(control);
          }
          item.append(row);
          return item;
        }));
      }
      add("미해결 질문", (context?.open_questions || []).map(question => node("p", question)));
      if (context?.next_direction) add("다음 방향", [node("p", context.next_direction)]);
      if (!sections.length) sections.push(node("p", "아직 작업 맥락이 없습니다."));
      content.replaceChildren(...sections);
      if (active) {
        const controls = [...content.querySelectorAll("[data-outline-idea-control]")];
        (controls.find(control => control.dataset.outlineIdeaControl === active) ||
          controls.find(control => control.dataset.outlineIdeaControl.startsWith(active.slice(0, active.lastIndexOf(":")) + ":")))?.focus({ preventScroll: true });
      }
    }
    content.querySelectorAll("[data-outline-idea-control]").forEach(control => {
      control.disabled = busy(s) || conflict(s) || Boolean(s.pending);
    });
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

  const proposalStates = { pending: "보존된 제안", applied: "적용된 제안", rejected: "거절된 제안",
    expired: "만료된 제안", superseded: "대체된 제안" };
  const actionResults = { applied: "문안 적용 후 검토", rejected: "문안 거절 후 논의", start: "작업 시작",
    discuss: "추가 논의", completion: "완성 확인" };
  const pendingFor = (s, id) => s.view?.pending_feedback?.find(item => item.proposal_id === id);
  const historyRecordIds = view => new Set([...(view?.history_refs || []).map(item => item.record_id),
    ...(view?.proposal_history || []).map(item => item.history_record_id).filter(Boolean)]);

  function discussProposal(s, id) {
    s.requestEdit = false;
    select("guide");
    perform("discuss", { topic: reply.value.trim() ? reply.value : null, proposal_id: id });
  }

  function pastProposalCard(s, record, correlated) {
    const edit = record.edit;
    const card = node("article", undefined, "outline-prior-proposal");
    card.dataset.outlineProposalId = edit.id;
    card.append(node("strong", (proposalStates[record.status] || "이전 제안") + (record.historical ? " · 이전 대상" : "")));
    if (edit.section) card.append(node("small", "대상 · " + sectionName(s, edit.section)));
    if (record.status === "expired") {
      card.append(node("p", "반영 제한 · " + (record.reason || "작성 기준이 변경되었습니다. 새 제안을 요청하세요.")));
    } else if (record.reason) card.append(node("p", "작가 이유 · " + record.reason));
    if (!correlated) card.append(node("small", "대화 기록 연결 정보 없음"));
    if (edit.message) card.append(node("p", edit.message));
    if (edit.original) card.append(node("div", edit.original, "outline-prior-before"));
    card.append(node("div", edit.replacement, "outline-prior-after"));
    const actions = node("div", undefined, "outline-actions");
    const compare = button("문안 비교", () => perform("preview-edit", { proposal_id: edit.id }), "quiet");
    compare.dataset.outlineProposalControl = edit.id + ":compare";
    const discuss = button("추가 논의", () => discussProposal(s, edit.id), "quiet");
    discuss.dataset.outlineProposalControl = edit.id + ":discuss";
    actions.append(compare, discuss);
    const feedback = pendingFor(s, edit.id);
    if (feedback) {
      const state = s.pending === "follow-up" && s.feedbackProposalId === edit.id ? "후속 검토 진행 중" :
        ({ failed: "후속 검토 실패", interrupted: "후속 검토 중단" }[feedback.state] || "후속 검토 필요");
      card.append(node("p", state));
      const retry = button("후속 검토 재시도", () => perform("follow-up", { proposal_id: edit.id }));
      retry.dataset.outlineProposalControl = edit.id + ":retry";
      actions.append(retry);
    }
    card.append(actions);
    return card;
  }

  function questionBlock(text, current, container = node("div", undefined, "outline-question")) {
    container.dataset.outlineQuestion = "";
    container.toggleAttribute("data-outline-current-question", current);
    const copy = node("p", text, "outline-question-text");
    if (current) copy.id = "outline-current-question-text";
    container.replaceChildren(node("strong", "질문"), copy);
    return container;
  }

  function currentQuestion(s) {
    return !s.view?.work_paused && !s.view?.feedback_pending && !busy(s) && !pendingProvider(s) && !conflict(s)
      ? s.guidance?.question : null;
  }

  function followingDialogue() {
    return guideScroll.scrollHeight - guideScroll.clientHeight - guideScroll.scrollTop < 30;
  }

  function revealQuestion(block) {
    const offset = block.getBoundingClientRect().top - guideScroll.getBoundingClientRect().top;
    if (offset < 0 || offset + 38 > guideScroll.clientHeight) guideScroll.scrollTop += offset;
  }

  function renderWorkHeading(s, active, selected, recommended, selectedFocus) {
    const view = s.view;
    const rows = new Map();
    for (const [id, todo, role] of [
      ["outline-focus", active, "현재 작업"],
      ["outline-selected-target", selected, "선택한 작업"],
      ["outline-recommended", recommended, "추천 작업"],
    ]) {
      put(id, "");
      if (!todo) continue;
      const row = rows.get(todo.id) || { id, todo, roles: [] };
      row.roles.push(role);
      rows.set(todo.id, row);
    }
    for (const { id, todo, roles } of rows.values()) {
      const title = todoTitle(todo);
      const scope = sectionName(s, todo.scope);
      const sameTitle = view.todos.filter(other => todoTitle(other) === title);
      const sameScope = sameTitle.filter(other => other.scope === todo.scope);
      const qualifier = sameTitle.length > 1 ? scope : "";
      const ordinal = sameScope.length > 1 ? `할 일 ${sameScope.findIndex(other => other.id === todo.id) + 1}` : "";
      const label = [title, qualifier, ordinal].filter(Boolean).join(" · ");
      put(id, `${roles.join(" · ")} — ${label}`);
      element(id).title = scope ? `${scope} — ${title}` : title;
    }
    if (!active) {
      const scope = view?.current_section;
      put("outline-focus", view?.work_paused ? "" :
        scope ? "현재 작업 — " + sectionName(s, scope) : "현재 작업 없음");
      element("outline-focus").removeAttribute("title");
    }
    put("outline-selected-scope", selectedFocus ? "선택한 항목 — " + sectionName(s, selectedFocus) : "");
  }

  function drawTranscript(s, following) {
    const records = s.view?.proposal_history || [];
    const represented = new Set(s.turns.map(turn => turn.id));
    const currentRecords = s.currentTurn ? [...historyRecordIds(s.view)].filter(id =>
      !s.currentTurn.baseline.includes(id)) : [];
    const shown = [...s.turns, ...s.localTurns.filter(turn => turn !== s.currentTurn ||
      !currentRecords.some(id => represented.has(id)))];
    const activeId = proposalCurrent(s) ? s.view.proposed_edit.id : null;
    const history = new Map((s.view?.history_refs || []).map(ref => [ref.record_id, ref.historical_scope]));
    const question = currentQuestion(s);
    const workKey = s.view?.current_todo_id ? "todo:" + s.view.current_todo_id :
      "scope:" + (s.view?.current_section || "overall");
    const latestGuide = s.view?.history_refs?.findLast(ref =>
      ref.work_key === workKey && ref.plot_accepted && !ref.historical_scope);
    const lastTurn = shown.findLast(turn => turn.response && turn.work_key === workKey &&
      (latestGuide ? turn.id === latestGuide.record_id : !s.view?.history_refs) &&
      turn.phase === "outline_guide" && turn.state === "completed" && turn.plot_accepted === true);
    const questionTurn = question && lastTurn?.question === question && lastTurn.message === s.guidance?.message
      ? lastTurn : null;
    const signature = JSON.stringify([shown, records, [...history], activeId, s.view?.pending_feedback, s.labelSignature,
      currentRecords, s.currentTurn?.accepted, s.pending === "follow-up" ? s.feedbackProposalId : null, questionTurn?.id]);
    if (s.transcriptSignature !== signature) {
      const top = guideScroll.scrollTop;
      const guideTop = guideScroll.getBoundingClientRect().top;
      const anchor = !following && [...transcript.querySelectorAll("[data-outline-history-id]")].find(
        card => card.getBoundingClientRect().bottom > guideTop
      );
      const anchorOffset = anchor ? anchor.getBoundingClientRect().top - guideTop : 0;
      const focused = document.activeElement;
      const activeControl = focused?.dataset.outlineProposalControl;
      const staticFocused = proposalCard.contains(focused);
      if (proposalCard.parentElement !== proposalFallback) proposalFallback.append(proposalCard);
      transcript.replaceChildren();
      const seen = new Set();
      function appendProposal(record, correlated) {
        seen.add(record.edit.id);
        if (record.edit.id === activeId) transcript.append(proposalCard);
        else transcript.append(pastProposalCard(s, record, correlated));
      }
      let previousTarget = "";
      for (const turn of shown) {
        if (turn.text) {
          const currentRecord = currentRecords.includes(turn.id);
          const accepted = turn.accepted || (currentRecord && s.currentTurn?.accepted);
          const state = accepted ? "✓ 전송됨" : turn.state === "sending" ? "전송 중…" :
            turn.state === "waiting" || currentRecord ? "전송 확인되지 않음" :
              turn.state === "completed" ? "완료됨" : "확인되지 않음";
          const card = plotCard("나", turn.text, state, "author");
          card.dataset.state = turn.state;
          transcript.append(card);
        }
        const related = records.find(record => record.edit.id === turn.action_proposal_id);
        const label = actionResults[turn.action] || (turn.phase === "outline_review" ? "전체 개요 평가" : "");
        const [kind, ...identity] = (turn.work_key || "").split(":");
        const target = identity.join(":");
        const historical = history.get(turn.id);
        const todo = !historical && kind === "todo" ? s.view?.todos.find(item => item.id === target) : null;
        const scope = historical || related?.edit.section || todo?.scope || (kind === "scope" ? target : null);
        const targetKey = JSON.stringify([turn.work_key, scope, historical, todo?.id]);
        const targetLabel = targetKey !== previousTarget
          ? [historical && "이전 대상", scope && sectionName(s, scope), todo && todoTitle(todo)] : [];
        const meta = [label, ...targetLabel].filter(Boolean).join(" · ");
        if (meta) transcript.append(node("p", meta, "outline-task-meta"));
        if (turn.response) {
          const card = plotCard("플롯 및 구성 설계", turn.question ? turn.message : turn.response, "", "agent");
          if (turn.question) card.append(questionBlock(turn.question, turn === questionTurn));
          if (turn.id) card.dataset.outlineHistoryId = turn.id;
          transcript.append(card);
        }
        previousTarget = targetKey;
        if (turn.error || ["failed", "cancelled", "interrupted"].includes(turn.state)) {
          transcript.append(node("p", turn.error || "요청 미완료", "error"));
        }
        const linked = records.find(record => record.edit.id === turn.proposal_id && record.history_record_id === turn.id);
        if (linked && !seen.has(linked.edit.id)) appendProposal(linked, true);
      }
      for (const record of records) if (!seen.has(record.edit.id)) appendProposal(record, false);
      s.transcriptSignature = signature;
      if (staticFocused && focused.isConnected && !focused.hidden) focused.focus({ preventScroll: true });
      else if (activeControl) [...transcript.querySelectorAll("[data-outline-proposal-control]")].find(control =>
        control.dataset.outlineProposalControl === activeControl)?.focus({ preventScroll: true });
      if (!following) {
        const restored = anchor && [...transcript.querySelectorAll("[data-outline-history-id]")].find(
          card => card.dataset.outlineHistoryId === anchor.dataset.outlineHistoryId
        );
        if (restored) guideScroll.scrollTop += restored.getBoundingClientRect().top - guideTop - anchorOffset;
        else guideScroll.scrollTop = top;
      }
    }
    for (const control of transcript.querySelectorAll("[data-outline-proposal-control]")) {
      control.disabled = control.dataset.outlineProposalControl.endsWith(":compare") ?
        conflict(s) || Boolean(s.action || s.opening || s.loadingDraft) : busy(s) || Boolean(s.pending) || conflict(s) ||
          (control.dataset.outlineProposalControl.endsWith(":retry") && s.view?.work_paused);
    }
    return Boolean(questionTurn);
  }

  function loadDialogue(s) {
    if (!s.historyGroup) return;
    const key = JSON.stringify([s.historyGroup, s.view?.history_refs, s.settledRequestId,
      (s.view?.proposal_history || []).map(item => item.history_record_id)]);
    if (key === s.historyLoadKey) return;
    s.historyLoadKey = key;
    const group = s.historyGroup;
    const previous = [];
    (async () => {
      let before = null;
      try {
        do {
          const data = await request("editor-outline-dialogue", { group_id: group, before });
          if (!live(s) || s.historyLoadKey !== key) return;
          previous.push(...(data.turns || []));
          before = data.next_cursor;
        } while (before);
        s.historyUnavailable = false;
        s.turns = previous.reverse();
        const ids = new Set(previous.map(turn => turn.id));
        s.localTurns = s.localTurns.filter(turn => turn === s.currentTurn || !turn.recordIds?.some(id => ids.has(id)));
        render(s);
      } catch (_) {
        // The authoritative card and draft remain accessible if History is unavailable.
        if (live(s) && s.historyLoadKey === key) {
          s.historyUnavailable = true;
          render(s);
        }
      }
    })();
  }

  function beginTurn(s, operation, args) {
    if (!providerAction(s, operation)) return;
    s.startedAt = performance.now();
    const text = args.answer ?? args.request ?? args.topic ?? null;
    s.currentTurn = { text, response: null, accepted: false, state: "sending", operation,
      answerCount: s.view.answers.length, baseline: [...historyRecordIds(s.view)] };
    s.accepted = false;
    s.localTurns.push(s.currentTurn);
    if (text !== null) reply.value = "";
    s.scrollResult = s.currentTurn;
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
    turn.recordIds = [...historyRecordIds(s.view)].filter(id => !turn.baseline.includes(id));
    if (turn.state === "completed" && !turn.recordIds.length && turn.operation !== "add" && !s.view.history_refs) {
      // Older hosts provide only the displayed response, without record IDs.
      const view = s.view;
      const guidance = view.guidance;
      if (guidance) {
        turn.message = guidance.message;
        turn.question = guidance.question;
        turn.response = [turn.message, turn.question].filter(Boolean).join("\n");
        turn.work_key = view.current_todo_id ? "todo:" + view.current_todo_id : "scope:" + (view.current_section || "overall");
        turn.phase = turn.question ? "outline_guide" : null;
        turn.plot_accepted = turn.accepted;
      }
    }
    const loaded = new Set(s.turns.map(item => item.id));
    if (turn.recordIds.some(id => loaded.has(id))) s.localTurns = s.localTurns.filter(item => item !== turn);
    if (turn.state === "failed" && turn.text && !reply.value && s.view.answers.length <= turn.answerCount) reply.value = turn.text;
    if (turn.state === "completed" && s.requestEdit) s.requestEdit = false;
    s.currentTurn = undefined;
    s.feedbackProposalId = undefined;
    s.initialEvaluationActive = false;
    if (result.pending && result.request_id !== turn.id) {
      beginTurn(s, result.pending, {});
      finishTurn(s, result);
    }
  }

  const referenceKey = row => JSON.stringify([row.path, row.line_range?.start, row.line_range?.end]);
  const referenceName = path => coreDocuments.find(([, key]) => key === path)?.[0] || path.split("/").at(-1);
  const referenceChoice = ({ path, line_range }) => ({ path, line_range });
  const referenceLabel = row => {
    const span = row.line_range;
    const label = span ? `${span.start}–${span.end}행` : "전체 문서";
    if (row.status === "reselect") return label + " · 범위 재선택 필요";
    if (row.status === "unavailable") return label + " · 사용 불가";
    if (row.selected_sha256 && row.current_sha256 && row.selected_sha256 !== row.current_sha256) {
      return label + " · 저장 버전 갱신";
    }
    return label;
  };

  function referenceReadOnly(s) {
    return busy(s) || Boolean(s.pending) || conflict(s);
  }

  function syncReferencePicker(s) {
    const picker = s.referencePicker;
    const visible = Boolean(picker);
    referencePanel.hidden = !visible;
    dialog.toggleAttribute("data-reference-picker", visible);
    for (const item of referenceBackground) item.inert = visible;
    referenceOpen.setAttribute("aria-expanded", String(visible));
    referenceOpen.textContent = `참고 자료 선택 · ${s.referenceSelections?.length || 0}개`;
    referenceOpen.disabled = !s.view || s.opening || conflict(s);
    if (!picker) return;
    const readOnly = referenceReadOnly(s);
    const disabled = readOnly || picker.saving || !picker.rows;
    for (const control of referenceFields.querySelectorAll("[data-reference-edit]")) {
      control.disabled = disabled || control.dataset.referenceUnavailable === "true";
    }
    referenceBack.disabled = Boolean(picker.saving);
    referenceUse.disabled = disabled || Boolean(picker.range && !picker.range.valid);
    const summary = element("outline-reference-read-only");
    summary.hidden = !readOnly || picker.saving;
  }

  function closeReferencePicker(s, restore = true) {
    const picker = s.referencePicker;
    if (!picker) return;
    s.referencePicker = undefined;
    syncReferencePicker(s);
    if (!restore) return;
    const focusJump = s.editorJump?.focus;
    if (revealWhenReady(s) && focusJump) return;
    const previous = picker.restore;
    const target = previous?.isConnected && !previous.disabled && previous.getClientRects().length ? previous : referenceOpen;
    // Returning focus is part of closing the picker. It does not supersede a
    // work jump that is still waiting for the draft pane or local input.
    s.restoringReferenceFocus = true;
    try { target.focus({ preventScroll: true }); }
    finally { s.restoringReferenceFocus = false; }
  }

  async function openReferencePicker() {
    const s = current;
    if (!s?.view || conflict(s) || s.opening || s.referencePicker || draftComposition(s)) return;
    const picker = s.referencePicker = { restore: s.referenceFocus || document.activeElement };
    s.referenceFocus = undefined;
    s.more = false;
    element("outline-reference-title").textContent = "참고 자료 선택";
    referenceFields.replaceChildren(node("p", "불러오는 중…", "advice-note"));
    referenceUse.textContent = "참고 자료 사용";
    put("outline-reference-error", "");
    render(s);
    referenceBack.focus({ preventScroll: true });
    try {
      const [currentReferences, inventory] = await Promise.all([
        call("references"), request("editor-references"),
      ]);
      if (!live(s) || s.referencePicker !== picker) return;
      s.referenceSelections = currentReferences.selections;
      picker.rows = currentReferences.selections.map(row => ({ ...row }));
      picker.initial = new Set(picker.rows.map(referenceKey));
      picker.paths = inventory.paths;
      showReferenceList(s);
    } catch (error) {
      if (live(s) && s.referencePicker === picker) {
        referenceFields.replaceChildren();
        put("outline-reference-error", error.message);
      }
    }
  }

  function showReferenceList(s, focusKey, restoreScroll = false) {
    const picker = s.referencePicker;
    const top = restoreScroll ? picker.listTop : referenceScroll.scrollTop;
    picker.range = undefined;
    element("outline-reference-title").textContent = "참고 자료 선택";
    put("outline-reference-error", "");
    const choices = [];
    const paths = new Set([...picker.paths, ...picker.rows.map(row => row.path)]);
    for (const path of paths) {
      const selected = picker.rows.filter(row => row.path === path);
      const checked = selected.length > 0;
      const rows = checked ? selected : [{ path, line_range: null }];
      for (const row of rows) {
        const key = referenceKey(row);
        const group = node("div", undefined, "outline-reference-row");
        group.toggleAttribute("data-checked", checked);
        const choose = savedReferenceCheckbox((label, run) => button(label, run, "advice-option outline-reference-choice"),
          referenceName(path), path, checked, () => {
            if (referenceReadOnly(s)) return;
            if (checked) picker.rows = picker.rows.filter(item => item !== row);
            else if (picker.rows.length < 16) picker.rows.push(row);
            else { put("outline-reference-error", "참고 자료는 최대 16개까지 선택할 수 있습니다."); return; }
            showReferenceList(s, key);
          }, referenceLabel(row));
        choose.dataset.referenceEdit = "";
        choose.dataset.referenceRow = key;
        group.append(choose);
        if (checked && picker.paths.includes(path)) {
          const change = button(row.status === "reselect" ? "범위 재선택" : "범위 변경",
            () => openReferenceRange(s, path, row), "quiet outline-reference-change");
          change.dataset.referenceEdit = "";
          change.setAttribute("aria-label", `${referenceName(path)} ${referenceLabel(row)} ${change.textContent}`);
          group.append(change);
        }
        choices.push(group);
      }
    }
    for (const path of new Set(picker.rows.map(row => row.path))) {
      if (!picker.paths.includes(path)) continue;
      const add = button(`+ ${referenceName(path)}에 줄 범위 추가`, () => openReferenceRange(s, path, null), "quiet outline-reference-add");
      add.dataset.referenceEdit = "";
      add.dataset.referenceUnavailable = String(picker.rows.length >= 16);
      choices.push(add);
    }
    const usage = savedReferenceUsage(picker.rows.length);
    referenceFields.replaceChildren(node("p", "저장된 문서", "advice-caption"), ...choices, node("p", usage.summary, "advice-note"));
    referenceUse.textContent = picker.rows.length ? usage.action : "참고 자료 사용";
    syncReferencePicker(s);
    referenceScroll.scrollTop = top;
    const rows = [...referenceFields.querySelectorAll("[data-reference-row]:not(:disabled)")];
    (rows.find(row => row.dataset.referenceRow === focusKey) || rows[0] || referenceBack).focus({ preventScroll: true });
  }

  async function openReferenceRange(s, path, previous) {
    if (referenceReadOnly(s)) return;
    const picker = s.referencePicker;
    picker.listTop = referenceScroll.scrollTop;
    const range = picker.range = { path, previous, valid: false };
    element("outline-reference-title").textContent = "참고 자료 범위";
    referenceFields.replaceChildren(node("p", "저장된 문서", "advice-caption"),
      node("strong", referenceName(path)), node("p", "불러오는 중…", "advice-note"));
    referenceUse.textContent = "범위 확정";
    put("outline-reference-error", "");
    syncReferencePicker(s);
    referenceScroll.scrollTop = 0;
    referenceBack.focus({ preventScroll: true });
    try {
      const saved = await call("reference-source", { path });
      if (!live(s) || s.referencePicker !== picker || picker.range !== range) return;
      if (!saved.sha256) {
        put("outline-reference-error", "저장된 문서를 사용할 수 없습니다. 돌아가서 참고 자료를 변경하세요.");
        return;
      }
      showReferenceRange(s, range, saved);
    } catch (error) {
      if (live(s) && s.referencePicker === picker && picker.range === range) put("outline-reference-error", error.message);
    }
  }

  function showReferenceRange(s, range, saved) {
    const picker = s.referencePicker;
    const existing = range.previous?.line_range;
    let useLines = Boolean(saved.lines && (existing || !range.previous));
    const field = (label, input) => {
      const wrapper = node("label", undefined, "advice-field");
      wrapper.append(node("span", label), input);
      return wrapper;
    };
    const controls = savedReferenceRangeFields(saved, existing, node, field);
    controls.start.id = "outline-reference-start";
    controls.end.id = "outline-reference-end";
    const inputs = node("div", undefined, "outline-reference-range-fields");
    inputs.append(...controls.fields);
    const whole = button("전체 문서", () => choose(false));
    const lines = button("줄 범위", () => choose(true));
    lines.dataset.referenceUnavailable = String(!saved.lines);
    const modes = node("div", undefined, "outline-reference-range-modes");
    modes.append(whole, lines);
    for (const control of [whole, lines, controls.start, controls.end]) control.dataset.referenceEdit = "";
    const hint = saved.lines ? `1–${saved.lines}행에서 선택할 수 있습니다.` : "저장된 문서에 줄이 없습니다.";
    const limits = node("p", hint, "advice-note");
    function update() {
      const span = useLines ? controls.read() : null;
      const choice = { path: range.path, line_range: span };
      const duplicate = picker.rows.some(row => row !== range.previous && referenceKey(row) === referenceKey(choice));
      const error = span?.error || (duplicate ? "이미 선택한 참고 자료 범위입니다." : "");
      range.valid = !error;
      range.choice = choice;
      controls.start.setAttribute("aria-invalid", String(Boolean(span?.startInvalid)));
      controls.end.setAttribute("aria-invalid", String(Boolean(span?.endInvalid)));
      put("outline-reference-error", error);
      syncReferencePicker(s);
    }
    function choose(partial) {
      useLines = partial;
      whole.setAttribute("aria-pressed", String(!partial));
      lines.setAttribute("aria-pressed", String(partial));
      inputs.hidden = !partial;
      update();
    }
    range.confirm = () => {
      const row = { ...range.choice, pending_sha256: useLines ? saved.sha256 : null };
      if (range.previous) picker.rows[picker.rows.indexOf(range.previous)] = row;
      else picker.rows.push(row);
      showReferenceList(s, referenceKey(row), true);
    };
    controls.start.addEventListener("input", update);
    controls.end.addEventListener("input", update);
    referenceFields.replaceChildren(node("p", "저장된 문서", "advice-caption"), node("strong", referenceName(range.path)),
      node("p", `저장본 ${saved.sha256.slice(0, 7)} · ${saved.lines}행`, "advice-note"), modes, inputs, limits);
    choose(useLines);
    (useLines ? controls.start : whole).focus({ preventScroll: true });
  }

  async function applyReferenceChoices() {
    const s = current;
    const picker = s?.referencePicker;
    if (!picker?.rows || referenceUse.disabled || referenceReadOnly(s)) return;
    if (picker.range) { picker.range.confirm(); return; }
    picker.saving = true;
    s.action = "replace-references";
    put("outline-reference-error", "");
    render(s);
    const staged = picker.rows.filter(row => row.pending_sha256);
    try {
      await flushDraft(s);
      if (!live(s) || s.referencePicker !== picker) return;
      const result = await call("replace-references", {
        ...qualified(s), references: picker.rows.map(referenceChoice),
        reselect: staged.filter(row => picker.initial.has(referenceKey(row))).map(referenceChoice),
        expected_versions: staged.map(row => ({ ...referenceChoice(row), sha256: row.pending_sha256 })),
      });
      if (!live(s) || s.referencePicker !== picker) return;
      snapshot(s, result);
      closeReferencePicker(s);
    } catch (error) {
      if (live(s) && s.referencePicker === picker) put("outline-reference-error", error.message);
    } finally {
      if (live(s)) {
        picker.saving = false;
        s.action = undefined;
        render(s);
        schedulePoll(s);
      }
    }
  }

  function backFromReferencePicker(s) {
    const picker = s.referencePicker;
    if (picker?.saving) return;
    if (picker?.range) showReferenceList(s, picker.range.previous && referenceKey(picker.range.previous), true);
    else {
      closeReferencePicker(s);
      render(s);
    }
  }

  function render(s) {
    const guideVisible = guideScroll.clientHeight > 0;
    // The composer and proposal can change scroll geometry as a request
    // settles. Only a reader who moved away from our last position opts out.
    const following = Boolean(s.scrollResult) || (guideVisible
      ? followingDialogue() || guideScroll.scrollTop === s.followedGuideTop
      : !s.guideDrawn || s.followedGuideTop !== undefined);
    const view = s.view;
    const locked = busy(s);
    const reviewing = locked || Boolean(s.pending);
    const evaluation = evaluating(s);
    const protectedTarget = protectedDraft(s);
    const waiting = pendingProvider(s);
    const recovering = conflict(s);
    const opened = Boolean(view?.preview_open);
    const loaded = s.draftLoaded && s.loadedRevision === view?.revision;
    const fresh = view?.evaluation_state === "current" && !hasLocal(s) && !s.edit && !recovering;
    const currentStatus = fresh ? view.status : "evaluation_needed";
    const intro = Boolean(view?.blank && !opened && !view.can_preview && !recovering && s.pane === "guide");
    const currentProposal = proposalCurrent(s);
    const retained = view?.proposal_history || [];
    const proposal = view?.proposed_edit || (!retained.length ? s.lastProposal : null);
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
      put("outline-counts", count);
      put("outline-evaluation-state", wholeReviewLabels[hasLocal(s) || s.edit ? "stale" : view.evaluation_state]);
    } else {
      put("outline-counts", "");
      put("outline-evaluation-state", "");
    }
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
    const showStructured = draftReader && s.draftLoaded && opened && !recovering && structuredMode(s) && s.draftProjection?.available;
    const notices = s.persistenceNotices || [];
    const checkpoint = showStructured && (!compact.matches || s.pane === "draft") ? notices.find(notice =>
      notice.area === "checkpoint" && notice.retryable && checkpointFailureCodes.has(notice.code)) : null;
    put("outline-draft-status", recovering ? "" : isContext ? "" : isComparison ?
      (s.comparison?.historical ? "이전 제안 · 읽기 전용" : s.comparison?.stale ? "이전 제안 · 초안 변경됨" : "읽기 전용 · 초안 변경은 명시적으로 적용") :
      isOriginal ? "읽기 전용" :
      (view?.restored_work ? "복원된 임시 초안" : "임시 초안") +
        ([...s.fieldEdits.values()].some(entry => entry.error) ? " · 미반영 입력 있음" :
          checkpoint ? " · 미보관" : storageWarning ? " · 자동 보존 상태 확인 필요" :
            hasLocal(s) || s.edit ? " · 로컬 변경 사항 보존 중…" : " · 자동 보존") + " · 편집기에서 저장");
    const reviewFocused = sectionReview.contains(document.activeElement);
    workingArea.hidden = !draftReader || recovering;
    const sectionCount = view?.section_states?.length || 0;
    const hasSections = draftReader && !recovering && sectionCount > 0;
    sectionReview.hidden = !hasSections;
    sectionContent.hidden = !s.sectionsExpanded;
    const sectionLabel = "항목 상태 " + (s.sectionsExpanded ? "숨기기" : "표시") + " (" + sectionCount + ")";
    if (sectionToggle.textContent !== sectionLabel) sectionToggle.textContent = sectionLabel;
    sectionToggle.setAttribute("aria-expanded", String(s.sectionsExpanded));
    draft.hidden = !draftReader || !s.draftLoaded || recovering || !opened || showStructured;
    draft.readOnly = !opened || !loaded || protectedTarget || s.loadingDraft || recovering ||
      ["apply", "apply-edit", "preview", "defer", "close", "discard", "resolve-recovery", "interrupt"].includes(s.action);
    draftPrompt.hidden = !draftReader || (opened && (loaded || showStructured && Boolean(s.edit))) || recovering;
    draftPrompt.querySelector("p").textContent = opened ? "현재 작업 중인 개요를 불러오세요." : "전체 개요를 편집하려면 초안을 여세요.";
    controls.preview.textContent = opened ? "초안 다시 불러오기" : "초안 열기";
    controls.preview.hidden = !view || (opened ? loaded : !view.can_preview) || recovering;
    controls.preview.disabled = locked || s.dirty || draftComposition(s);
    const primary = primaryScope(s);
    const relation = primary ? `${primary.kind}:${primary.todo?.id || primary.key}` : "";
    if (s.relatedWork !== relation) {
      s.relatedWork = relation;
      s.relatedOpen = false;
      s.relatedFocus = undefined;
    }
    const related = [...new Set((primary?.todo?.related_sections || []).filter(key => key !== primary.key && editorNode(s, key)))];
    if (!related.includes(s.relatedFocus)) s.relatedFocus = undefined;
    structuredEditor.render({ visible: showStructured, projection: s.draftProjection,
      states: new Map((view?.section_states || []).map(item => [item.section, item])),
      preset: presetLabels[view?.preset], primary, related, relatedOpen: s.relatedOpen,
      relatedFocus: s.relatedFocus, focus: s.editorFocus, pending: s.fieldEdits, composing: draftComposition(s),
      record: s.record, readOnly: protectedTarget || (!loaded && !s.edit) || Boolean(s.action) || s.loadingDraft ||
        s.draftProjection !== s.loadedProjection,
      localActionsLocked: protectedTarget || Boolean(s.action || s.edit || draftComposition(s)),
      navigationLocked: protectedTarget || Boolean(draftComposition(s) || hasLocal(s) || s.edit) || !loaded });
    element("outline-markdown-tools").hidden = draft.hidden || !s.loadedProjection;
    element("outline-structured-return").disabled = locked || draftComposition(s);
    put("outline-markdown-notice", !draft.hidden && s.loadedProjection?.available === false ? s.loadedProjection.reason : "");
    if (reviewFocused && !hasSections && draftReader && !recovering && !protectedTarget) focusDraft(s);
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
    const selectedTodo = (view?.todos || []).find(todo => todo.id === s.selectedTodoId);
    const selectedFocus = view?.structured ? localFocus(s, true) : null;
    renderWorkHeading(s, activeTodo, selectedTodo, recommended, selectedFocus);
    const recommendationReason = recommended ? view.display_recommendation_reason ?? view.recommendation_reason : "";
    put("outline-recommendation-reason", recommendationReason);
    put("outline-review-recommendation", view?.review_recommendation ? "전체 평가 권유 · " + view.review_recommendation : "");
    controls["start-recommended"].hidden = !recommended?.actions?.includes("start") || recommended.id === activeTodo?.id || recovering;
    controls["start-recommended"].disabled = reviewing || recovering;
    element("outline-work-paused").hidden = !view?.work_paused;
    element("outline-recommendation-details").hidden = !(recommendationReason || view?.review_recommendation);
    const recordedGuidance = s.turns.some(turn => turn.response) || s.localTurns.some(turn => turn.response);
    put("outline-dialogue-warning", s.historyUnavailable ? "현재 응답 · 대화 기록 조회 불가" : "");
    const showGuidance = view?.discussion_restored || !recordedGuidance || s.historyUnavailable;
    put("outline-edit-label", currentProposal ? "수정 제안" : s.lastProposalState ||
      (proposal && (hasLocal(s) || proposal.basis_sha256 !== view?.draft_sha256) ? "오래된 제안 · 초안 변경됨" : "이전 제안"));
    put("outline-edit-target", proposal?.section ?
      "대상 · " + sectionName(s, proposal.section) + (proposal.preset && !view?.preset ? " · " + presetLabels[proposal.preset] : "") : "");
    const matchingPreset = !proposal?.preset || view?.preset === proposal.preset ||
      (!view?.preset && chooser.value === proposal.preset);
    put("outline-edit-reason", proposal ? proposal.message + (currentProposal && !matchingPreset ?
      " 이 제안을 적용하려면 " + presetLabels[proposal.preset] + " 유형을 선택하세요." : "") : "");
    const retainedProposal = retained.find(item => item.edit.id === proposal?.id);
    put("outline-edit-record-warning", retainedProposal && !retainedProposal.history_record_id ? "대화 기록 연결 정보 없음" : "");
    put("outline-edit-before", proposal?.original);
    put("outline-edit-after", proposal?.replacement);
    proposalCard.hidden = !proposal || recovering || (!currentProposal && retained.some(item => item.edit.id === proposal.id));
    proposalCard.dataset.outlineProposalId = proposal?.id || "";
    proposalCard.toggleAttribute("data-previous", !currentProposal);
    if (s.rejectId && s.rejectId !== proposal?.id) clearReject(s);
    element("outline-reject-reason").hidden = !s.rejectId || !currentProposal;
    for (const action of ["apply-edit", "preview-edit", "discuss-edit", "reject-edit"]) {
      controls[action].hidden = !currentProposal || recovering;
      controls[action].disabled = locked || Boolean(s.pending) || recovering || (action === "apply-edit" && !matchingPreset);
    }
    // Comparison is read-only, including during an exclusive automatic write.
    controls["preview-edit"].disabled = !currentProposal || recovering || s.opening || s.loadingDraft || Boolean(s.action);
    controls["confirm-reject"].disabled = reviewing || !currentProposal || (!rejectChoice.value && !rejectCustom.value.trim());
    controls["omit-reject-reason"].disabled = reviewing || !currentProposal;
    rejectChoice.disabled = rejectCustom.disabled = reviewing || !currentProposal;
    const questionInTranscript = drawTranscript(s, following);
    const question = !questionInTranscript ? currentQuestion(s) : null;
    put("outline-message", view?.discussion_restored && s.guidance ?
      (questionInTranscript ? "이전 논의 이어가기" : "이전 논의 이어가기 · " + s.guidance.message) :
      (showGuidance || question) && !questionInTranscript ? s.guidance?.message : "");
    const fallbackQuestion = element("outline-question");
    fallbackQuestion.hidden = !question;
    if (question && fallbackQuestion.querySelector(".outline-question-text")?.textContent !== question) {
      questionBlock(question, true, fallbackQuestion);
    } else if (!question) {
      fallbackQuestion.replaceChildren();
      fallbackQuestion.removeAttribute("data-outline-current-question");
    }
    if (question || questionInTranscript) reply.setAttribute("aria-describedby", "outline-current-question-text");
    else reply.removeAttribute("aria-describedby");

    const change = !hasLocal(s) && view?.switch_suggestion;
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
    reply.placeholder = view?.blank && !view.answers.length ? "아이디어를 한 줄로 작성하세요" : "답변 또는 추가 논의 주제 (선택)";
    put("outline-reply-label", s.requestEdit ? "내 수정 요청" : "내 답변 / 논의 주제 (선택)");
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
    for (const action of ["reevaluate", "more-reevaluate", "confirm-completion", "more-confirm-completion"]) {
      controls[action].disabled = locked || recovering || Boolean(s.queuedReview);
    }
    for (const action of ["finish-work", "more-finish-work"]) {
      controls[action].hidden = Boolean(view?.work_paused);
      controls[action].disabled = locked || recovering || !view;
    }
    for (const action of ["resume-work", "more-resume-work"]) {
      controls[action].hidden = !view?.work_paused;
      controls[action].disabled = locked || recovering || Boolean(s.pending);
    }
    put("outline-queued-review", s.queuedReview ? (s.queuedReview === "confirm-completion" ? "완성 확인 예약됨" : "전체 평가 예약됨") : "");
    controls["cancel-queued-review"].hidden = !s.queuedReview;
    controls["cancel-queued-review"].disabled = Boolean(s.action) || recovering;
    controls["choose-preset"].disabled = locked || recovering || (!view?.can_preview && view?.blank);
    controls["request-edit"].disabled = reviewing || recovering || !opened;
    controls.interrupt.hidden = !s.pending || !s.requestId;
    controls.interrupt.disabled = Boolean(s.action);
    const deferral = selectedFocus || view?.current_section || view?.guidance?.focus?.section;
    controls.defer.textContent = view?.structured && deferral ? "보류: " + sectionName(s, deferral) : "이 항목 보류";
    controls.defer.hidden = !opened || !deferral || deferral === "overall" || sectionDeferred(s, deferral) || recovering;
    controls.defer.disabled = locked || recovering;
    element("outline-deferred").querySelectorAll("button").forEach(control => { control.disabled = locked || recovering || !opened; });
    controls["markdown-mode"].hidden = !opened || !loaded || !structuredMode(s) || recovering;
    controls["structured-mode"].hidden = !opened || !s.draftLoaded || structuredMode(s) || recovering;
    controls["markdown-mode"].disabled = controls["structured-mode"].disabled = locked || draftComposition(s);
    controls.more.disabled = !view || recovering;
    controls.more.setAttribute("aria-expanded", String(s.more && !recovering));
    element("outline-more-menu").hidden = !s.more || recovering;
    controls.discard.disabled = locked || recovering;
    element("outline-discard-confirmation").hidden = !s.confirmDiscard;
    controls["confirm-discard"].disabled = locked || recovering;
    controls.close.disabled = !view || s.opening || s.loadingDraft || (locked && !waiting);
    controls.close.textContent = waiting ? "편집기로 돌아가기" : "닫기";
    controls.apply.disabled = locked || !opened || !loaded || recovering || s.confirmDiscard || Boolean(s.referencePicker);
    syncReferencePicker(s);
    const retryCheckpoint = controls["retry-checkpoint"];
    const localCheckpoint = element("outline-checkpoint-local");
    localCheckpoint.hidden = !checkpoint;
    if (checkpoint && retryCheckpoint.parentElement !== localCheckpoint) localCheckpoint.append(retryCheckpoint);
    else if (!checkpoint && retryCheckpoint.parentElement === localCheckpoint) element("outline-recovery-warning").after(retryCheckpoint);
    retryCheckpoint.hidden = recovering || !view || !notices.some(notice => notice.retryable);
    retryCheckpoint.disabled = locked || recovering;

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
    let info = s.error || (waiting ? "" : s.completionNotice || view?.notice);
    put(status.id, info);
    status.classList.toggle("error", Boolean(s.error && !protectedTarget));
    put("outline-review-warning", s.reviewWarning);
    const recoveryWarning = checkpoint ? notices.filter(notice => notice !== checkpoint && notice.area !== "saved_review")
      .map(notice => notice.message).join(" ") : s.recoveryWarning;
    put("outline-recovery-warning", recoveryWarning);
    put("outline-history-warning", s.historyWarning);
    if (protectedTarget) draft.setAttribute("aria-describedby", overlay.id);
    else draft.removeAttribute("aria-describedby");
    renderTodos(s);
    renderSections(s, fresh);
    renderContext(s);
    if (!following) s.followedGuideTop = undefined;
    if (guideScroll.clientHeight > 0) {
      if (following) {
        const currentBlock = guideScroll.querySelector("[data-outline-current-question]");
        if (currentBlock) revealQuestion(currentBlock);
        else guideScroll.scrollTop = guideScroll.scrollHeight;
        s.followedGuideTop = guideScroll.scrollTop;
      }
      s.guideDrawn = true;
      s.scrollResult = undefined;
    }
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
    if (result.reference_selections) s.referenceSelections = result.reference_selections;
    if (old && view.revision > old.revision) for (const entry of s.fieldEdits.values()) {
      if (!entry.applied && entry.revision !== view.revision) {
        entry.stale = true;
        entry.error = "현재 초안이 변경되었습니다. 이 입력을 복사해 현재 대상에 붙여 넣을 수 있습니다.";
      }
    }
    for (const [key, label] of Object.entries(view.scope_labels || {})) s.scopeLabels.set(key, label);
    const known = new Set(["overall", ...view.section_states.map(item => item.section), ...view.sections.map(item => item.key)]);
    if ((!view.structured && old && old.current_section !== view.current_section) || !known.has(s.requestedSection)) {
      s.requestedSection = undefined;
    }
    if (!known.has(s.selectedSection)) s.selectedSection = undefined;
    if (view.structured && s.caretRequested && s.draftLoaded && s.loadedRevision === view.revision && !hasLocal(s)) {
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
      s.turns = [];
      s.localTurns = [];
      s.historyLoadKey = undefined;
      s.historyUnavailable = false;
      s.transcriptSignature = undefined;
      s.scrollResult = undefined;
      s.followedGuideTop = undefined;
    }
    if (view.history_refs) {
      const activeIds = historyRecordIds(view);
      s.turns = s.turns.filter(turn => activeIds.has(turn.id));
      if (old && [...historyRecordIds(old)].some(id => !activeIds.has(id))) {
        s.localTurns = s.localTurns.filter(turn => turn === s.currentTurn);
      }
    }
    finishTurn(s, result);
    if (result.error) s.error = result.error;
    s.guidance = view.guidance;
    if (result.completion_checked) s.completionNotice = "현재 평가 결과 · " + (writingLabels[view.status] || "평가 필요") +
      (view.actual_required_unmet ? " · 필수 내용 미충족" : "");
    if (view.proposed_edit) {
      if (s.lastProposal?.id !== view.proposed_edit.id) s.lastProposalState = "";
      s.lastProposal = view.proposed_edit;
      s.lastProposalState = "";
    }
    if (s.comparison && !s.comparison.historical && (view.proposed_edit?.id !== s.comparison.id || view.draft_sha256 !== s.comparison.digest)) {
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
    acceptWorkJump(s);
    revealWhenReady(s);
    loadDialogue(s);
    return true;
  }

  async function readWorkingDraft(s) {
    const result = await call("document", { source: "draft" });
    if (!live(s) || s.dirty || result.revision !== s.view.revision) return false;
    const payload = result.structured_editor;
    const projection = payload?.revision === result.revision && payload.state_revision === result.state_revision ? payload : null;
    s.raw = result.buffer;
    s.draftLoaded = true;
    s.loadedRevision = result.revision;
    s.loadedProjection = projection;
    if (projection?.available || !s.fieldEdits.size || !s.draftProjection?.available) s.draftProjection = projection;
    s.editorNodes = new Map((projection?.nodes || []).map(item => [item.key, item]));
    for (const [key, entry] of s.fieldEdits) {
      if (entry.applied) s.fieldEdits.delete(key);
      else if (!s.editorNodes.has(key) || entry.revision !== result.revision) {
        entry.stale = true;
        entry.error = "현재 초안에서 같은 편집 대상을 확인할 수 없습니다. 이 입력을 복사할 수 있습니다.";
      }
    }
    if (!s.draftMode || (structuredMode(s) && !projection?.available && !s.fieldEdits.size)) {
      s.draftMode = projection?.available ? "structured" : "markdown";
    }
    if (s.directTarget?.key !== "overall" && !editorNode(s, s.directTarget?.key)) s.directTarget = undefined;
    if (draft.value !== normalizeLineEndings(result.buffer)) {
      const selection = [draft.selectionStart, draft.selectionEnd, draft.selectionDirection];
      const top = draft.scrollTop;
      draft.value = result.buffer;
      draft.setSelectionRange(...selection);
      draft.scrollTop = top;
    }
    render(s);
    revealWhenReady(s);
    return true;
  }

  async function loadDraft(s, force = false) {
    if (!live(s) || s.dirty || s.edit || s.loadingDraft || draftComposition(s) || conflict(s) || !s.view.preview_open) return false;
    if (!force && s.draftLoaded && s.loadedRevision === s.view.revision) return true;
    s.loadingDraft = true;
    render(s);
    try { return await readWorkingDraft(s); }
    finally {
      s.loadingDraft = false;
      if (live(s)) { render(s); revealWhenReady(s); }
    }
  }

  function focusDraft(s) {
    if (!live(s) || s.reader !== "draft") return;
    if (structuredMode(s)) structuredEditor.focus(s.editorFocus);
    else if (!draft.hidden) draft.focus();
  }

  async function switchDraftMode(mode, key) {
    const s = current;
    if (!s?.view?.preview_open || conflict(s) || protectedDraft(s) || draftComposition(s) || s.action) return;
    const note = editorNode(s, key);
    try {
      await flushDraft(s);
      if (!live(s)) return;
      if (!await loadDraft(s, true)) throw new Error("최신 초안을 다시 불러온 뒤 보기를 전환하세요.");
      if (mode === "structured" && !s.draftProjection?.available) {
        s.error = s.draftProjection?.reason || "현재 초안에서 문서형 편집을 열 수 없습니다.";
        render(s);
        return;
      }
      s.draftMode = mode;
      s.targetSerial++;
      s.reader = s.pane = "draft";
      s.error = "";
      s.more = false;
      render(s);
      focusDraft(s);
      if (mode === "markdown" && note?.kind === "unclassified") {
        const matches = [...s.editorNodes.values()].filter(item => item.kind === "unclassified" &&
          item.parent === note.parent && item.value === note.value);
        if (matches.length === 1) {
          const offset = normalizeLineEndings([...s.raw].slice(0, matches[0].start).join("")).length;
          draft.setSelectionRange(offset, offset);
        }
      }
    } catch (error) {
      if (live(s)) { s.error = error.message; render(s); }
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

  async function writeField(s, key, entry) {
    const revision = entry.revision;
    const result = await call("edit-structured", { ...qualified(s), change: { kind: "set-field", key, value: entry.value } });
    if (!live(s)) return;
    const committed = result.outline.revision;
    if (s.fieldEdits.get(key) === entry) entry.applied = true;
    for (const queued of s.fieldEdits.values()) {
      if (!queued.stale && queued.revision === revision) queued.revision = committed;
    }
    snapshot(s, result);
    if (!await readWorkingDraft(s)) throw new Error("입력은 반영했습니다. 최신 초안을 다시 불러오세요.");
  }

  async function flushFields(s) {
    if (!s.fieldEdits.size || !live(s)) return;
    if (draftComposition(s)) throw new Error("계속하기 전에 개요 작성을 마치세요.");
    if (protectedDraft(s)) throw new Error("평가 또는 업데이트가 끝나면 입력을 반영할 수 있습니다.");
    while (live(s) && s.fieldEdits.size && !draftComposition(s)) {
      const [key, entry] = s.fieldEdits.entries().next().value;
      if (entry.applied) {
        if (!await readWorkingDraft(s)) throw new Error("입력은 반영했습니다. 최신 초안을 다시 불러오세요.");
        continue;
      }
      if (entry.error) throw new Error(entry.error);
      if (entry.revision === s.view.revision && s.loadedRevision !== entry.revision) {
        if (!await readWorkingDraft(s)) throw new Error("최신 초안을 다시 불러온 뒤 이 입력을 확인하세요.");
        if (!live(s) || draftComposition(s)) return;
        if (s.fieldEdits.get(key) !== entry) continue;
      }
      if (entry.revision !== s.view.revision || s.loadedRevision !== entry.revision || !editorNode(s, key)) {
        entry.stale = true;
        entry.error = "현재 초안에서 같은 편집 대상을 확인할 수 없습니다. 이 입력을 복사할 수 있습니다.";
        throw new Error(entry.error);
      }
      s.edit = writeField(s, key, entry).catch(async error => {
        if (live(s)) {
          const pending = s.fieldEdits.get(key);
          if (pending && !pending.applied) pending.error = error.message;
          // A state-only change can be retried with the same text and key.
          // A changed draft invalidates the captured identity in snapshot().
          try { await refresh(s); } catch (_) { /* Keep the entered value and original error. */ }
        }
        throw error;
      }).finally(() => { s.edit = undefined; });
      await s.edit;
      if (live(s)) render(s);
    }
  }

  async function flushDraft(s, automatic = false) {
    clearTimeout(s.editTimer);
    if (s.edit) await s.edit;
    if (!live(s) || automatic && draftComposition(s)) return;
    if (s.fieldFlush) return s.fieldFlush;
    if (s.fieldEdits.size) {
      s.fieldFlush = flushFields(s).finally(() => { s.fieldFlush = undefined; });
      return s.fieldFlush;
    }
    if (!s.dirty) return;
    if (s.composingDraft) throw new Error("계속하기 전에 개요 작성을 마치세요.");
    if (s.loadedRevision !== s.view.revision) {
      throw new Error("개요가 변경되었습니다. 새로운 로컬 텍스트는 보존됩니다. 교체하기 전에 현재 초안을 다시 여세요.");
    }
    const raw = s.raw;
    const revision = s.loadedRevision;
    s.dirty = false;
    // Raw edits preserve their existing document-revision contract.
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
    if (s.dirty && s.raw !== raw) await flushDraft(s, automatic);
    if (live(s)) render(s);
  }

  function settleRequest(s, prior) {
    if (s.pending) return;
    s.pendingFocus = undefined;
    if (automaticWrites.has(prior) && !hasLocal(s) && !s.referencePicker) {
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
    if (s.edit || s.action || draftComposition(s)) {
      schedulePoll(s);
      return;
    }
    try {
      if (s.queuedReview && hasLocal(s) && !protectedDraft(s)) {
        try { await flushDraft(s, true); }
        catch (error) { if (live(s)) s.error = error.message; }
      }
      await refresh(s);
      if (!protectedDraft(s) && s.fieldEdits.size && [...s.fieldEdits.values()].every(entry => !entry.error)) scheduleEdit(s);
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
    else if (dialog.open) focusDraft(s);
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
    if (result.pending === "follow-up") {
      s.feedbackProposalId = identity;
      beginTurn(s, "follow-up", {});
    }
    if (!snapshot(s, result)) return;
    s.lastProposalState = "적용된 제안";
    s.comparison = undefined;
    s.reader = "draft";
    s.pane = "guide";
    await loadDraft(s);
    render(s);
  }

  async function compareProposal(s, identity) {
    if (!proposalCurrent(s, identity)) {
      const record = s.view.proposal_history?.find(item => item.edit.id === identity);
      if (!record) throw new Error("선택한 이전 제안을 찾을 수 없습니다.");
      s.comparison = { id: identity, before: record.edit.original, after: record.edit.replacement, historical: true };
      s.comparisonSide = "after";
      s.reader = "comparison";
      s.pane = "draft";
      original.value = record.edit.replacement;
      render(s);
      compareButtons.find(control => control.dataset.outlineCompare === "after")?.focus();
      return;
    }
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
    if (s?.referencePicker) return;
    if (s?.view && reviewActions.has(action) && s.pending && !protectedDraft(s) && !s.action && !s.queuedReview) {
      s.action = "queue-review";
      try {
        if (draftComposition(s) || s.composingReply) throw new Error("계속하기 전에 작성을 마치세요.");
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
        (providerAction(s, action) && s.pending)) return;
    const interruptId = action === "interrupt" ? s.requestId : undefined;
    if (action === "interrupt" && !interruptId) return;
    if (conflict(s) && !["resolve-recovery", "close"].includes(action)) return;
    if (draftComposition(s) || s.composingReply) {
      s.error = "계속하기 전에 작성을 마치세요.";
      render(s);
      return;
    }
    const chosenTodo = args.todo_id ? s.view.todos.find(todo => todo.id === args.todo_id) : null;
    const record = action === "edit-structured" ? s.record : null;
    s.action = action;
    s.error = "";
    s.completionNotice = undefined;
    if (action === "follow-up") s.feedbackProposalId = args.proposal_id;
    beginTurn(s, action, args);
    if (providerAction(s, action)) {
      s.historyWarning = "";
      reportHistoryWarning?.("");
    }
    render(s);
    let openAfterRecovery = false;
    try {
      if (action === "interrupt") {
        clearTimeout(s.editTimer);
        if (s.edit) await s.edit;
      } else if (!["discard", "preview-edit", "cancel-queued-review"].includes(action)) await flushDraft(s);
      if (!live(s)) return;
      // An ordinary Plot turn can advance review state while an action is
      // being selected. Refresh before using its expected state revision.
      if (s.pending && !["cancel-queued-review", "finish-work"].includes(action)) await refresh(s);
      if (!live(s) || (providerAction(s, action) && s.pending)) return;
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
      if (action === "edit-structured" && (!editorNode(s, args.change.key) || s.loadedRevision !== s.view.revision ||
          record && record.revision !== s.view.revision)) {
        throw new Error("초안이 변경되었습니다. 현재 기록을 다시 확인하세요.");
      }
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
        if (action === "reject-edit" && result.pending === "follow-up") {
          s.feedbackProposalId = args.proposal_id;
          beginTurn(s, "follow-up", {});
        }
        if (action === "start-todo" && chosenTodo && targetSerial === s.targetSerial) {
          s.startIntent = { id: chosenTodo.id, serial: targetSerial };
        }
        if (!snapshot(s, result)) return;
        if (action === "edit-structured") {
          if (record === s.record) s.record = undefined;
          await loadDraft(s, true);
          const change = args.change;
          const destination = change.title ? [...s.editorNodes.values()].find(item => item.kind === "record" &&
            item.title === change.title && item.parent === record?.group)?.key : change.kind === "delete-record" ? record?.group : change.key;
          if (destination) queueEditorJump(s, destination, true);
        }
        if (action === "interrupt") {
          settleRequest(s, prior);
          if (!hasLocal(s) && !s.edit && s.view.preview_open) await loadDraft(s);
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
          clearReject(s);
          s.comparison = undefined;
          if (s.reader === "comparison") s.reader = "draft";
        }
        if (action === "decide-todo") {
          s.reasonOpen = false;
          decisionReason.value = "";
        }
        if (action === "start-todo") {
          clearReject(s);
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
          s.draftMode = undefined;
          s.draftProjection = s.loadedProjection = undefined;
          s.editorNodes.clear();
          s.directTarget = s.editorJump = s.startIntent = undefined;
          structuredEditor.reset();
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
          focusDraft(s);
        }
        if (s.pending) schedulePoll(s);
        else if (s.currentTurn && providerAction(s, action)) {
          // Provider-free empty/initial paths have no actual transmission.
          const turn = s.currentTurn;
          s.localTurns = s.localTurns.filter(item => item !== turn);
          s.currentTurn = undefined;
          s.initialEvaluationActive = false;
        }
      }
    } catch (error) {
      if (live(s)) {
        retainHistory(s, error);
        if (record && s.record === record) record.error = error.message;
        else s.error = error.message;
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
        revealWhenReady(s);
        schedulePoll(s);
        if (action === "interrupt" && hasLocal(s) && !protectedDraft(s)) scheduleEdit(s);
      }
    }
    if (openAfterRecovery && live(s)) {
      loadDialogue(s);
      try { await opened(s); } catch (error) { s.error = error.message; render(s); }
    }
  }

  function draftFocus(s, includeDeferred = false) {
    if (!s.draftLoaded || s.loadedRevision !== s.view.revision || hasLocal(s) || s.reader !== "draft") return null;
    if (structuredMode(s)) {
      const key = s.editorFocus;
      return editorNode(s, key) && (includeDeferred || !sectionDeferred(s, key)) ? key : null;
    }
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
    if (!s?.view?.structured || s.reader !== "draft" || protectedDraft(s) || structuredMode(s)) return;
    s.requestedSection = undefined;
    s.caretRequested = true;
    s.targetSerial++;
    if (!hasLocal(s)) s.selectedSection = draftFocus(s, true);
    render(s);
  }

  async function select(pane) {
    const s = current;
    if (!s?.view || s.referencePicker || conflict(s) || draftComposition(s)) return;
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
      try { await loadDraft(s); if (!revealWhenReady(s)) focusDraft(s); }
      catch (error) { s.error = error.message; render(s); }
    } else if (pane === "draft" && s.view.can_preview && !busy(s)) {
      if (s.view.blank && !s.view.preset) chooser.focus();
      else perform("preview", { preset: null });
    }
  }

  async function showOriginal() {
    const s = current;
    if (!s?.view || conflict(s) || draftComposition(s)) return;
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
    closeReferencePicker(s, false);
    current = undefined;
    structuredEditor.reset();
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
      raw: "", readSerial: 0, scopeLabels: new Map(), targetSerial: 0, turns: [], localTurns: [], ideaHistoryOpen: new Set(),
      editorNodes: new Map(), fieldEdits: new Map()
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

  async function editRecord(kind, key, direction, confirmed = false) {
    const s = current;
    const item = s && editorNode(s, key);
    if (!item || busy(s) || draftComposition(s) || !structuredMode(s)) return;
    if (kind === "move-record") {
      await perform("edit-structured", { change: { kind, key, direction } });
      return;
    }
    if (confirmed) {
      const record = s.record;
      if (!record || record.key !== key || record.kind !== kind) return;
      const change = kind === "delete-record" ? { kind, key, confirmed: true } : { kind, key, title: record.title };
      if (kind === "rename-record") change.confirmed = true;
      await perform("edit-structured", { change });
      return;
    }
    try {
      await flushDraft(s);
      if (!live(s) || !editorNode(s, key) || protectedDraft(s) || s.loadedRevision !== s.view.revision) return;
      const currentItem = editorNode(s, key);
      s.record = { kind, key, revision: s.view.revision, title: "", oldTitle: currentItem.title, label: currentItem.label,
        group: kind === "add-record" ? key : currentItem.parent,
        contents: kind === "delete-record" ? [...s.raw].slice(currentItem.start, currentItem.end).join("") : "" };
      render(s);
    } catch (error) {
      if (live(s)) { s.error = error.message; render(s); }
    }
  }

  function cancelRecord() {
    const s = current;
    if (!s?.record || s.action || draftComposition(s)) return;
    const { key, kind } = s.record;
    s.record = undefined;
    render(s);
    structuredEditor.focusRecordControl(key, kind);
  }

  function scheduleEdit(s) {
    clearTimeout(s.editTimer);
    s.editTimer = setTimeout(() => {
      if (!live(s) || draftComposition(s)) return;
      flushDraft(s, true).catch(error => {
        if (live(s)) {
          s.error = error.message;
          render(s);
        }
      });
    }, structuredMode(s) ? 0 : 160);
  }

  function normalClose() {
    const s = current;
    if (!s?.view || draftComposition(s)) return;
    if (s.referencePicker) { backFromReferencePicker(s); return; }
    if (structuredEditor.closeMenu()) return;
    if (s.record) { cancelRecord(); return; }
    if (s.rejectId) { clearReject(s); render(s); controls["reject-edit"].focus(); return; }
    if (s.more) { showMore(s, false); return; }
    if (s.confirmDiscard) { s.confirmDiscard = false; render(s); controls.more.focus(); return; }
    if (pendingProvider(s)) suspend(s);
    else if (conflict(s)) perform("resolve-recovery", { choice: "cancel" });
    else perform("close");
  }

  referenceOpen.addEventListener("pointerdown", () => { if (current) current.referenceFocus = document.activeElement; });
  referenceOpen.addEventListener("click", openReferencePicker);
  referenceBack.addEventListener("click", () => { if (current?.referencePicker) backFromReferencePicker(current); });
  referenceUse.addEventListener("click", applyReferenceChoices);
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
    try { await refresh(s); if (live(s)) focusDraft(s); }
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
  for (const action of ["apply-edit", "preview-edit"]) {
    controls[action].addEventListener("click", () => {
      if (current?.view?.proposed_edit) perform(action, { proposal_id: current.view.proposed_edit.id });
    });
  }
  function clearReject(s) {
    s.rejectId = undefined;
    rejectChoice.value = rejectCustom.value = "";
  }
  controls["reject-edit"].addEventListener("click", () => {
    const s = current;
    if (!s || !proposalCurrent(s)) return;
    clearReject(s);
    s.rejectId = s.view.proposed_edit.id;
    render(s);
    rejectChoice.focus();
  });
  controls["confirm-reject"].addEventListener("click", () => {
    const s = current;
    if (s?.rejectId && proposalCurrent(s, s.rejectId)) {
      perform("reject-edit", { proposal_id: s.rejectId, reason: rejectCustom.value.trim() ? rejectCustom.value : rejectChoice.value });
    }
  });
  controls["omit-reject-reason"].addEventListener("click", () => {
    const s = current;
    if (s?.rejectId && proposalCurrent(s, s.rejectId)) perform("reject-edit", { proposal_id: s.rejectId, reason: null });
  });
  controls["cancel-reject"].addEventListener("click", () => {
    if (!current) return;
    clearReject(current);
    render(current);
    controls["reject-edit"].focus();
  });
  rejectChoice.addEventListener("change", () => { if (current) render(current); });
  rejectCustom.addEventListener("input", () => { if (current) render(current); });
  controls["discuss-edit"].addEventListener("click", () => {
    const s = current;
    if (s?.view?.proposed_edit) discussProposal(s, s.view.proposed_edit.id);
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
  controls["markdown-mode"].addEventListener("click", () => switchDraftMode("markdown"));
  controls["structured-mode"].addEventListener("click", () => switchDraftMode("structured"));
  element("outline-structured-return").addEventListener("click", () => switchDraftMode("structured"));
  controls.reevaluate.addEventListener("click", () => perform("reevaluate"));
  controls["more-reevaluate"].addEventListener("click", () => { showMore(current, false); perform("reevaluate"); });
  for (const action of ["confirm-completion", "finish-work", "resume-work"]) {
    controls[action].addEventListener("click", () => perform(action));
    controls["more-" + action].addEventListener("click", () => { showMore(current, false); perform(action); });
  }
  controls["cancel-queued-review"].addEventListener("click", () => perform("cancel-queued-review"));
  controls["start-recommended"].addEventListener("click", () => {
    const s = current;
    const id = s?.view?.recommended_todo_id;
    if (id) perform("start-todo", { todo_id: id });
  });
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
        draftComposition(s) || s.composingReply || event.repeat || event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return;
    if (s.referencePicker) {
      if (event.key === "Escape" || /^F[1-9]$/.test(event.key)) {
        event.preventDefault();
        if (event.key === "Escape") backFromReferencePicker(s);
        if (event.key === "F9") referenceUse.click();
      }
      return;
    }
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
    reset: () => { if (current) close(current, false); } };
}
