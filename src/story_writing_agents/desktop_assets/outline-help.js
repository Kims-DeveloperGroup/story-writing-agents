"use strict";

function createOutlineHelp({ element, button, request, editorBuffer, replaceEditorBuffer, report,
  reportHistoryWarning, updateControls, moveToolbar, menuOpen }) {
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
  const authCode = element("outline-authentication-code");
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
    required_deferred: "필수 작업 보류 중", required_met: "필수 충족, 개선 가능",
    complete: "완료"
  };
  const compactWritingLabels = { required_deferred: "필수 보류", required_met: "개선 가능" };
  const needLabels = { required: "필수", conditional: "조건부 필수", optional: "선택" };
  const compactNeedLabels = { conditional: "조건부" };
  const todoLabels = { open: "미완료", deferred: "보류", completed: "완료됨", excluded: "제외", withdrawn: "철회" };
  const actionLabels = { complete: "완료", defer: "보류", exclude: "제외", reopen: "다시 열기",
    keep_detail: "세부 내용 유지", omit_optional: "선택 사항 생략" };
  const providerActions = new Set(["guide", "propose", "reevaluate", "review-items", "start-todo", "auto-guide",
    "retry-auto-guide", "retry-request", "discuss", "follow-up", "add", "transform", "continue-applied-edit"]);
  const automaticWrites = new Set(["add", "transform"]);
  const evaluations = new Set(["reevaluate", "transform"]);
  const reviewActions = new Set(["reevaluate", "confirm-completion"]);
  const reviewOperations = new Set([...reviewActions, "review-items", "review-applied-edit", "start-applied-review"]);
  const reviewNames = { "applied-review": "변경 효과 검토", "legacy-applied-review": "반영 후 항목 검토",
    "item-review": "항목 검토", "full-review": "전체 개요 평가" };
  const isReviewOperation = operation => reviewOperations.has(operation);
  const isReviewOutput = result => Boolean(result?.review_kind || result?.review ||
    ["outline_review", "outline_applied-review"].includes(result?.phase) || result?.work_key === "item-review");
  const staleOutlineErrors = new Set([
    "The current outline has changed. Reopen the current draft.",
    "현재 개요가 변경되었습니다. 현재 초안을 다시 여세요."
  ]);
  const checkpointFailureCodes = new Set(["unavailable", "unsaved_checkpoint", "checkpoint_changed", "checkpoint_unavailable"]);
  const providerAction = (s, action) => providerActions.has(action) ||
    (action === "confirm-completion" && (s.view?.evaluation_state !== "current" || hasLocal(s) || s.edit));
  const documentPanel = element("outline-document-panel");
  const referenceBackground = [documentPanel, ...dialog.querySelectorAll(".outline-header, .outline-footer, .outline-todo")];
  const overlay = element("outline-evaluation-overlay");
  const composerPending = element("outline-composer-pending");
  const transcript = element("outline-transcript");
  const dialogue = element("outline-dialogue");
  const guideScroll = element("outline-guide-scroll");
  const historyLoader = element("outline-history-loader");
  const dialogueJump = element("outline-dialogue-jump");
  const unreadBadges = [element("outline-unread-count"), element("outline-tab-unread-count")];
  const messageNav = element("outline-message-nav");
  const messagePosition = element("outline-message-position");
  const dialoguePane = element("outline-plot-panel");
  const messageControls = Object.fromEntries(["first", "prev", "next", "last"].map(action =>
    [action, element("outline-message-" + action)]));
  const proposalCard = element("outline-edit-review");
  const proposalFallback = element("outline-proposal-fallback");
  const conversationPanel = element("outline-conversation-panel");
  const reviewPanel = element("outline-review-panel");
  const reviewScroll = element("outline-review-scroll");
  const reviewResults = element("outline-review-results");
  const reviewBadges = [element("outline-review-unread-count"), element("outline-tab-review-unread-count")];
  const areaTabs = { conversation: element("outline-conversation-tab"), review: element("outline-review-tab") };
  const reviewBanner = element("outline-item-review");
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
  const activeReviewKind = s => s.plotExecution?.review_kind ??
    (s.pending === "review-applied-edit" ? "applied-review" :
      s.pending === "review-items" ? "item-review" :
        reviewActions.has(s.pending) && s.evaluating ? "full-review" : null);
  const writerBusy = s => ["waiting", "sending"].includes(s.writerSubmission?.state) &&
    s.writerSubmission?.submission_id === s.writerDraft?.id;
  const pendingProvider = s => Boolean(s.pending || writerBusy(s) || providerAction(s, s.action) ||
    (s.opening && s.view?.needs_initial_evaluation));
  const conflict = s => s.view?.recovery === "conflict";
  const restoringHistory = s => Boolean(s.historyDeferred && !s.historyReady && s.historyGroup && !conflict(s));
  const historyCommand = (s, action) => providerAction(s, action) || ["apply-edit", "preview-edit",
    "reject-edit", "resume-work", "confirm-completion"].includes(action);
  const structuredMode = s => s.draftMode === "structured";
  const editorNode = (s, key) => s.editorNodes.get(key);
  const editorPath = (s, key) => structuredEditor.path(key) || sectionName(s, key);
  const busy = s => Boolean(!s.view || s.opening || s.action || s.loadingDraft || protectedDraft(s));
  const qualified = s => ({ revision: s.view.revision, state_revision: s.view.state_revision });
  const protectedReplyWork = s => reply.value.trim() || s.composingReply ? s.replyWorkKey || null : null;
  const viewArguments = s => ({ protected_work_key: protectedReplyWork(s) });
  const interruptibleReview = s => s.appliedReview?.active?.state === "running" &&
    s.appliedReview.active.work_key === (protectedReplyWork(s) || s.workKey);
  const sectionState = (s, key) => s.view?.section_states?.find(item => item.section === key);
  const fixedScopeLabels = {
    "experience/r:observation:": "경험 및 관찰 › 경험 또는 관찰",
    "emotion/r:emotion:": "감정 및 인식 › 감정 또는 인식",
    "reflection/f:connection": "사유 및 성찰 › 경험 또는 관찰과의 연결",
    "counterarguments/r:counterargument:": "반론 및 한계 › 반론 또는 한계"
  };
  const sectionName = (s, key) => {
    if (!s.view?.structured && Object.hasOwn(sectionLabels, key)) return sectionLabels[key];
    return (s.view?.structured && fixedScopeLabels[key]) || sectionState(s, key)?.label ||
      s.scopeLabels.get(key) || sectionLabels[key] || key || "";
  };
  const sectionDeferred = (s, key) => Boolean(sectionState(s, key)?.deferred || s.view?.deferred.includes(key));
  const remaining = todo => todo.status === "open" || todo.status === "deferred";
  const evidenceText = (s, evidence) => Array.isArray(evidence)
    ? evidence.map(item => "근거 (" + sectionName(s, item.section) + "): " + item.quote).join("\n")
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

  function putWorkHeading(id, lines) {
    const target = element(id);
    const signature = JSON.stringify(lines);
    if (target.dataset.heading !== signature) {
      target.replaceChildren(...lines.map(([text, kind]) => node("span", text, `outline-work-${kind}`)));
      target.dataset.heading = signature;
    }
    target.hidden = !lines.length;
  }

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
      .map(([label, count]) => label + " " + count + (compact ? "" : "건")).join(", ");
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
      compact: [...parts.map(([label]) => label), countsText(item.counts, { compact: true, related })].filter(Boolean).join(", "),
      full: [...parts.map(([, label]) => label), countsText(item.counts, { related })].filter(Boolean).join(", ")
    };
  }

  function visibleTodos(s) {
    return (s.view?.todos || []).filter(todo => s.showResolved || remaining(todo));
  }

  function canReplaceAutomaticGuide(s, todo) {
    return s.pending === "auto-guide" && !protectedDraft(s) && todo?.actions?.includes("start") &&
      todo.id !== s.view.current_todo_id;
  }

  function chooseTodo(s, todo) {
    if (!live(s) || busy(s) || conflict(s) || s.referencePicker || draftComposition(s) || s.composingReply ||
        (s.pending && !canReplaceAutomaticGuide(s, todo))) return;
    const start = todo.actions?.includes("start");
    selectTodo(s, todo.id, true, !start);
    if (!start) return;
    if (todo.id === s.view.current_todo_id && !s.view.work_paused) {
      select("guide");
      return;
    }
    perform("start-todo", { todo_id: todo.id });
  }

  function selectTodo(s, identity, focus = false, revealDraft = true) {
    const todo = focus && s.view.todos.find(item => item.id === identity);
    if (todo) {
      s.directTarget = { key: todo.scope, todoId: todo.id };
      s.targetSerial++;
      s.todoSelectionSerial = s.targetSerial;
    }
    if (s.selectedTodoId !== identity) {
      s.selectedTodoId = identity;
      s.reasonOpen = false;
      decisionReason.value = "";
    }
    const idleSelection = todo && primaryScope(s)?.kind === "selection";
    const showPosition = idleSelection && compact.matches && structuredMode(s) && s.reader === "draft" &&
      !draftComposition(s) && !hasLocal(s) && !protectedDraft(s);
    if (showPosition && revealDraft) s.pane = "draft";
    render(s);
    if (idleSelection && revealDraft) queueEditorJump(s, todo.scope, showPosition);
    if (focus && (!showPosition || !revealDraft)) todoList.querySelectorAll("[data-outline-todo-id]").forEach(row => {
      if (row.dataset.outlineTodoId === identity) row.focus();
    });
  }

  function todoEvidenceEntries(evidence) {
    const quotes = Array.isArray(evidence) ? evidence : evidence ? [{ section: null, quote: evidence }] : [];
    const occurrences = new Map();
    return quotes.map(({ section, quote }) => {
      const identity = JSON.stringify([section, quote]);
      const occurrence = (occurrences.get(identity) || 0) + 1;
      occurrences.set(identity, occurrence);
      return { section, quote, key: JSON.stringify([identity, occurrence]) };
    });
  }

  function reconcileTodoEvidence(s, todos) {
    const byId = new Map(todos.map(todo => [todo.id, todo]));
    for (const [id, expanded] of s.expandedTodoEvidence) {
      const keys = new Set(todoEvidenceEntries(byId.get(id)?.evidence).map(entry => entry.key));
      for (const key of expanded) {
        if (!keys.has(key)) expanded.delete(key);
      }
      if (!expanded.size) s.expandedTodoEvidence.delete(id);
    }
  }

  function renderTodoEvidence(s, todo) {
    const entries = todoEvidenceEntries(todo.evidence);
    const sources = entries.map(entry => entry.section ? sectionName(s, entry.section) : "근거 원문");
    const evidenceKey = JSON.stringify([todo.id, entries.map(entry => entry.key), sources]);
    if (s.todoEvidenceKey === evidenceKey) return;
    s.todoEvidenceKey = evidenceKey;
    element("outline-todo-evidence").hidden = !entries.length;

    const rows = entries.map((entry, index) => {
      const row = node("div", null, "outline-todo-evidence-entry");
      const quote = node("p", entry.quote, "outline-todo-evidence-quote");
      quote.id = "outline-todo-evidence-quote-" + index;
      const action = node("span", null, "outline-todo-evidence-action");
      const control = button("", () => {
        const expanded = s.expandedTodoEvidence.get(todo.id) || new Set();
        if (expanded.has(entry.key)) expanded.delete(entry.key);
        else expanded.add(entry.key);
        if (expanded.size) s.expandedTodoEvidence.set(todo.id, expanded);
        else s.expandedTodoEvidence.delete(todo.id);
        show(expanded.has(entry.key));
      }, "quiet outline-todo-evidence-toggle");
      function show(open) {
        quote.hidden = !open;
        control.setAttribute("aria-expanded", String(open));
        action.textContent = open ? "접기" : "펼치기";
      }
      control.append(node("span", sources[index], "outline-todo-evidence-source"), action);
      control.setAttribute("aria-controls", quote.id);
      show(s.expandedTodoEvidence.get(todo.id)?.has(entry.key) ?? false);
      row.append(control, quote);
      return row;
    });
    element("outline-todo-evidence-entries").replaceChildren(...rows);
  }

  function renderTodos(s) {
    const visible = visibleTodos(s);
    const selected = visible.find(todo => todo.id === s.selectedTodoId);
    const activeId = s.view?.work_paused ? null : s.view?.current_todo_id;
    const listKey = JSON.stringify([s.todoSignature, s.sectionSignature, s.labelSignature, s.showResolved,
      s.selectedTodoId, activeId, evaluating(s), s.view?.evaluation_state]);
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
        const heading = node("div", null, "outline-todo-group-heading");
        heading.append(node("h4", sectionName(s, scope)),
          node("span", `${todos.filter(remaining).length}건 남음`, "outline-todo-count"));
        group.append(heading);
        for (const todo of todos) {
          const importance = todo.importance === "required" ? "필수" : "개선";
          const row = button("", () => chooseTodo(s, todo), "quiet outline-todo-row");
          const metadata = node("span", null, "outline-task-meta");
          const status = node("span", todoLabels[todo.status], "outline-todo-status");
          status.dataset.status = todo.status;
          if (todo.status === "completed") {
            const check = node("span", "✓", "outline-todo-check");
            check.setAttribute("aria-hidden", "true");
            status.prepend(check);
          }
          metadata.append(node("span", importance, "outline-todo-importance"), status);
          if (todo.id === activeId) metadata.append(node("span", "현재 작업", "outline-todo-current"));
          row.append(node("span", todo.task, "outline-todo-task"), metadata);
          row.toggleAttribute("data-current", todo.id === activeId);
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
        const existing = rows.find(row => row.dataset.outlineTodoId === active);
        const automatic = s.pending === "auto-guide" || (s.view.discussion_restored && !s.startIntent);
        const fallback = automatic ? null :
          rows.find(row => row.dataset.outlineTodoId === s.selectedTodoId) || controls["show-resolved"];
        (existing || fallback)?.focus({ preventScroll: true });
      }
    }
    const tasks = new Map(visible.map(todo => [todo.id, todo]));
    for (const row of todoList.querySelectorAll("[data-outline-todo-id]")) {
      row.disabled = busy(s) || conflict(s) || Boolean(
        s.pending && !canReplaceAutomaticGuide(s, tasks.get(row.dataset.outlineTodoId))
      );
    }
    element("outline-todo-details").hidden = !selected;
    controls["show-resolved"].textContent = s.showResolved ? "해결된 항목 숨기기" : "해결된 항목 표시";
    controls["show-resolved"].setAttribute("aria-pressed", String(s.showResolved));
    controls["show-resolved"].disabled = !s.view;
    if (!selected) {
      s.todoEvidenceKey = undefined;
      return;
    }
    if (s.detailTodoId !== selected.id) {
      s.detailTodoId = selected.id;
      element("outline-todo-detail-scroll").scrollTop = 0;
    }
    put("outline-todo-selected-title", selected.task);
    put("outline-todo-reason", selected.reason);
    renderTodoEvidence(s, selected);
    put("outline-todo-selected-scope", sectionName(s, selected.scope));
    put("outline-todo-selected-importance", selected.importance === "required" ? "필수" : "개선");
    put("outline-todo-selected-status", todoLabels[selected.status]);
    put("outline-todo-selected-work-type", selected.work_type === "decision" ? "작가 결정 필요" : "작성 작업");
    put("outline-todo-related", selected.related_sections?.length ?
      "관련: " + selected.related_sections.map(key => sectionName(s, key)).join(", ") : "");
    const reconsider = selected.reopen_suggestion;
    put("outline-todo-reconsideration", reconsider ?
      ["재검토: " + reconsider.reason, evidenceText(s, reconsider.evidence)].filter(Boolean).join("\n") : "");
    const decision = selected.author_decision;
    const decisionText = item => (actionLabels[item.action] || todoLabels[item.action] || item.action) + (item.reason ? ": " + item.reason : "");
    controls["todo-reason"].textContent = "작가 결정: " + (decision ? decisionText(decision) : "없음");
    put("outline-todo-decision-history", selected.decision_history?.length ?
      ["이전 결정", ...selected.decision_history.map(decisionText)].join("\n") : "");
    controls["todo-reason"].setAttribute("aria-expanded", String(s.reasonOpen));
    controls["todo-reason"].title = "다음 결정의 이유 추가 (선택)";
    controls["todo-reason"].disabled = busy(s) || conflict(s);
    decisionReason.hidden = !s.reasonOpen;
    decisionReason.disabled = busy(s) || conflict(s);
    const actions = element("outline-todo-actions");
    const availableActions = selected.actions.filter(action => action !== "start");
    const actionKey = JSON.stringify([selected.id, availableActions]);
    if (actionKey !== s.todoActionKey) {
      const focusedAction = document.activeElement?.dataset.outlineTodoAction;
      s.todoActionKey = actionKey;
      actions.replaceChildren(...availableActions.map(action => {
        const control = button(actionLabels[action], () => perform("decide-todo", {
          todo_id: selected.id, action, reason: decisionReason.value.trim() || null
        }));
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
      control.disabled = busy(s) || conflict(s);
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
    row.setAttribute("aria-label", sectionName(s, item.section) + ", " + labels.full);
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
          (selected.reviewed_sha256 ? ", 버전 " + selected.reviewed_sha256.slice(0, 12) : ""), "outline-task-meta"));
      }
      if (selected?.review_reason) children.push(node("p", selected.review_reason));
      if (assessment) {
        const heading = reviewLabels[freshness(s, selected || {}, currentEvaluation)] || "평가";
        children.push(node("strong", selected ? heading : sectionName(s, assessment.section) + ": " + heading));
        children.push(node("p", assessment.reason));
        if (assessment.evidence) children.push(node("p", "근거: " + assessment.evidence));
      }
      for (const todo of related) {
        const scope = sectionName(s, todo.scope) + (todo.scope === "overall" ? " TODO" : "");
        const link = button(scope + ": " + todo.task, () => {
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
              version.reason, version.display_author_evidence].filter(Boolean).join(", ")));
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
    if (action === "review-items") return "항목 검토 중";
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
    card.append(header);
    if (text !== null) card.append(node("p", text, "advice-copy"));
    return card;
  }

  const proposalStates = { pending: "보존된 제안", applied: "적용된 제안", rejected: "거절된 제안",
    expired: "만료된 제안", superseded: "대체된 제안" };
  const actionResults = { applied: "문안 반영", rejected: "문안 거절 후 논의", start: "작업 시작",
    discuss: "추가 논의", completion: "완성 확인" };
  const historyRecordIds = view => new Set([...(view?.history_refs || []).map(item => item.record_id),
    ...(view?.proposal_history || []).map(item => item.history_record_id).filter(Boolean)]);
  const retryRequests = s => s.view?.retry_requests || [];
  const retryFailures = s => s.view?.retry_failures || [];
  const retryRequest = (s, id) => retryRequests(s).find(retry => retry.id === id);
  const retryOwnedByTurn = (retry, turn) => (turn.id && retry.request_id === turn.id) ||
    (retry.record_id && turn.recordIds?.includes(retry.record_id));

  function cardRecord(s, id) {
    return s.view?.proposal_history?.find(item => item.edit.id === id) ||
      (s.view?.proposed_edit?.id === id ? { edit: s.view.proposed_edit } : null);
  }

  function openOpinion(s, mode, id, source) {
    const record = cardRecord(s, id);
    if (!record || s.opinion || busy(s) || s.pending || restoringHistory(s) || conflict(s) || s.referencePicker ||
        draftComposition(s) || s.composingReply || (mode === "reject" && !proposalCurrent(s, id))) return;
    s.opinion = { mode, id, edit: record.edit, source, draft: reply.value, requestEdit: s.requestEdit,
      todoId: s.view.current_todo_id, scope: s.view.current_section };
    s.requestEdit = false;
    reply.value = "";
    select("guide");
  }

  function closeOpinion(s, restoreFocus = false) {
    const opinion = s.opinion;
    if (!opinion) return;
    s.opinion = undefined;
    reply.value = opinion.draft;
    s.requestEdit = opinion.requestEdit;
    render(s);
    if (restoreFocus) {
      const control = opinion.source?.isConnected ? opinion.source :
        [...transcript.querySelectorAll("[data-outline-proposal-control]")].find(item =>
          item.dataset.outlineProposalControl === opinion.id + ":discuss");
      (control && !control.hidden && !control.disabled ? control : reply).focus();
    }
  }

  function opinionAvailable(s) {
    const opinion = s.opinion;
    return Boolean(opinion && cardRecord(s, opinion.id) && opinion.todoId === s.view.current_todo_id &&
      opinion.scope === s.view.current_section && (opinion.mode === "discuss" || proposalCurrent(s, opinion.id)));
  }

  function restoreOpinion(s, opinion, text, error) {
    s.opinion = { ...opinion, draft: reply.value, requestEdit: s.requestEdit, error };
    s.requestEdit = false;
    reply.value = text;
  }

  function rememberReplyWork(s) {
    const key = reply.value.trim() || s.composingReply ? s.replyWorkKey || s.heldCompletionWorkKey || s.workKey : null;
    if (key === s.replyWorkKey) return;
    s.replyWorkKey = key;
    if (!s.pending && !s.action && !s.composingReply && s.heldCompletionWorkKey && !key) {
      refresh(s).catch(error => { if (live(s)) { s.error = error.message; render(s); } }).finally(() => schedulePoll(s));
    }
  }

  async function sendWriterReply(s, answer) {
    const workKey = protectedReplyWork(s) || s.workKey;
    if (!workKey || writerBusy(s) || s.action) return;
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, "0")).join("");
    const inspectedTodo = s.todoSelectionSerial === s.targetSerial && s.directTarget?.todoId === s.selectedTodoId &&
      s.view.todos.find(todo => todo.id === s.selectedTodoId);
    const focus = s.view.structured ? inspectedTodo?.scope || localFocus(s) || null : null;
    s.writerDraft = { id, answer, workKey, targetSerial: s.targetSerial };
    s.action = "submit-reply";
    s.error = "";
    render(s);
    try {
      await flushDraft(s);
      if (!live(s)) return;
      const result = await call("submit-reply", { ...qualified(s), submission_id: id, work_key: workKey, answer, focus });
      if (live(s)) snapshot(s, result);
    } catch (error) {
      if (live(s)) {
        retainHistory(s, error);
        s.writerDraft = undefined;
        s.error = error.message;
      }
    } finally {
      if (live(s)) {
        s.action = undefined;
        render(s);
        schedulePoll(s);
      }
    }
  }

  function submitReply(omit = false) {
    const s = current;
    const hasText = Boolean(reply.value.trim());
    if (!s?.view || conversationPanel.hidden || busy(s) ||
        s.pending && (s.opinion || s.requestEdit || !interruptibleReview(s)) || writerBusy(s) ||
        restoringHistory(s) || conflict(s) || s.referencePicker ||
        draftComposition(s) || s.composingReply || (omit ? hasText : !hasText)) return;
    const text = omit ? null : reply.value;
    if (s.opinion) {
      if (!opinionAvailable(s)) return;
      const { id, mode } = s.opinion;
      const action = mode === "reject" ? "reject-edit" : "discuss";
      const args = mode === "reject" ? { proposal_id: id, reason: text } : { proposal_id: id, topic: text };
      perform(action, args, { opinion: s.opinion, opinionText: reply.value });
    } else if (!omit) {
      if (s.requestEdit) perform("propose", { request: text });
      else if (s.workKey) sendWriterReply(s, text);
      else perform("guide", { answer: text, focus: null });
    }
  }

  function pastProposalCard(s, record, correlated) {
    const edit = record.edit;
    const card = node("article", undefined, "outline-prior-proposal");
    card.dataset.outlineProposalId = edit.id;
    card.append(node("strong", (proposalStates[record.status] || "이전 제안") + (record.historical ? " (이전 대상)" : "")));
    if (edit.section) card.append(node("small", "대상: " + sectionName(s, edit.section)));
    if (record.status === "expired") {
      card.append(node("p", "반영 제한: " + (record.reason || "작성 기준이 변경되었습니다. 새 제안을 요청하세요.")));
    } else if (record.reason) card.append(node("p", "작가 이유: " + record.reason));
    if (!correlated) card.append(node("small", "대화 기록 연결 정보 없음"));
    if (edit.message) card.append(node("p", edit.message));
    if (edit.original) card.append(node("small", "변경 전"), node("div", edit.original, "outline-prior-before"));
    card.append(node("small", "작성안"), node("div", edit.replacement, "outline-prior-after"));
    const actions = node("div", undefined, "outline-actions");
    const discuss = button("추가 논의", () => openOpinion(s, "discuss", edit.id, discuss), "quiet");
    discuss.dataset.outlineProposalControl = edit.id + ":discuss";
    actions.append(discuss);
    card.append(actions);
    return card;
  }

  function scopeContains(s, parent, key) {
    for (let target = key; target; target = sectionState(s, target)?.parent) {
      if (target === parent || target.startsWith(parent + "/") || parent.endsWith(":") && target.startsWith(parent)) return true;
    }
    return false;
  }

  function itemReviewState(s, resultId, item, changed, latestCompleted) {
    const exactState = sectionState(s, item.scope)?.review_state;
    const exactEvidenceValid = item.source_current === true || exactState === "current" || exactState === "previous";
    // A pending parent may still have current evidence for an individual child.
    const scopePending = changed.some(scope => scopeContains(s, item.scope, scope) ||
      (!exactEvidenceValid && scopeContains(s, scope, item.scope)));
    const stale = item.coverage === "complete" && (item.source_current === false || exactState === "stale" || scopePending);
    const replaced = latestCompleted.has(item.scope) && latestCompleted.get(item.scope) !== resultId;
    if (stale || replaced) return "previous";
    return item.coverage === "complete" ? "current" : "insufficient";
  }

  const reviewStateLabels = { previous: "이전 검토 결과", insufficient: "다시 검토 필요" };

  function distinctReviewText(text, seen) {
    return (text || "").split(/\r?\n/u).map(line => {
      const sentences = line.match(/\S.*?(?:[.!?。！？]+[”’」』"']*(?=\s|$)|$)/gu) || [];
      const unique = sentences.filter(sentence => {
        const key = sentence.normalize("NFKC").toLowerCase().replace(/^[\p{P}\s]+|[\p{P}\s]+$/gu, "")
          .replace(/\s+/gu, " ");
        if (!key || seen.has(key)) return false;
        seen.add(key);
        return true;
      });
      return unique.length === sentences.length ? line : unique.join(" ");
    }).join("\n").trim();
  }

  function reviewVerdict(assessment) {
    const verdict = node("span", assessment.satisfied ? "충족" : "보완 필요", "outline-review-verdict");
    verdict.dataset.outlineVerdict = assessment.satisfied ? "met" : "unmet";
    return verdict;
  }

  function reviewItemRow(s, result, item, state, displayed) {
    const assessments = item.assessments || [];
    const own = assessments.find(assessment => assessment.scope === item.scope);
    const reasons = new Set();
    for (const assessment of assessments) {
      distinctReviewText(assessment.reason, reasons);
      distinctReviewText(assessment.reason, displayed);
    }
    const summary = distinctReviewText(item.summary, reasons);
    distinctReviewText(summary, displayed);
    const reason = [own?.reason, summary].filter(Boolean).join("\n\n");
    const overlaps = key => scopeContains(s, key, item.scope) || scopeContains(s, item.scope, key);
    const related = result.current.some(overlaps);
    const expanded = related || !result.current_todo_id && !result.current.length && result.items.length === 1;
    const activeTodo = s.view?.current_todo_id;
    const activeScope = s.view?.current_section;
    const active = !s.view?.work_paused && (result.current_todo_id ? related && activeTodo === result.current_todo_id :
      !activeTodo && activeScope && (result.current.includes(activeScope) || result.work_key === "scope:" + activeScope) &&
        overlaps(activeScope));
    const row = node("section", undefined, "outline-review-item");
    row.dataset.outlineReviewState = state;
    const heading = node(expanded ? "div" : "summary", undefined, "outline-review-item-heading");
    const headingLine = node("span", undefined, "outline-review-item-heading-line");
    const title = node("strong", item.label || sectionName(s, item.scope), "outline-review-item-title");
    title.dataset.outlineReviewTitle = "";
    headingLine.append(title);
    if (active) headingLine.append(node("span", "현재 작업", "outline-review-current-task"));
    if (own) headingLine.append(reviewVerdict(own));
    heading.append(headingLine);
    if (reviewStateLabels[state]) heading.append(node("small", reviewStateLabels[state], "outline-review-state"));

    const body = node("div", undefined, "outline-review-reasons");
    if (reason) {
      body.append(node("strong", "사유", "outline-review-reason-label"), node("p", reason, "advice-copy"));
    }
    for (const assessment of assessments) {
      if (assessment === own) continue;
      const child = node("div", undefined, "outline-review-subitem");
      const childHeading = node("div", undefined, "outline-review-item-heading-line");
      childHeading.append(node("strong", assessment.label || sectionName(s, assessment.scope)), reviewVerdict(assessment));
      child.append(childHeading, node("p", assessment.reason, "advice-copy"));
      body.append(child);
    }
    if (expanded) {
      row.append(heading, body);
      return row;
    }
    const key = result.id + ":" + item.scope;
    const disclosure = node("details");
    disclosure.open = s.expandedReviewItems.has(key);
    heading.dataset.outlineReviewDetail = key;
    headingLine.append(node("span", "펼치기", "outline-review-expand"), node("span", "접기", "outline-review-collapse"));
    const synopsis = (own?.reason || assessments[0]?.reason || summary).trim().split(/(?:[.!?。！？]\s|\n)/, 1)[0];
    const preview = synopsis.length > 120 ? synopsis.slice(0, 119).trimEnd() + "…" : synopsis;
    if (preview) heading.append(node("small", preview, "outline-review-preview"));
    disclosure.append(heading, body);
    disclosure.addEventListener("toggle", () => {
      if (!disclosure.isConnected) return;
      if (disclosure.open) s.expandedReviewItems.add(key);
      else s.expandedReviewItems.delete(key);
    });
    row.append(disclosure);
    return row;
  }

  function reviewCard(s, result, type, stateFor, label = null) {
    const itemReview = type === "item";
    const card = plotCard("플롯 및 구성 설계", null, label || (itemReview ? "항목 검토" : "전체 개요 평가"),
      "agent outline-review-card " + (itemReview ? "outline-item-review-result" : "outline-full-review-result"));
    if (itemReview) card.dataset.outlineItemReviewId = result.id;
    card.dataset.outlineHistoryId = result.id;
    if (result.completed_task) {
      const completion = node("div", undefined, "outline-review-completion");
      completion.append(node("strong", result.completed_task), node("span", "완료"));
      card.prepend(completion);
    }
    const displayed = new Set();
    const rows = result.items.map(item => reviewItemRow(s, result, item, stateFor(item), displayed));
    const relationship = distinctReviewText(result.relationship?.summary, displayed);
    if (relationship && result.relationship.coverage === "complete") {
      const total = node("div", undefined, "outline-review-total");
      total.append(node("strong", "총평"), node("p", relationship, "advice-copy"));
      card.append(total);
    }
    if (rows.length) {
      const list = node("div", undefined, "outline-review-items");
      list.append(...rows);
      card.append(list);
    }
    if (result.relationship?.coverage === "insufficient") {
      card.append(node("small", "관련 항목 추가 확인 필요", "outline-review-state"));
      if (relationship) card.append(node("p", relationship, "advice-copy outline-review-note"));
    }
    const note = distinctReviewText([result.message, result.notice].filter(Boolean).join("\n\n"), displayed);
    if (note) card.append(node("p", note, "advice-copy outline-review-note"));
    if (result.response_metadata) card.append(responseMetadataFooter(result.response_metadata));
    return card;
  }

  function renderFeedbackRetries(s, applied, disabled) {
    const target = element(applied ? "outline-applied-review-retries" : "outline-feedback-retries");
    const records = (s.view?.pending_feedback || []).filter(item => applied ?
      item.item_review && item.todo_id && item.todo_id !== s.view?.current_todo_id &&
        !(s.view?.item_review?.changed || []).some(scope => item.scopes?.includes(scope)) :
      item.action === "rejected");
    const inlineProposals = new Set(retryRequests(s).filter(retry => retry.proposal_id &&
      (retry.operation === "follow-up" || retry.operation === "review-items")).map(retry => retry.proposal_id));
    const visible = !s.pending && !conflict(s) ? records.filter(item => !inlineProposals.has(item.proposal_id)) : [];
    const key = JSON.stringify([visible, disabled, s.labelSignature]);
    const field = applied ? "appliedRetriesKey" : "feedbackRetriesKey";
    if (s[field] === key) return target.childElementCount > 0;
    s[field] = key;
    target.replaceChildren(...visible.map(item => {
      const row = node("div", undefined, "outline-composer-context outline-feedback-retry");
      row.append(node("p", (item.scope ? sectionName(s, item.scope) + ": " : "") +
        (applied ? "반영 후 검토를 마치지 못했습니다." : "거절한 문안의 후속 응답을 마치지 못했습니다.")));
      const retry = button(applied ? "검토 다시 요청" : "후속 응답 다시 요청",
        () => perform("follow-up", { proposal_id: item.proposal_id }));
      retry.disabled = disabled;
      row.append(retry);
      return row;
    }));
    return visible.length > 0;
  }

  function renderItemReview(s, disabled) {
    const review = s.view?.item_review;
    const active = s.pending === "review-items" || s.action === "review-items";
    const focused = document.activeElement;
    const current = s.view?.work_paused ? [] : review?.current || [];
    const changed = review?.changed || [];
    const ready = !conflict(s) && Boolean(current.length || changed.length);
    const sameRange = current.length === changed.length && current.every(scope => changed.includes(scope));
    const mode = active ? s.itemReviewMode : null;
    const currentButton = controls["review-current-items"];
    const changedButton = controls["review-changed-items"];
    const retry = renderFeedbackRetries(s, true, disabled);
    currentButton.hidden = !ready || !current.length || active && (mode !== "changed" || sameRange);
    changedButton.hidden = !ready || !changed.length || sameRange || active && mode !== "current";
    reviewBanner.hidden = currentButton.hidden && changedButton.hidden && !retry;
    currentButton.disabled = changedButton.disabled = disabled;
    currentButton.textContent = "현재 항목 검토";
    changedButton.textContent = "변경 항목 전체";
    for (const [control, scopes] of [[currentButton, current], [changedButton, changed]]) {
      control.title = scopes.map(scope => sectionName(s, scope)).join(", ");
    }
    const display = !changedButton.hidden ? changed : !currentButton.hidden ? current : [];
    const label = display.slice(0, 2).map(scope => sectionName(s, scope)).join(", ") +
      (display.length > 2 ? " 외 " + (display.length - 2) + "개" : "");
    put("outline-item-review-targets", display.length ? "검토 필요: " + label : "");
    const scopes = element("outline-item-review-scopes");
    const twoOptions = !currentButton.hidden && !changedButton.hidden;
    scopes.hidden = !display.length || !twoOptions && display.length < 3;
    if (scopes.hidden) scopes.open = false;
    put("outline-item-review-current-scope", current.length && (twoOptions || changedButton.hidden) ?
      currentButton.textContent + ": " + currentButton.title : "");
    put("outline-item-review-changed-scope", changedButton.hidden ? "" :
      changedButton.textContent + ": " + changedButton.title);
    renderFeedbackRetries(s, false, disabled);
    if (focused === currentButton || focused === changedButton) {
      if (!focused.hidden && !focused.disabled) return;
      if (!reviewPanel.hidden) reviewScroll.focus({ preventScroll: true });
    }
  }

  function reviewWorkLabel(s, key) {
    if (key?.startsWith("todo:")) {
      const id = key.slice(5);
      const todo = s.view?.todos.find(row => row.id === id);
      if (todo) return [sectionName(s, todo.scope), todo.task].filter(Boolean).join(" · ");
    }
    if (key?.startsWith("scope:")) return sectionName(s, key.slice(6));
    return key === "evaluation" ? "전체 개요" : "";
  }

  function appliedLineage(s, review) {
    return (review?.applications || []).map((entry, index) => {
      const scope = entry.changes.map(key => sectionName(s, key)).join(", ");
      const label = entry.draft_revision === null ? scope : `${scope} · 초안 ${entry.draft_revision}`;
      const item = node("li", label || `반영 ${index + 1}`);
      item.dataset.outlineAppliedProposal = entry.proposal_id;
      return item;
    });
  }

  function appliedReviewCard(s, review) {
    const labels = { complete: "완료", partial: "일부 확인", failed: "실패", interrupted: "중단" };
    const card = node("article", undefined, "outline-review-card outline-applied-review-result");
    card.dataset.outlineAppliedReviewId = review.id;
    card.dataset.state = review.status;
    const header = node("header", undefined, "advice-message-header");
    header.append(node("h5", "변경 효과 검토"));
    card.append(header, node("p", labels[review.status], "outline-review-state"));
    if (review.draft_sha256 && review.draft_sha256 !== s.view?.draft_sha256)
      card.append(node("p", "이전 초안의 검토", "outline-task-meta"));
    const basis = node("ul", undefined, "outline-review-lineage");
    basis.append(...appliedLineage(s, review));
    if (basis.childElementCount) card.append(basis);
    for (const finding of review.findings || []) {
      const item = node("section", undefined, "outline-review-item");
      item.append(node("h6", sectionName(s, finding.scope)),
        node("p", [finding.assessment === "no_change" ? "의미 변화 없음" : "변경 효과 확인",
          finding.reason].filter(Boolean).join(" · "), "advice-copy"));
      for (const [label, quote] of [["변경 전", finding.before_quote], ["변경 후", finding.after_quote]]) {
        if (quote) item.append(node("p", label, "eyebrow"), node("blockquote", quote, "advice-copy"));
      }
      for (const connection of finding.connections || []) {
        item.append(node("p", `${sectionName(s, connection.scope)} · ${connection.reason}`, "advice-copy"),
          node("blockquote", connection.quote, "advice-copy"));
      }
      for (const connection of finding.pending_connections || [])
        item.append(node("p", `추가 확인 필요 · ${sectionName(s, connection.scope)} · ${connection.reason}`, "outline-task-meta"));
      card.append(item);
    }
    if (review.reverted_scopes?.length) {
      card.append(node("p", "반영 후 원문으로 돌아온 범위 · " +
        review.reverted_scopes.map(key => sectionName(s, key)).join(", "), "outline-task-meta"));
      if (review.reverted_assessment?.reason)
        card.append(node("p", review.reverted_assessment.reason, "advice-copy"));
      if (review.reverted_assessment?.quote)
        card.append(node("blockquote", review.reverted_assessment.quote, "advice-copy"));
    }
    if (review.completed_todo_id)
      card.append(node("p", "작업 완료", "outline-review-completion"));
    if (review.unresolved?.length)
      card.append(node("p", "추가 확인 필요 · " + review.unresolved.map(key => sectionName(s, key)).join(", "),
        "outline-task-meta"));
    if (review.reason) card.append(node("p", review.reason, "outline-review-diagnostic"));
    return card;
  }

  function reviewGeometry() {
    const height = reviewScroll.clientHeight;
    if (!dialog.open || reviewPanel.hidden || !height) return null;
    return { height, width: reviewScroll.clientWidth, content: reviewScroll.scrollHeight,
      edge: reviewScroll.getBoundingClientRect().top + reviewScroll.clientTop };
  }

  function rememberReviewPosition(s, view = reviewGeometry()) {
    const reading = s.reviewReading;
    const group = outlineReadingCurrent(reading.groups, view);
    if (group && outlineReadingVisible(group, view)) {
      const anchor = outlineReadingAnchor(outlineReadingContent(group), view, group.key,
        part => part.getBoundingClientRect());
      if (anchor) reading.anchor = anchor;
    }
  }

  function restoreReviewPosition(s) {
    const view = reviewGeometry();
    const reading = s.reviewReading;
    const anchor = reading.restoreAnchor || reading.anchor;
    if (!view || !anchor) return;
    const group = reading.groups.find(entry => entry.key === anchor.key);
    if (!group) return;
    const target = outlineReadingContent(group)[anchor.section] || group.parts[0];
    const bounds = target.getBoundingClientRect();
    const offset = anchor.ratio > 0 ? -anchor.ratio * bounds.height : anchor.offset;
    const distance = bounds.top - view.edge - offset;
    if (Math.abs(distance) >= 1) reviewScroll.scrollTop += distance;
    reading.restoreAnchor = null;
  }

  function readReview(s, key) {
    const reading = s.reviewReading;
    if (!reading.unread.delete(key)) return;
    reading.stable.delete(key);
    reading.checked.delete(key);
    if (document.activeElement === reading.groups.find(group => group.key === key)?.control)
      reviewScroll.focus({ preventScroll: true });
    updateReviewReading(s);
    scheduleReadingSave(s);
  }

  function updateReviewReading(s) {
    const reading = s.reviewReading, groups = reading.groups;
    const view = reviewGeometry();
    const selected = groups.find(group => group.key === reading.selected) || outlineReadingCurrent(groups, view);
    const index = groups.indexOf(selected);
    for (const badge of reviewBadges) setBadge(badge, reading.unread.size, "검토");
    for (const group of groups) {
      const unread = reading.unread.has(group.key);
      group.parts[0].classList.toggle("outline-new-message", unread);
      group.control.hidden = !unread;
    }
    const jump = element("outline-review-jump");
    const unseen = view && groups.find(group => reading.unread.has(group.key) && !outlineReadingStartsInView(group, view));
    jump.hidden = !unseen;
    if (unseen) jump.textContent = "미확인 검토로 이동";
    element("outline-review-nav").hidden = !groups.length;
    element("outline-review-prev").disabled = !view || index <= 0;
    element("outline-review-next").disabled = !view || index >= groups.length - 1;
    element("outline-review-position").textContent = `${index + 1} / ${groups.length}`;
    if (!view || !reading.unread.size || reading.sampleTimer !== undefined ||
        !reading.intent || document.visibilityState !== "visible" || !document.hasFocus()) return;
    if (!groups.some(group => reading.unread.has(group.key) && outlineReadingVisible(group, view))) return;
    reading.sampleTimer = setTimeout(() => {
      reading.sampleTimer = undefined;
      const currentView = reviewGeometry();
      if (!live(s) || s.reviewReading !== reading || !currentView || document.visibilityState !== "visible" ||
          !document.hasFocus() || !reading.intent) {
        reading.stable.clear();
        return;
      }
      const { active, confirmed } = outlineReadingSample(reading, currentView, performance.now());
      for (const key of confirmed) readReview(s, key);
      if (active) updateReviewReading(s);
    }, 140);
  }

  function selectReviewResult(s, action) {
    const view = reviewGeometry();
    if (!view) return;
    const reading = s.reviewReading, groups = reading.groups;
    const active = groups.find(group => group.key === reading.selected) || outlineReadingCurrent(groups, view);
    const index = groups.indexOf(active);
    const group = action === "unread" ? groups.find(entry => reading.unread.has(entry.key) &&
      !outlineReadingStartsInView(entry, view)) : groups[index + (action === "next" ? 1 : -1)];
    if (!group) return;
    if (action === "next" && active) readReview(s, active.key);
    reading.selected = group.key;
    reading.intent = "review";
    reading.restoreAnchor = null;
    reviewScroll.scrollTop += group.parts[0].getBoundingClientRect().top - view.edge;
    rememberReviewPosition(s);
    updateReviewReading(s);
    scheduleReadingSave(s);
  }

  function reviewAppliedHistory(history, current) {
    const logical = new Map(current.map(row => [row.id, row]));
    const attempts = new Map();
    for (const turn of history) {
      const row = turn.review_accepted && turn.review_kind === "applied-review" ? turn.applied_review : null;
      if (!row || !row.id || logical.has(row.id)) continue;
      const prior = attempts.get(row.id);
      if (prior && (prior.work_key !== row.work_key || prior.proposal_id !== row.proposal_id ||
          prior.draft_revision !== row.draft_revision || prior.draft_sha256 !== row.draft_sha256)) continue;
      const combined = new Map((prior?.findings || []).map(finding => [finding.scope, finding]));
      for (const finding of row.findings || []) combined.set(finding.scope, finding);
      for (const update of row.connection_updates || []) {
        const finding = combined.get(update.scope);
        if (!finding) continue;
        const links = new Map(finding.connections.map(link => [link.scope, link]));
        for (const connection of update.connections) links.set(connection.scope, connection);
        combined.set(finding.scope, { ...finding, connections: [...links.values()],
          pending_connections: finding.pending_connections?.filter(link => !links.has(link.scope)) });
      }
      attempts.set(row.id, { ...row, findings: [...combined.values()],
        attempt_records: [...(prior?.attempt_records || []), turn.id] });
    }
    return [...current, ...attempts.values()].filter(row => row.status !== "queued");
  }

  function renderReviewResults(s, disabled) {
    const history = (s.historyPreview ?? s.turns).filter(isReviewOutput);
    const historyById = new Map(history.map(turn => [turn.id, turn]));
    const items = s.view?.item_review?.results || [];
    const itemById = new Map(items.map(row => [row.id, row]));
    const applied = reviewAppliedHistory(history, s.appliedReview?.results || []);
    const appliedByProposal = new Map(applied.map(row => [row.proposal_id, row]));
    const appliedByRecord = new Map(applied.flatMap(row => [
      ...(row.attempt_records || []), row.record_id, ...row.findings.flatMap(finding => [
        finding.record_id, ...(finding.connections || []).map(connection => connection.record_id)
      ])
    ].filter(Boolean).map(id => [id, row])));
    const liveFull = new Map([...s.liveResponses.values()].filter(row => row.review_kind === "full-review" && row.review)
      .map(row => [row.record_id || row.response_id, row]));
    const records = new Map();
    const addItem = (row, turn = historyById.get(row.id)) => {
      const accepted = row.items.some(item => item.coverage === "complete") || row.relationship?.coverage === "complete";
      records.set("item:" + row.id, { id: row.id, type: "item", accepted, row,
        kind: turn?.review_kind || "item-review", work: row.work_key });
    };
    const addApplied = row => records.set("applied:" + row.id, { id: row.record_id, type: "applied", row,
      kind: "applied-review", accepted: row.status === "complete" || row.status === "partial" &&
        Boolean(row.findings?.length || row.reverted_assessment), work: row.work_key });
    const addFull = (id, source) => records.set("full:" + id, { id, type: "full", kind: "full-review", accepted: true,
      work: source.work_key,
      row: { ...source.review, id, response_metadata: source.response_metadata } });
    for (const turn of history) {
      const byProposal = turn.review_kind === "applied-review" ? appliedByProposal.get(turn.action_proposal_id) : null;
      const effect = appliedByRecord.get(turn.id) || (byProposal?.work_key === turn.work_key ? byProposal : null);
      const item = itemById.get(turn.id), live = liveFull.get(turn.id);
      if (effect) { if (!records.has("applied:" + effect.id)) addApplied(effect); }
      else if (item) addItem(item, turn);
      else if (live || turn.review_accepted && turn.review) addFull(turn.id, live || turn);
      else if (turn.review_accepted && turn.review_kind !== "applied-review" && turn.message)
        records.set((turn.review_kind === "full-review" ? "full:" : "item:") + turn.id,
          { id: turn.id, type: "legacy", accepted: true, kind: turn.review_kind,
          row: { reason: turn.message, response_metadata: turn.response_metadata }, work: turn.work_key });
      else if (turn.review_notice || turn.error || ["failed", "cancelled", "interrupted"].includes(turn.state) ||
          turn.review_kind && turn.state === "completed" && !turn.review_accepted)
        records.set("diagnostic:" + turn.id, { id: turn.id, type: "diagnostic", kind: turn.review_kind,
          row: { reason: turn.review_notice || turn.error }, work: turn.work_key });
    }
    for (const row of items) if (!records.has("item:" + row.id)) addItem(row);
    for (const row of applied) if (!records.has("applied:" + row.id)) addApplied(row);
    for (const [id, row] of liveFull) if (!records.has("full:" + id)) addFull(id, row);
    const qualifiedRetries = retryRequests(s).filter(retry => isReviewOperation(retry.operation));
    const attempts = [...(s.reviewDiagnostics?.values() || []),
      ...retryFailures(s).filter(retry => isReviewOperation(retry.operation))];
    const retries = new Map();
    for (const attempt of [...attempts, ...qualifiedRetries]) {
      const matched = [...records].find(([, entry]) => attempt.record_id && entry.id === attempt.record_id ||
        attempt.proposal_id && entry.type === "applied" && entry.row.proposal_id === attempt.proposal_id);
      const identity = attempt.record_id || attempt.request_id || attempt.id;
      const key = matched?.[0] || "diagnostic:" + identity;
      if (!records.has(key)) records.set(key, { id: attempt.record_id, type: "diagnostic",
        kind: attempt.kind || (attempt.operation === "review-items" ? "item-review" : "full-review"),
        row: { reason: attempt.error }, work: attempt.work_key });
      if (qualifiedRetries.includes(attempt)) retries.set(key, attempt);
    }
    const newestFull = [...records].reverse().find(([, entry]) => entry.type === "full")?.[0];
    const latestCompleted = new Map(items.flatMap(result => result.items.filter(item => item.coverage === "complete")
      .map(item => [item.scope, result.id])));
    const freshness = items.flatMap(result => result.items.map(item => sectionState(s, item.scope)?.review_state));
    const signature = JSON.stringify([[...records], [...retries], s.labelSignature, s.view?.draft_sha256,
      s.view?.item_review?.changed, freshness, hasLocal(s)]);
    const reading = s.reviewReading;
    if (reading.signature !== signature) {
      reading.signature = signature;
      reading.groups = [];
      const focused = reviewResults.contains(document.activeElement) && document.activeElement;
      const focusKey = focused?.dataset?.outlineReviewFocus;
      const detailKey = focused?.dataset?.outlineReviewDetail;
      const content = [];
      for (const [key, entry] of records) {
        const { row, type, kind, work, accepted } = entry;
        const card = type === "applied" ? appliedReviewCard(s, row) :
          type === "item" ? reviewCard(s, row, "item", item =>
            itemReviewState(s, row.id, item, s.view?.item_review?.changed || [], latestCompleted), reviewNames[kind]) :
            type === "full" ? reviewCard(s, row, "full", () => key !== newestFull || hasLocal(s) ||
              row.outline_sha256 !== s.view?.draft_sha256 ? "previous" : "current") :
              plotCard(reviewNames[kind] || "검토", row.reason || "검토를 완료하지 못했습니다.", "", "agent outline-review-card");
        card.classList.add("outline-review-entry");
        if (!accepted) card.classList.add("outline-review-diagnostic");
        card.dataset.outlineReviewKey = key;
        const originalWork = reviewWorkLabel(s, work);
        if (originalWork) card.append(node("p", "원래 작업 · " + originalWork, "outline-task-meta"));
        const retry = retries.get(key);
        if (retry) {
          const control = button(type === "applied" && row.status === "partial" ? "미확인 범위 다시 검토" : "검토 재시도",
            () => perform("retry-request", { retry_id: retry.id }));
          control.dataset.outlineReviewFocus = "retry:" + retry.id;
          control.dataset.outlineReviewRetry = retry.id;
          card.append(control);
        }
        if (accepted) {
          const group = createReadingGroup(s, key, card, readReview);
          group.control.dataset.outlineReviewFocus = "read:" + key;
          reading.groups.push(group);
          if (s.reviewArrivals.has(key) && !reading.arrived.has(key)) {
            reading.arrived.add(key);
            reading.unread.add(key);
            scheduleReadingSave(s);
          }
        }
        content.push(card);
      }
      reviewResults.replaceChildren(...content);
      if (focusKey) [...reviewResults.querySelectorAll("[data-outline-review-focus]")].find(control =>
        control.dataset.outlineReviewFocus === focusKey)?.focus({ preventScroll: true });
      else if (detailKey) [...reviewResults.querySelectorAll("[data-outline-review-detail]")].find(control =>
        control.dataset.outlineReviewDetail === detailKey)?.focus({ preventScroll: true });
    }
    for (const control of reviewResults.querySelectorAll("[data-outline-review-retry]")) control.disabled = disabled;
    put("outline-review-empty", !records.size && !restoringHistory(s) && !s.appliedReview?.active &&
      !activeReviewKind(s) && !s.queuedReview ? "표시할 검토 결과가 없습니다." : "");
  }

  function renderReview(s, disabled) {
    if (s.reviewReading.wasVisible) rememberReviewPosition(s);
    s.reviewReading.wasVisible = Boolean(reviewGeometry());
    const state = s.appliedReview?.active;
    const kind = activeReviewKind(s);
    const reviewTabLabel = s.queuedReview || (state && state.state !== "running") ? "검토 대기" : "검토";
    put("outline-review-tab-label", reviewTabLabel);
    put("outline-tab-review-label", reviewTabLabel);
    const restriction = s.writerSubmission?.state === "waiting" || s.action === "submit-reply" ?
      "작가 발언을 보내기 위해 이전 요청을 마무리하고 있습니다." :
      kind ? `${reviewNames[kind]} 진행 중입니다.` :
        s.pending === "continue-applied-edit" ? "다음 문안을 작성하고 있습니다." :
          s.pending ? "창작 요청이 끝난 뒤 검토할 수 있습니다." :
            s.action ? "현재 작업을 마치고 있습니다." : hasLocal(s) ? "초안 변경 사항을 확인하고 있습니다." : "";
    put("outline-review-work", s.workKey ? "현재 작업 · " + (reviewWorkLabel(s, s.heldCompletionWorkKey || s.workKey) || "전체 개요") : "");
    put("outline-review-activity", kind && kind !== "applied-review" ?
      `${reviewNames[kind]} 진행 중 · ${progressTime(s)}` : "");
    element("outline-review-reservation").hidden = !state;
    if (state) {
      const waiting = state.state === "waiting-for-proposal";
      const running = state.state === "running";
      const report = s.appliedReview.results.find(row => row.id === state.id);
      put("outline-review-reservation-status", running ? "검토 진행 중" : "대기");
      element("outline-review-reservation-status").dataset.state = state.state;
      put("outline-review-reservation-reason", running ?
        "반영한 내용과 직접 영향을 받은 연결을 확인합니다. " + progressTime(s) : restriction ||
        (waiting ? `${sectionName(s, state.awaited_scope)} 문안을 반영하거나 거절할 때까지 기다립니다.` : "반영한 내용을 검토할 예정입니다."));
      const list = element("outline-review-applications");
      const signature = JSON.stringify([report?.applications, s.labelSignature]);
      if (list.dataset.applications !== signature) {
        list.dataset.applications = signature;
        list.replaceChildren(...appliedLineage(s, report));
      }
      const start = controls["start-applied-review"], cancel = controls["cancel-applied-review"];
      start.hidden = running;
      start.disabled = !state.can_start || disabled || hasLocal(s);
      start.setAttribute("aria-describedby", "outline-review-reservation-reason");
      cancel.textContent = running ? "변경 검토 중단" : "이 예약 취소";
      cancel.disabled = Boolean(s.action || conflict(s));
    }
    element("outline-review-evaluation-reservation").hidden = !s.queuedReview;
    const reservedEvaluation = s.queuedReview === "confirm-completion" ? "완성 확인" : "전체 평가";
    put("outline-queued-review-title", reservedEvaluation + " 예약");
    put("outline-queued-review", s.queuedReview ? "현재 요청이 끝난 뒤 진행합니다." : "");
    controls["cancel-queued-review"].textContent = reservedEvaluation + " 예약 취소";
    put("outline-review-controls-reason", restriction);
    const wholeReview = controls["review-full-outline"];
    wholeReview.textContent = s.pending && !protectedDraft(s) && kind !== "full-review" ? "전체 평가 예약" : "전체 평가";
    wholeReview.setAttribute("aria-describedby", "outline-review-controls-reason");
    wholeReview.hidden = Boolean(s.queuedReview);
    wholeReview.disabled = !s.view || conflict(s) || busy(s) ||
      restoringHistory(s) || Boolean(s.queuedReview || kind === "full-review" || draftComposition(s) || s.composingReply);
    renderReviewResults(s, disabled);
    restoreReviewPosition(s);
    updateReviewReading(s);
  }

  const dialogueScrollState = () => ({
    follow: true, initial: true, serial: 0, authors: new Map()
  });

  function dialogueItems() {
    return [...dialogue.children].flatMap(item => item === transcript ? [...transcript.children] : [item]);
  }

  const dialogueKey = item => item.dataset.outlineDialogueKey || item.id;
  const markDialogueItem = (item, key) => {
    item.dataset.outlineDialogueKey = key;
    transcript.append(item);
  };

  function guideGeometry() {
    const height = guideScroll.clientHeight;
    if (!dialog.open || !height) return null;
    const content = guideScroll.scrollHeight;
    const top = Math.min(Math.max(0, content - height), Math.max(0, guideScroll.scrollTop));
    const edge = guideScroll.getBoundingClientRect().top + guideScroll.clientTop;
    const bounds = dialogue.getBoundingClientRect();
    const first = Math.max(0, top + bounds.top - edge);
    const last = Math.max(first, Math.min(content - height, top + bounds.bottom - edge - height));
    return { top, edge, height, content, width: guideScroll.clientWidth, first, last };
  }

  function rememberGuidePosition(s, view) {
    if (!view) return;
    const scroll = s.dialogueScroll;
    scroll.viewport = view;
    const item = dialogueItems().find(card => {
      const rect = card.getBoundingClientRect();
      return dialogueKey(card) && rect.height > 0 && rect.bottom > view.edge && rect.top < view.edge + view.height;
    });
    const rect = item?.getBoundingClientRect();
    scroll.anchor = item && { key: dialogueKey(item), offset: rect.top - view.edge };
    const group = s.reading.groups.find(message => message.parts.includes(item));
    const content = (part) => part.getBoundingClientRect();
    if (group) {
      const anchor = outlineReadingAnchor(outlineReadingContent(group), view, group.key, content);
      scroll.contentAnchor = {
        ...(anchor || { key: group.key, offset: group.parts[0].getBoundingClientRect().top - view.edge }),
        width: view.width
      };
    } else if (item) {
      scroll.contentAnchor = {
        key: dialogueKey(item), offset: rect.top - view.edge, width: view.width,
        ratio: Math.max(0, (view.edge - rect.top) / Math.max(1, rect.height))
      };
    }
  }

  function sameGuideLayout(view, previous) {
    return view && previous && previous.height === view.height &&
      previous.width === view.width && previous.content === view.content;
  }

  function clearReadingEvidence(s) {
    clearTimeout(s.reading.sampleTimer);
    s.reading.sampleTimer = undefined;
    s.reading.stable.clear();
  }

  function trackDialogueScroll(s, view) {
    const scroll = s.dialogueScroll;
    const previous = scroll.viewport;
    if (!sameGuideLayout(view, previous) || Math.abs(view.top - previous.top) < 0.5) return false;
    const limit = top => Math.max(view.first, Math.min(top, view.last));
    if (Math.abs(limit(view.top) - limit(previous.top)) > 0.5) {
      s.reading.touched = true;
      if (s.reading.directWait && view.top < previous.top) s.reading.directWait = false;
      scroll.initial = false;
      scroll.follow = view.last - view.top <= 1;
      scroll.messageFocus = undefined;
      clearReadingEvidence(s);
    }
    rememberGuidePosition(s, view);
    scheduleReadingSave(s);
    return true;
  }

  function selectMessage(s, action) {
    const view = guideGeometry(), groups = s.reading.groups;
    if (!view || !groups.length) return;
    const scroll = s.dialogueScroll;
    const selected = groups.find(group => group.key === scroll.messageFocus) || outlineReadingCurrent(groups, view);
    const index = groups.indexOf(selected);
    const from = action === "unread" ? groups.find(group =>
      s.reading.unread.has(group.key) && !outlineReadingStartsInView(group, view)) :
      groups[action === "first" ? 0 : action === "last" ? groups.length - 1 : index + (action === "next" ? 1 : -1)];
    if (!from) return;
    if (action === "next" && selected) readMessage(s, selected.key);
    activateReading(s, true);
    scroll.initial = false;
    scroll.target = undefined;
    scroll.messageFocus = from.key;
    const destination = action === "first" ? view.first : action === "last" ? view.last :
      view.top + from.parts[0].getBoundingClientRect().top - view.edge;
    guideScroll.scrollTop = Math.max(view.first, Math.min(view.last, destination));
    scroll.follow = action === "last";
    rememberGuidePosition(s, guideGeometry());
    updateReading(s, guideGeometry());
    scheduleReadingSave(s);
  }

  function setBadge(badge, count, kind = "메시지") {
    if (!badge) return;
    badge.hidden = count === 0;
    const text = count ? String(count) : "";
    if (badge.textContent !== text) badge.textContent = text;
    const label = "미확인 " + kind + " " + count + "개";
    if (badge.getAttribute("aria-label") !== label) badge.setAttribute("aria-label", label);
  }

  function updateReading(s, view) {
    const reading = s.reading;
    const groups = reading.groups;
    const number = groups.findIndex(group => group.key === s.dialogueScroll.messageFocus);
    const index = number < 0 ? groups.indexOf(outlineReadingCurrent(groups, view)) : number;
    const earliest = groups.find(group => reading.unread.has(group.key));
    for (const group of groups) {
      const first = group.parts[0];
      const unread = reading.unread.has(group.key);
      if ((group === earliest) !== group.boundary) {
        group.boundary = group === earliest;
        first.classList.toggle("outline-new-boundary", group.boundary);
      }
      if (unread === group.isUnread) continue;
      group.isUnread = unread;
      first.classList.toggle("outline-new-message", unread);
      if (group.control) {
        if (unread) group.control.removeAttribute("aria-hidden");
        else group.control.setAttribute("aria-hidden", "true");
        group.control.tabIndex = unread ? 0 : -1;
        group.control.disabled = !unread;
      }
    }
    for (const badge of unreadBadges) setBadge(badge, reading.unread.size);
    if (messagePosition) {
      const position = String(index + 1) + " / " + groups.length;
      if (messagePosition.textContent !== position) messagePosition.textContent = position;
    }
    if (messageNav) messageNav.hidden = !view;
    const available = {
      first: index > 0 || view && view.top - view.first > 1,
      prev: index > 0,
      next: index >= 0 && index < groups.length - 1,
      last: index >= 0 && (index < groups.length - 1 || view && view.last - view.top > 1)
    };
    for (const [key, control] of Object.entries(messageControls)) {
      if (control) control.disabled = !view || !groups.length || !available[key];
    }
    const offscreen = view && groups.find(group =>
      reading.unread.has(group.key) && !outlineReadingStartsInView(group, view));
    if (offscreen) {
      const before = offscreen.parts[0].getBoundingClientRect().top < view.edge;
      dialogueJump.dataset.direction = before ? "first" : "last";
      const label = (before ? "↑ " : "↓ ") + "새 메시지로 이동";
      if (dialogueJump.textContent !== label) dialogueJump.textContent = label;
      dialogueJump.setAttribute("aria-label", (before ? "위쪽 " : "아래쪽 ") + "새 메시지로 이동");
      dialogueJump.hidden = false;
    } else {
      if (document.activeElement === dialogueJump && view) guideScroll.focus({ preventScroll: true });
      dialogueJump.hidden = true;
    }
    scheduleReadingSample(s);
  }

  function activateReading(s, direct) {
    s.reading.intent = "dialogue";
    if (direct) {
      s.reading.touched = true;
      s.dialogueScroll.initial = false;
    }
    scheduleReadingSample(s);
  }

  function readingContext(s) {
    return live(s) && dialog.open && !restoringHistory(s) && !s.referencePicker &&
      document.visibilityState === "visible" && document.hasFocus() &&
      (s.reading.intent === "dialogue" || s.reading.directWait || dialog.hasAttribute("data-dialogue-focus"));
  }

  function scheduleReadingSample(s) {
    if (s.reading.sampleTimer !== undefined || !s.reading.unread.size || !readingContext(s)) return;
    const view = guideGeometry();
    if (!view || !s.reading.groups.some(group =>
      s.reading.unread.has(group.key) && outlineReadingVisible(group, view))) return;
    s.reading.sampleTimer = setTimeout(() => {
      s.reading.sampleTimer = undefined;
      const currentView = guideGeometry();
      if (!readingContext(s) || !currentView) {
        s.reading.stable.clear();
        return;
      }
      const { active, confirmed } = outlineReadingSample(s.reading, currentView, performance.now());
      for (const key of confirmed) readMessage(s, key);
      if (active) scheduleReadingSample(s);
    }, 140);
  }

  function readMessage(s, key) {
    const reading = s.reading;
    if (!reading.unread.delete(key)) return;
    reading.stable.delete(key);
    reading.checked.delete(key);
    const control = reading.groups.find(group => group.key === key)?.control;
    if (control && document.activeElement === control) guideScroll.focus({ preventScroll: true });
    updateReading(s, guideGeometry());
    scheduleReadingSave(s);
  }

  function readingStatePayload(s) {
    const saved = !s.reading.touched && !s.dialogueScroll.restorationDone ? s.reading.restoreAnchor : null;
    const anchor = saved ?? s.dialogueScroll.contentAnchor;
    const width = Number(dialog.dataset.dialogueWidth);
    return {
      unread: [...s.reading.unread], anchor: anchor ? {
        key: anchor.key, offset: anchor.offset,
        ...(anchor.section !== undefined ? { section: anchor.section } : {}),
        ...(anchor.ratio !== undefined ? { ratio: anchor.ratio } : {})
      } : null, width: width > 0 ? width : null,
      review: { unread: [...s.reviewReading.unread], anchor: s.reviewReading.restoreAnchor || s.reviewReading.anchor || null }
    };
  }

  function persistReading(s) {
    clearTimeout(s.reading.saveTimer);
    s.reading.saveTimer = undefined;
    if (!live(s) || !s.historyGroup || !s.reading.loaded) return Promise.resolve();
    const state = readingStatePayload(s);
    const key = JSON.stringify(state);
    if (key === s.reading.saved) return s.reading.saving ?? Promise.resolve();
    const requestState = s.reading;
    const writing = request("editor-outline-reading", { group_id: s.historyGroup, state }).then(result => {
      if (result?.saved) requestState.saved = key;
    }).catch(() => { /* Keep current reading state when storage is unavailable. */ }).finally(() => {
      if (requestState.saving === writing) requestState.saving = undefined;
    });
    s.reading.saving = writing;
    return writing;
  }

  function scheduleReadingSave(s) {
    if (!s.reading.loaded || s.reading.saveTimer !== undefined) return;
    s.reading.saveTimer = setTimeout(() => { if (live(s)) persistReading(s); }, 180);
  }

  function loadReading(s) {
    const group = s.historyGroup;
    const reading = s.reading;
    if (!group || reading.loading || reading.loaded) return;
    reading.loading = true;
    const restore = result => {
      if (!live(s) || s.historyGroup !== group || s.reading !== reading) return;
      const state = result?.state;
      reading.loaded = true;
      for (const key of Array.isArray(state?.unread) ? state.unread : []) {
        if (typeof key !== "string") continue;
        // A live result already read while this lookup waited stays read.
        if (!reading.arrived.has(key)) {
          reading.unread.add(key);
          reading.restoredUnread.add(key);
        }
        reading.arrived.add(key);
      }
      reading.restoreAnchor = state?.anchor ?? null;
      for (const key of Array.isArray(state?.review?.unread) ? state.review.unread : []) {
        if (typeof key !== "string" || s.reviewReading.arrived.has(key)) continue;
        s.reviewReading.unread.add(key);
        s.reviewReading.arrived.add(key);
      }
      s.reviewReading.restoreAnchor = state?.review?.anchor ?? null;
      restoreReviewPosition(s);
      updateReviewReading(s);
      if (!dialog.dataset.dialogueWidth)
        dialog.dispatchEvent(new CustomEvent("outline-reading-restored", { detail: { width: state?.width ?? null } }));
      syncDialogueScroll(s);
      if (reading.arrived.size || s.reviewReading.arrived.size) scheduleReadingSave(s);
    };
    request("editor-outline-reading", { group_id: group, state: null }).then(restore, () => restore(null));
  }

  function visibleDialogueItem(keys, items) {
    for (const key of keys) {
      const item = items.find(card => dialogueKey(card) === key && card.getClientRects().length);
      if (item) return item;
    }
    return null;
  }

  function outputStart(item, view) {
    const divider = item.previousElementSibling;
    const result = item.getBoundingClientRect();
    if (divider?.classList.contains("outline-work-transition")) {
      const boundary = divider.getBoundingClientRect();
      if (result.top - boundary.top + Math.min(result.height, 48) <= view.height) return boundary.top;
    }
    return result.top;
  }

  function syncDialogueScroll(s) {
    const scroll = s.dialogueScroll;
    const reading = s.reading;
    let view = guideGeometry();
    if (!view) {
      updateReading(s, null);
      clearReadingEvidence(s);
      return;
    }
    const items = dialogueItems();
    const target = scroll.target && visibleDialogueItem(scroll.target.keys, items);
    let top = scroll.viewport?.top ?? 0;
    const position = reading.restoreAnchor && !reading.touched &&
      (!s.historyGroup || reading.loaded) ? reading.restoreAnchor : null;
    const restoreReady = s.historyReady && (!s.historyGroup || reading.loaded);
    const saved = restoreReady && !reading.touched && !scroll.restorationDone ? position : null;
    let candidate = saved ?? scroll.contentAnchor;
    if (!candidate && scroll.anchor) candidate = scroll.anchor;
    if (candidate) {
      const message = reading.groups.find(group => group.key === candidate.key);
      const section = message && candidate.section !== undefined ? outlineReadingContent(message)[candidate.section] : null;
      const anchor = section?.getClientRects().length ? section : message?.parts[0] ??
        visibleDialogueItem([candidate.key], items);
      if (anchor) {
        const rect = anchor.getBoundingClientRect();
        const oldWidth = candidate.width;
        const offset = (saved || oldWidth && oldWidth !== view.width) && candidate.offset < 0 && candidate.ratio !== undefined
          ? -candidate.ratio * rect.height : candidate.offset;
        top = view.top + rect.top - view.edge - offset;
        if (saved) {
          scroll.initial = false;
          scroll.restorationDone = true;
        }
      }
    }
    if (!scroll.restorationDone && restoreReady && !reading.touched) {
      // Resolve the stored position at most once, after deferred History has
      // supplied its candidates. A position chosen locally always wins.
      const unread = reading.groups.find(group =>
        reading.restoredUnread.has(group.key) && reading.unread.has(group.key));
      if (!target && unread) {
        top = Math.min(view.last, view.top + unread.parts[0].getBoundingClientRect().top - view.edge);
        scroll.initial = false;
        scroll.messageFocus = unread.key;
      }
      scroll.restorationDone = true;
    }
    if (target) {
      const arrival = scroll.target.kind === "arrival";
      if ((!arrival && (scroll.follow || scroll.target.kind === "author")) ||
          (arrival && scroll.target.follow && !(scroll.target.hidden && reading.touched) && !saved)) {
        top = Math.min(view.last,
          view.top + (arrival ? target.getBoundingClientRect().top : outputStart(target, view)) - view.edge);
        if (arrival) scroll.messageFocus = reading.groups.find(group => group.parts.includes(target))?.key;
        clearReadingEvidence(s);
      }
      scroll.target = undefined;
      scroll.initial = false;
    } else if (scroll.initial && (restoreReady || (!s.historyGroup && s.view))) {
      const latest = visibleDialogueItem(scroll.latest || [], items) ||
        visibleDialogueItem(["outline-message", "outline-question", "outline-proposal-fallback"], items);
      if (latest) {
        top = Math.min(view.last, view.top + outputStart(latest, view) - view.edge);
        scroll.initial = false;
      }
    }
    // Only restore an anchor if layout moved it. Preserve native momentum.
    if (Math.abs(guideScroll.scrollTop - top) >= 0.5)
      guideScroll.scrollTop = Math.max(0, Math.min(view.content - view.height, top));
    view = guideGeometry();
    updateReading(s, view);
    rememberGuidePosition(s, view);
  }

  function transitionWork(s, workKey) {
    if (!workKey) return null;
    const todoId = workKey.startsWith("todo:") ? workKey.slice(5) : null;
    const todo = todoId && s.view?.todos.find(item => item.id === todoId);
    const structuralScope = todoId?.startsWith("structure:") ? todoId.slice(10) : null;
    const directScope = workKey.startsWith("scope:") ? workKey.slice(6) : null;
    const scope = todo?.scope || directScope || structuralScope;
    if (!scope || (!todo && scope === "overall")) return null;
    const item = sectionState(s, scope);
    if (!item && !s.scopeLabels.has(scope) && !Object.hasOwn(sectionLabels, scope)) return null;
    const name = (item ? ownSectionName(s, item, Boolean(item.parent)) :
      sectionName(s, scope).split(" › ").at(-1)).trim();
    if (!name) return null;
    const ending = name.charCodeAt(name.length - 1) - 0xAC00;
    const consonant = ending >= 0 && ending < 11172 ? ending % 28 : 0;
    return {
      // A structural TODO and direct work on its exact scope share one dialogue group.
      identity: structuralScope === scope ? "scope:" + scope : workKey,
      title: name + (consonant && consonant !== 8 ? "으로 전환" : "로 전환"),
      description: todo?.task?.trim()
    };
  }

  function placeRetryFailures(s, shown, failures) {
    const local = new Map(s.localTurns.filter(turn => turn.id).map(turn => [turn.id, turn]));
    const historyOrder = (s.view?.history_refs || []).map(ref => ref.record_id);
    const visibleIds = new Set(shown.map(turn => turn.id));
    const byAnchor = new Map();
    for (const failure of failures) {
      let anchor = failure.after_record_id ?? null;
      if (anchor && !visibleIds.has(anchor)) {
        const index = historyOrder.indexOf(anchor);
        anchor = index < 0 ? undefined : historyOrder.slice(0, index).findLast(id => visibleIds.has(id)) ?? null;
      }
      if (!byAnchor.has(anchor)) byAnchor.set(anchor, []);
      byAnchor.get(anchor).push({
        id: failure.id, failureId: failure.id, text: failure.record_id ? null : failure.text,
        error: failure.error, state: failure.state,
        phase: ["reevaluate", "confirm-completion"].includes(failure.operation) ? "outline_review" : null,
        action: ["start-todo", "auto-guide"].includes(failure.operation) ? "start" : null,
        work_key: failure.todo_id ? "todo:" + failure.todo_id : null,
        scrollId: local.get(failure.request_id)?.scrollId
      });
    }
    return [
      ...(byAnchor.get(null) || []),
      ...shown.flatMap(turn => [turn, ...(turn.id ? byAnchor.get(turn.id) || [] : [])]),
      ...(byAnchor.get(undefined) || [])
    ];
  }

  function visibleProposalRecords(s) {
    return (s.view?.proposal_history || []).filter(record => !record.history_record_id ||
      (!restoringHistory(s) && !s.missingHistoryRecords.has(record.history_record_id)));
  }

  function drawTranscript(s) {
    const records = visibleProposalRecords(s);
    const visibleTurns = (s.historyPreview ?? s.turns).filter(turn => !s.supersededHistoryIds.has(turn.id))
      .flatMap(turn => isReviewOutput(turn) ? turn.text ? [{ ...turn, response: null, error: null,
        review: null, phase: null, action: null, work_key: null, output_work_key: null }] : [] : [turn]);
    const represented = new Set(visibleTurns.map(turn => turn.id));
    const currentRecords = s.currentTurn ? [...historyRecordIds(s.view)].filter(id =>
      !s.currentTurn.baseline.includes(id) && !s.supersededHistoryIds.has(id)) : [];
    const pendingReplies = new Map([...s.liveResponses].filter(([, response]) => !isReviewOutput(response)));
    const byRecord = new Map([...pendingReplies.values()].filter(item => item.record_id)
      .map(item => [item.record_id, item]));
    const eligible = retryRequests(s).filter(retry => !isReviewOperation(retry.operation));
    const unavailable = s.historyUnavailable ? eligible.filter(retry => retry.record_id &&
      !represented.has(retry.record_id) && !byRecord.has(retry.record_id)) : [];
    const failures = [...retryFailures(s).filter(retry => !isReviewOperation(retry.operation)), ...unavailable];
    const fallbackRequests = new Set(failures.map(failure => failure.request_id).filter(Boolean));
    const byRetryId = new Map(eligible.map(retry => [retry.id, retry]));
    const byRetryRecord = new Map(eligible.filter(retry => retry.record_id).map(retry => [retry.record_id, retry]));
    const byRetryRequest = new Map(eligible.filter(retry => retry.request_id).map(retry => [retry.request_id, retry]));
    const shown = visibleTurns.map(turn => {
      const liveReply = byRecord.get(turn.id);
      if (!liveReply) return turn;
      pendingReplies.delete(liveReply.response_id);
      const fields = ["model", "effort", "elapsed", "input_tokens", "output_tokens"];
      const response_metadata = Object.fromEntries(fields.map(field => {
        const live = liveReply.response_metadata?.[field];
        return [field, live && live !== "미확인" ? live : turn.response_metadata?.[field] || "미확인"];
      }));
      return { ...turn, response: liveReply.response, response_metadata, state: "completed",
        review: liveReply.review ?? turn.review,
        output_work_key: liveReply.work_key ?? turn.output_work_key };
    });
    const liveTurn = item => ({
      id: item.record_id || item.response_id, phase: item.phase, state: "completed",
      response: item.response, response_metadata: item.response_metadata,
      review: item.review,
      output_work_key: item.work_key
    });
    for (const turn of s.localTurns) {
      if (isReviewOperation(turn.retryOperation || turn.operation)) continue;
      if (turn === s.currentTurn && currentRecords.some(id => represented.has(id))) continue;
      const retry = byRetryRequest.get(turn.id);
      if (!fallbackRequests.has(turn.id) && !(retry?.record_id && represented.has(retry.record_id))) shown.push(turn);
      for (const reply of pendingReplies.values()) {
        if (reply.request_id !== turn.id) continue;
        shown.push(liveTurn(reply));
        pendingReplies.delete(reply.response_id);
      }
    }
    shown.push(...Array.from(pendingReplies.values(), liveTurn));
    const turns = placeRetryFailures(s, shown, failures);
    const activeId = proposalCurrent(s) ? s.view.proposed_edit.id : null;
    const history = new Map((s.view?.history_refs || []).map(ref => [ref.record_id, ref.historical_scope]));
    const resumedResponse = s.view?.discussion_restored && s.guidance?.response_record_id;
    const activeWork = s.view?.work_paused ? null : [s.view?.current_todo_id, s.view?.current_section];
    const signature = JSON.stringify([turns, eligible, records, [...history], activeId,
      activeWork, s.labelSignature, s.todoSignature, currentRecords, s.currentTurn?.accepted, resumedResponse]);
    if (s.transcriptSignature !== signature) {
      const scroll = s.dialogueScroll;
      const focused = document.activeElement;
      const activeControl = focused?.dataset.outlineProposalControl;
      const detailFocus = focused?.dataset.outlineReviewDetail;

      const retryFocus = focused?.dataset.outlineRetryId;
      const readingFocus = focused?.dataset.outlineReadKey;
      const staticFocused = proposalCard.contains(focused);
      if (proposalCard.parentElement !== proposalFallback) proposalFallback.append(proposalCard);
      proposalCard.querySelector(".outline-read-actions")?.remove();
      proposalCard.classList.remove("outline-new-message", "outline-new-boundary");
      transcript.replaceChildren();
      const seen = new Set();
      s.reading.groups = [];
      const messages = new Map();
      let lastWork = null;
      function appendOutput(card, key, workKey, messageKey = null) {
        const work = transitionWork(s, workKey);
        if (work) {
          if (lastWork && lastWork !== work.identity) {
            const divider = node("div", undefined, "outline-work-transition");
            const title = node("p", undefined, "outline-work-transition-title");
            title.append(node("span", work.title));
            divider.append(title);
            if (work.description) divider.append(node("p", work.description, "outline-work-transition-description"));
            markDialogueItem(divider, "transition:" + key);
          }
          lastWork = work.identity;
        }
        markDialogueItem(card, key);
        if (messageKey) {
          if (!messages.has(messageKey)) {
            const group = createReadingGroup(s, messageKey, card);
            s.reading.groups.push(group);
            messages.set(messageKey, group);
          } else registerReadingPart(messages.get(messageKey), card);
        }
      }
      function appendProposal(record, correlated, outputWorkKey) {
        seen.add(record.edit.id);
        const card = record.edit.id === activeId ? proposalCard : pastProposalCard(s, record, correlated);
        const key = "proposal:" + record.edit.id;
        appendOutput(card, key, record.historical ? null : outputWorkKey || record.work_key, key);
        return key;
      }
      function appendFailure(turn, key, retry) {
        const detail = retry?.error || turn.error;
        if (!retry && !detail && !["failed", "cancelled", "interrupted"].includes(turn.state)) return null;
        const errorKey = "error:" + (retry?.id || turn.failureId || key);
        if (!retry) markDialogueItem(node("p", detail || "요청 미완료", "error"), errorKey);
        else {
          const row = node("div", undefined, "outline-request-failure");
          if (detail && detail !== "요청 미완료") row.append(node("p", detail, "error"));
          const control = button("요청 재시도", () => perform("retry-request", { retry_id: retry.id }));
          control.dataset.outlineRetryId = retry.id;
          row.append(control);
          markDialogueItem(row, errorKey);
        }
        return errorKey;
      }
      scroll.latest = [];
      for (const turn of turns) {
        const retry = turn.failureId ? byRetryId.get(turn.failureId) :
          turn.scrollId ? byRetryRequest.get(turn.id) : byRetryRecord.get(turn.id);
        const key = turn.scrollId || turn.id;
        const entry = [];
        if (turn.text) {
          const currentRecord = currentRecords.includes(turn.id);
          const accepted = turn.accepted || (currentRecord && s.currentTurn?.accepted);
          const state = accepted ? "✓ 전송됨" : turn.state === "sending" ? "전송 중…" :
            turn.state === "waiting" || currentRecord ? "전송 확인되지 않음" :
              turn.state === "completed" ? "완료됨" : "확인되지 않음";
          const card = plotCard("나", turn.text, state, "author");
          card.dataset.state = turn.state;
          const author = "author:" + (scroll.authors.get(turn.id) || key);
          entry.push(author);
          markDialogueItem(card, author);
        }
        const related = records.find(record => record.edit.id === turn.action_proposal_id);
        const label = actionResults[turn.action] || "";
        const [kind, ...identity] = (turn.work_key || "").split(":");
        const target = identity.join(":");
        const historical = history.get(turn.id);
        const todo = !historical && kind === "todo" ? s.view?.todos.find(item => item.id === target) : null;
        const scope = historical || related?.edit.section || todo?.scope || (kind === "scope" ? target : null);
        const targetLabel = [label, historical && "이전 대상", scope && sectionName(s, scope), todo?.task].filter(Boolean).join(", ");
        if (targetLabel) markDialogueItem(node("p", targetLabel, "outline-task-meta"), "context:" + key);
        const exactProposal = (s.view?.proposal_history || []).find(record => turn.id &&
          record.history_record_id === turn.id && (!turn.proposal_id || record.edit.id === turn.proposal_id));
        const proposalId = exactProposal?.edit.id ?? s.reading.proposals.get(turn.id || turn.scrollId);
        const linked = proposalId && records.find(record => record.edit.id === proposalId);
        if (turn.response) {
          const state = resumedResponse === turn.id ? "이전 논의 이어가기" : "";
          const card = plotCard("플롯 및 구성 설계", turn.response, state, "agent");
          if (turn.id) card.dataset.outlineHistoryId = turn.id;
          if (turn.state === "completed" && turn.response_metadata) card.append(responseMetadataFooter(turn.response_metadata));
          const response = "reply:" + key;
          entry.push(response);
          const messageKey = proposalId ? "proposal:" + proposalId : "response:" + (turn.id || turn.scrollId);
          appendOutput(card, response, turn.state === "completed" && !historical ? turn.output_work_key : null,
            turn.state === "completed" ? messageKey : null);
        }
        if (linked && !seen.has(linked.edit.id)) entry.push(appendProposal(linked, true, turn.output_work_key));
        const failure = appendFailure(turn, key, retry);
        if (failure) entry.push(failure);
        if (entry.length) scroll.latest = entry;
      }
      const hasTurnStart = scroll.latest.length > 0;
      for (const record of records) if (!seen.has(record.edit.id)) {
        const key = appendProposal(record, false);
        if (!hasTurnStart) scroll.latest = [key];
      }
      s.transcriptSignature = signature;
      if (staticFocused && focused.isConnected && !focused.hidden) focused.focus({ preventScroll: true });
      else if (activeControl) [...transcript.querySelectorAll("[data-outline-proposal-control]")].find(control =>
        control.dataset.outlineProposalControl === activeControl)?.focus({ preventScroll: true });
      else if (detailFocus) [...transcript.querySelectorAll("[data-outline-review-detail]")].find(control =>
        control.dataset.outlineReviewDetail === detailFocus)?.focus({ preventScroll: true });
      else if (retryFocus) [...transcript.querySelectorAll("[data-outline-retry-id]")].find(control =>
        control.dataset.outlineRetryId === retryFocus)?.focus({ preventScroll: true });
      else if (readingFocus) [...transcript.querySelectorAll("[data-outline-read-key]")].find(control =>
        control.dataset.outlineReadKey === readingFocus)?.focus({ preventScroll: true });
    }
    addFallbackReadingGroup(s);
    materializeArrivals(s);
    for (const control of transcript.querySelectorAll("[data-outline-proposal-control], [data-outline-retry-id]")) {
      control.disabled = busy(s) || Boolean(s.pending || s.opinion) || restoringHistory(s) || conflict(s);
    }
  }

  function registerReadingPart(group, part) {
    part.dataset.outlineReadingKey = group.key;
    group.parts.push(part);
  }

  function readingAction(s, key, markRead = readMessage) {
    const actions = node("div", undefined, "outline-read-actions");
    const control = button("읽음 처리", () => markRead(s, key), "quiet");
    control.classList.add("outline-read-message");
    control.addEventListener("mousedown", event => {
      if (event.button === 0 && documentPanel.contains(document.activeElement)) event.preventDefault();
    });
    control.dataset.outlineReadKey = key;
    actions.append(control);
    return { actions, control };
  }

  function createReadingGroup(s, key, card, markRead) {
    const group = { key, parts: [] };
    registerReadingPart(group, card);
    const host = card.querySelector(".advice-message-header");
    const { actions, control } = readingAction(s, key, markRead);
    if (host) host.append(actions);
    else if (card.matches("article, section")) card.prepend(actions);
    else return group;
    group.control = control;
    return group;
  }

  function addFallbackReadingGroup(s) {
    const reading = s.reading;
    const previous = reading.groups.filter(group => group.fallback);
    if (previous.length) reading.groups = reading.groups.filter(group => !group.fallback);
    const guidance = s.guidance;
    const id = guidance?.response_record_id || guidance?.response_id;
    const parts = ["outline-message", "outline-question", "outline-response-metadata"].map(element)
      .filter(item => !item.hidden && item.textContent);
    const key = id && "response:" + id;
    const retained = [];
    if (key && parts.length && !reading.groups.some(group => group.key === key)) {
      let group = previous.find(group => group.key === key && group.parts[0] === parts[0]);
      if (!group) {
        const { actions, control } = readingAction(s, key, markRead);
        actions.id = "outline-fallback-reading-action";
        group = { key, parts: [], fallback: true, actions, control };
      }
      parts.at(-1).after(group.actions);
      for (const part of parts) part.dataset.outlineReadingKey = key;
      group.parts = [...parts, group.actions];
      reading.groups.push(group);
      retained.push(group);
    }
    if (proposalCard.parentElement === proposalFallback && !proposalCard.hidden && proposalCard.dataset.outlineProposalId) {
      const key = "proposal:" + proposalCard.dataset.outlineProposalId;
      if (!reading.groups.some(group => group.key === key)) {
        let group = previous.find(group => group.key === key && proposalCard.contains(group.control));
        if (!group) {
          proposalCard.querySelector(".outline-read-actions")?.remove();
          group = createReadingGroup(s, key, proposalCard);
          group.fallback = true;
        }
        reading.groups.push(group);
        retained.push(group);
      }
    }
    for (const group of previous) if (!retained.includes(group)) group.actions?.remove();
    const fallbackAction = document.getElementById("outline-fallback-reading-action");
    if (fallbackAction && !reading.groups.some(group => group.actions === fallbackAction)) fallbackAction.remove();
  }

  function materializeArrivals(s) {
    const reading = s.reading;
    if (!reading.pending.length) return;
    const unresolved = [];
    const arrivals = [];
    for (const pending of reading.pending) {
      const fresh = reading.groups.filter(group => group.parts.some(part => pending.keys.has(dialogueKey(part))) ||
        pending.keys.has(group.key));
      if (!fresh.length) {
        unresolved.push(pending);
        continue;
      }
      const first = fresh.find(group => !reading.arrived.has(group.key));
      for (const group of fresh) {
        if (reading.arrived.has(group.key)) continue;
        reading.arrived.add(group.key);
        reading.unread.add(group.key);
        arrivals.push(group);
      }
      if (first) {
        s.dialogueScroll.target = {
          kind: "arrival", keys: [dialogueKey(first.parts[0])], follow: pending.follow, hidden: pending.hidden
        };
      }
      // Set aside correlation aliases whose History record is not visible yet.
      // Known messages may already be in the DOM before their other aliases.
      const aliases = new Set(fresh.flatMap(group => [
        group.key, ...group.parts.map(dialogueKey),
        ...(group.key.startsWith("response:") ?
          ["review:" + group.key.slice(9), "reply:" + group.key.slice(9)] : [])
      ]));
      const missing = [...pending.keys].filter(key => !aliases.has(key));
      if (missing.length && !s.historyReady) unresolved.push({ ...pending, follow: false, keys: new Set(missing) });
    }
    reading.pending = unresolved;
    if (!arrivals.length) return;
    const alerts = [dialogueJump, ...unreadBadges];
    clearTimeout(reading.pulseTimer);
    for (const target of alerts) {
      if (!target) continue;
      target.classList.remove("outline-unread-pulse");
      // Restart the arrival accent without adding text or moving focus.
      void target.offsetWidth;
      target.classList.add("outline-unread-pulse");
    }
    reading.pulseTimer = setTimeout(() => {
      for (const target of alerts) target?.classList.remove("outline-unread-pulse");
    }, 900);
    scheduleReadingSave(s);
  }

  function loadDialogue(s) {
    if (!s.historyGroup || (s.historyDeferred && (!s.historyArmed || conflict(s)))) return;
    const key = JSON.stringify([s.historyGroup, s.view?.history_refs, s.settledRequestId,
      (s.view?.proposal_history || []).map(item => item.history_record_id)]);
    if (key === s.historyLoadKey) return;
    clearTimeout(s.historyPoll);
    s.historyLoadKey = key;
    if (s.historyPreview) {
      s.historyPreview = undefined;
      render(s);
    }
    const group = s.historyGroup;
    const previous = [];
    let before = null;
    let historySnapshot;
    let missingRecords;
    const isCurrent = () => live(s) && s.historyLoadKey === key;
    const read = async () => {
      let outcome;
      try {
        do {
          const data = s.historyDeferred ? await call("history", {
            group_id: group, before, include_preview: !s.historyReady && !s.historyPreview
          }) :
            await request("editor-outline-dialogue", { group_id: group, before });
          if (!isCurrent()) return;
          outcome = data.history_state;
          if (outcome === "pending") {
            if (!s.historyReady && !s.historyPreview && data.turns?.length) {
              const active = historyRecordIds(s.view);
              s.historyPreview = data.turns.filter(turn => active.has(turn.id)).reverse();
              render(s);
            }
            s.historyPoll = setTimeout(read, 80);
            return;
          }
          if (outcome === "retired") {
            outcome = "unavailable";
            break;
          }
          historySnapshot ||= data.snapshot;
          missingRecords ||= data.missing_record_ids;
          previous.push(...(data.turns || []));
          before = data.next_cursor;
        } while (before);
      } catch (_) {
        outcome = "unavailable";
      }
      if (!isCurrent()) return;
      s.historyPreview = undefined;
      s.historyState = outcome || "ready";
      s.historyUnavailable = outcome === "unavailable";
      s.historyReady = true;
      if (missingRecords) s.missingHistoryRecords = new Set(missingRecords);
      if (!s.historyUnavailable || previous.length) {
        s.turns = previous.reverse();
        const authors = s.dialogueScroll.authors;
        for (const turn of s.localTurns) {
          if (!turn.text) continue;
          const replacement = s.turns.find(record => record.text === turn.text &&
            (turn.recordIds ? turn.recordIds.includes(record.id) :
              turn === s.currentTurn && !turn.baseline.includes(record.id)));
          if (replacement) authors.set(replacement.id, turn.scrollId);
        }
        const ids = new Set(previous.map(turn => turn.id));
        s.localTurns = s.localTurns.filter(turn => turn === s.currentTurn || !turn.recordIds?.some(id => ids.has(id)));
      }
      if (!historySnapshot || !snapshot(s, historySnapshot)) {
        render(s);
        if (historySnapshot && s.view.revision > historySnapshot.outline.revision) {
          try {
            const latest = await call("view", viewArguments(s));
            if (isCurrent()) snapshot(s, latest);
          } catch (_) {
            // The next ordinary outline action will refresh the draft state.
          }
        }
      }
      // A terminal history result has supplied every available correlation.
      // Do not let unresolved aliases from a missing record block the next
      // real arrival's follow decision.
      if (isCurrent()) s.reading.pending = [];
      if (s.historyDeferred && isCurrent() && !s.historyInteracted) startInitialEvaluation(s);
    };
    read();
  }

  function clearHistoryArm(s) {
    if (s.historyFrame !== undefined) cancelAnimationFrame(s.historyFrame);
    clearTimeout(s.historyArmTimer);
    s.historyFrame = s.historyArmTimer = undefined;
  }

  function armDialogueAfterDraft(s) {
    if (!s.historyDeferred || s.historyArmed || conflict(s) ||
        s.historyFrame !== undefined || s.historyArmTimer !== undefined) return;
    const arm = () => {
      clearHistoryArm(s);
      if (!live(s) || conflict(s) || s.historyArmed) return;
      s.historyArmed = true;
      loadReading(s);
      if (s.historyState === "empty") startInitialEvaluation(s);
      else loadDialogue(s);
    };
    // Visible windows get a paint before any History read. A background
    // WKWebView can suspend animation frames even after committing the DOM.
    if (document.visibilityState === "hidden") s.historyArmTimer = setTimeout(arm, 0);
    else s.historyFrame = requestAnimationFrame(() => {
      s.historyFrame = requestAnimationFrame(arm);
    });
  }

  function dialogueResultKeys(view) {
    const keys = [];
    if (view?.proposed_edit) keys.push("proposal:" + view.proposed_edit.id);
    for (const record of view?.proposal_history || []) keys.push("proposal:" + record.edit.id);
    return keys;
  }

  function queueDialogueResult(s, turn, settled) {
    if (turn.scrollGroup !== s.historyGroup || isReviewOperation(turn.retryOperation || turn.operation)) return;
    const scroll = s.dialogueScroll;
    const reading = s.reading;
    const retryKeys = retryRequests(s).filter(retry => retryOwnedByTurn(retry, turn)).map(retry => "error:" + retry.id);
    if (turn.state === "failed") {
      scroll.target = { kind: "error", keys: [
        ...retryKeys, "error:" + turn.scrollId, ...(turn.recordIds || []).map(id => "error:" + id)
      ] };
    }
    const responseKeys = (settled?.responses || []).filter(item => !isReviewOutput(item) && item.response_id && item.response && item.response_metadata)
      .flatMap(item => {
        const id = item.record_id || item.response_id;
        return ["response:" + id, "reply:" + id];
      });
    if (turn.state === "completed") {
      const proposal = s.view?.proposed_edit;
      if (turn.operation === "propose" && proposal && !turn.resultBaseline.has("proposal:" + proposal.id)) {
        const drafts = (settled?.responses || []).filter(item => item.phase === "outline_edit" && item.response_id);
        // With no recorded join, the one edit response of this exact
        // completed request belongs to its newly produced proposal.
        if (drafts.length === 1) reading.proposals.set(drafts[0].record_id || drafts[0].response_id, proposal.id);
        else if (turn.response) reading.proposals.set(turn.id || turn.scrollId, proposal.id);
      }
      if (turn.response) responseKeys.push("reply:" + turn.scrollId);
      for (const record of s.view?.proposal_history || []) {
        if (record.history_record_id && turn.recordIds?.includes(record.history_record_id)) {
          responseKeys.push("proposal:" + record.edit.id);
        }
      }
      // A snapshot can also disclose older proposals when a saved task is selected.
      // Only the current proposal or a record tied to this turn can be a new arrival.
      if (proposal && !turn.resultBaseline.has("proposal:" + proposal.id)) responseKeys.push("proposal:" + proposal.id);
      responseKeys.push(...(turn.recordIds || []).map(id => "reply:" + id));
    }
    if (!responseKeys.length) return;
    const blocked = reading.intent === "outside" || reading.unread.size || reading.pending.length;
    const follow = !blocked && (reading.directWait || scroll.follow);
    reading.pending.push({ keys: new Set(responseKeys), follow, hidden: !guideGeometry() });
  }

  function beginTurn(s, operation, args, options = {}) {
    if (!providerAction(s, operation) || isReviewOperation(options.retryOperation || operation)) return;
    s.startedAt = performance.now();
    const text = args.answer ?? args.request ?? args.topic ?? null;
    const scroll = s.dialogueScroll;
    s.currentTurn = { text, response: null, accepted: false, state: "sending", operation,
      answerCount: s.view.answers.length, baseline: [...historyRecordIds(options.previousView || s.view)],
      targetSerial: s.targetSerial,
      todoId: args.todo_id, retryOperation: options.retryOperation, opinion: options.opinion, opinionText: options.opinionText,
      scrollId: "local-" + ++scroll.serial, scrollGroup: s.historyGroup, resultBaseline: new Set(dialogueResultKeys(s.view)) };
    s.accepted = false;
    s.localTurns.push(s.currentTurn);
    if (text !== null && !options.opinion && !options.keepReply) reply.value = "";
    if (text) {
      scroll.follow = true;
      scroll.initial = false;
      s.reading.directWait = true;
      s.reading.intent = "dialogue";
      scroll.target = { kind: "author", keys: ["author:" + s.currentTurn.scrollId] };
    }
  }

  function beginPendingTurn(s, result, previousView) {
    let todoId;
    if (result.pending === "auto-guide") {
      todoId = s.view.current_todo_id;
      if (s.focusReplyAfterTurn === true) s.focusReplyAfterTurn = false;
    } else if (result.pending === "start-todo") {
      todoId = s.startIntent?.id;
    }
    // The new automatic request can already have a History reference in this snapshot.
    beginTurn(s, result.pending, { todo_id: todoId }, { previousView: result.pending === "auto-guide" ? previousView : null });
  }

  function finishTurn(s, result, previousView) {
    if (!s.currentTurn && ["auto-guide", "continue-applied-edit"].includes(result.pending))
      beginPendingTurn(s, result, previousView);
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
    if (settled.superseded) {
      if (settled.operation === "auto-guide" && turn.todoId) {
        for (const ref of s.view.history_refs || []) {
          if (ref.work_key === "todo:" + turn.todoId && !ref.answer_id && !ref.plot_accepted &&
              !ref.historical_scope && !turn.baseline.includes(ref.record_id)) s.supersededHistoryIds.add(ref.record_id);
        }
      }
      s.localTurns = s.localTurns.filter(item => item !== turn);
      s.currentTurn = undefined;
      if (result.pending) {
        beginPendingTurn(s, result, previousView);
        finishTurn(s, result, previousView);
      }
      return;
    }
    turn.accepted ||= settled.accepted === true;
    turn.state = settled.error || result.error ? "failed" : "completed";
    turn.error = settled.error || result.error || null;
    turn.recordIds = [...historyRecordIds(s.view)].filter(id => !turn.baseline.includes(id));
    const structuredReview = settled.responses?.some(item => item.review && item.response_id &&
      item.response && item.response_metadata);
    if (turn.state === "completed" && !turn.recordIds.length && !["add", "review-items"].includes(turn.operation) &&
        !s.view.history_refs && !structuredReview) {
      // Older hosts provide only the displayed response, without record IDs.
      const guidance = s.view.guidance;
      if (guidance) {
        turn.response = [guidance.message, guidance.question].filter(Boolean).join("\n");
        turn.response_metadata = guidance.response_metadata;
      }
    }
    const loaded = new Set(s.turns.map(item => item.id));
    if (turn.recordIds.some(id => loaded.has(id))) s.localTurns = s.localTurns.filter(item => item !== turn);
    if (turn.todoId && (turn.operation === "start-todo" || turn.retryOperation === "start-todo")) {
      if (turn.state === "failed") s.failedTodoStarts.add(turn.todoId);
      else s.failedTodoStarts.delete(turn.todoId);
    }
    if (turn.state === "failed") {
      if (turn.opinion) restoreOpinion(s, turn.opinion, turn.opinionText, turn.error);
      else if (turn.text && !reply.value && s.view.answers.length <= turn.answerCount &&
          ![...retryRequests(s), ...retryFailures(s)].some(retry => retryOwnedByTurn(retry, turn))) reply.value = turn.text;
    }
    if (turn.state === "completed" && turn.operation === "propose") s.requestEdit = false;
    queueDialogueResult(s, turn, settled);
    s.currentTurn = undefined;
    s.feedbackProposalId = undefined;
    s.initialEvaluationActive = false;
    if (result.pending && result.request_id !== turn.id) {
      beginPendingTurn(s, result, previousView);
      finishTurn(s, result, previousView);
    }
  }

  const referenceKey = row => JSON.stringify([row.path, row.line_range?.start, row.line_range?.end]);
  const referenceName = path => coreDocuments.find(([, key]) => key === path)?.[0] || path.split("/").at(-1);
  const referenceChoice = ({ path, line_range }) => ({ path, line_range });
  const referenceLabel = row => {
    const span = row.line_range;
    const label = span ? `${span.start}–${span.end}행` : "전체 문서";
    if (row.status === "reselect") return label + " (범위 재선택 필요)";
    if (row.status === "unavailable") return label + " (사용 불가)";
    if (row.selected_sha256 && row.current_sha256 && row.selected_sha256 !== row.current_sha256) {
      return label + " (저장 버전 갱신)";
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
    referenceOpen.textContent = `참고 자료 선택 (${s.referenceSelections?.length || 0}개 선택됨)`;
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
      node("p", `저장본 ${saved.sha256.slice(0, 7)}, ${saved.lines}행`, "advice-note"), modes, inputs, limits);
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

  let reviewMeasureFrame = 0;
  function clearReviewMeasure() {
    cancelAnimationFrame(reviewMeasureFrame);
    reviewMeasureFrame = 0;
    sectionReview.style.removeProperty("--outline-review-natural-height");
  }
  function scheduleReviewMeasure() {
    if (reviewMeasureFrame) return;
    reviewMeasureFrame = requestAnimationFrame(() => {
      reviewMeasureFrame = 0;
      if (!current || !dialog.open || sectionReview.hidden || sectionContent.hidden ||
          !sectionReview.getClientRects().length || !sectionContent.clientWidth) {
        clearReviewMeasure();
        return;
      }
      // Measure children rather than scrollHeight: scrollHeight is at least the
      // current viewport height and would retain stale space after collapsing.
      const naturalHeight = container => {
        if (container.hidden) return 0;
        const top = container.getBoundingClientRect().top;
        let bottom = 0;
        for (const child of container.children) {
          if (!child.getClientRects().length) continue;
          const margin = parseFloat(getComputedStyle(child).marginBottom) || 0;
          bottom = Math.max(bottom, child.getBoundingClientRect().bottom - top + container.scrollTop + margin);
        }
        const style = getComputedStyle(container);
        return bottom + (parseFloat(style.paddingBottom) || 0);
      };
      const style = getComputedStyle(sectionReview);
      const height = Math.ceil(sectionToggle.getBoundingClientRect().height +
        (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0) +
        (parseFloat(style.rowGap) || 0) + Math.max(naturalHeight(sectionList), naturalHeight(sectionDetail)));
      if (height > 0) {
        const value = height + "px";
        if (sectionReview.style.getPropertyValue("--outline-review-natural-height") !== value)
          sectionReview.style.setProperty("--outline-review-natural-height", value);
      }
    });
  }

  function render(s) {
    trackDialogueScroll(s, guideGeometry());
    const view = s.view;
    const locked = busy(s);
    const restoring = restoringHistory(s);
    const reviewing = locked || Boolean(s.pending) || restoring;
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
    const retained = visibleProposalRecords(s);
    const proposal = view?.proposed_edit || (!retained.length ? s.lastProposal : null);
    const presetNeeded = Boolean(view?.blank && !view.preset && !opened && view.can_preview && !recovering);
    const draftPrompt = element("outline-draft-prompt");
    const conversion = element("outline-conversion");
    const chooseInDraft = presetNeeded && (!compact.matches || s.pane === "draft");
    const presetPanel = chooseInDraft ? draftPrompt : conversion;
    if (presetFields.parentElement !== presetPanel) presetPanel.insertBefore(presetFields, presetPanel.lastElementChild);

    dialog.dataset.pane = s.pane;
    dialog.dataset.outlineArea = s.area;
    conversationPanel.hidden = s.area !== "conversation";
    reviewPanel.hidden = s.area !== "review";
    for (const [area, control] of Object.entries(areaTabs)) {
      control.setAttribute("aria-selected", String(s.area === area));
      control.tabIndex = s.area === area ? 0 : -1;
      control.disabled = !view || recovering;
    }
    dialog.dataset.view = s.pane; // existing shortcut observer reacts to pane changes
    dialog.dataset.todos = s.todosOpen ? "open" : "closed";
    dialog.dataset.recovery = view?.recovery || "ready";
    dialog.toggleAttribute("data-intro", intro);
    dialog.dataset.historyState = restoring ? "pending" : s.historyState || "empty";
    historyLoader.hidden = !restoring || !dialog.open || (compact.matches && s.pane !== "guide");
    put("outline-writing-status", recovering ? "복구 필요" :
      view?.structured && view.evaluation_state === "insufficient" ? "평가를 마치지 못했습니다. 다시 평가하세요." :
      writingLabels[currentStatus] || writingLabels.evaluation_needed);
    if (view) {
      const count = countsText(view, { includeZero: true }) +
        (view.structured && view.actual_required_unmet ? ", 필수 내용 미충족" : "");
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
    const contextButton = controls["working-context"];
    const contextButtonLabel = isContext ? "작업 중인 개요" : "작업 맥락";
    if (contextButton.textContent !== contextButtonLabel) contextButton.textContent = contextButtonLabel;
    put("outline-document-title", recovering ? "개요 복구" : isContext ? "작업 맥락" :
      isOriginal ? "원본 개요" : "작업 중인 개요");
    const storageWarning = s.recoveryWarning || s.reviewWarning;
    const showStructured = draftReader && s.draftLoaded && opened && !recovering && structuredMode(s) && s.draftProjection?.available;
    const notices = s.persistenceNotices || [];
    const checkpoint = showStructured && (!compact.matches || s.pane === "draft") ? notices.find(notice =>
      notice.area === "checkpoint" && notice.retryable && checkpointFailureCodes.has(notice.code)) : null;
    put("outline-draft-status", recovering || isContext ? "" : isOriginal ? "읽기 전용" :
      (view?.restored_work ? "복원된 임시 초안" : "임시 초안") +
        ([...s.fieldEdits.values()].some(entry => entry.error) ? ", 미반영 입력 있음" :
          checkpoint ? ", 미보관" : storageWarning ? ", 자동 보존 상태 확인 필요" :
            hasLocal(s) || s.edit ? ", 로컬 변경 사항 보존 중…" : ", 자동 보존") + ". 편집기에서 저장하세요.");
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
    original.hidden = !isOriginal && !recovering;
    originalSource.hidden = !isOriginal || !view?.has_conversion_original || recovering;
    element("outline-reader-controls").hidden = recovering || !isOriginal;
    controls["return-draft"].disabled = !view || recovering;
    element("outline-recovery").hidden = !recovering;
    element("outline-recovery-actions").hidden = !recovering;
    for (const control of recoverySources) {
      control.disabled = !view || s.loadingDraft || Boolean(s.action);
      control.setAttribute("aria-pressed", String(control.dataset.outlineRecoverySource === s.recoverySource));
    }
    for (const control of recoveryChoices) control.disabled = locked;
    element("outline-context").hidden = !isContext || recovering;
    controls["correct-context"].disabled = locked || recovering;

    const activeTodo = view?.work_paused ? null : (view?.todos || []).find(todo => todo.id === view.current_todo_id);
    const selectedTodo = (view?.todos || []).find(todo => todo.id === s.selectedTodoId);
    const selectedFocus = view?.structured ? localFocus(s, true) : null;
    const focus = view?.work_paused ? null : view?.current_section || activeTodo?.scope;
    const focusDetail = view?.guidance?.focus?.section === focus ? view?.guidance?.focus?.detail : null;
    const task = activeTodo?.task || focusDetail;
    const scope = focus && sectionName(s, focus);
    const heldWork = s.heldCompletionWorkKey && reviewWorkLabel(s, s.heldCompletionWorkKey);
    const currentLines = heldWork ? [["완료된 작업", "label"], [heldWork, "title"]] :
      !focus ? [["현재 작업 없음", "label"]] : compact.matches ?
      [["현재 작업: " + (task ? task + " (" + scope + ")" : scope), "compact"]] :
      [["현재 작업", "label"], [task || scope, "title"], ...(task ? [["항목: " + scope, "scope"]] : [])];
    putWorkHeading("outline-focus", currentLines);
    element("outline-focus").toggleAttribute("data-active-work", Boolean(focus || heldWork));
    const distinctSelection = selectedTodo && selectedTodo.id !== activeTodo?.id;
    const selectedLines = [];
    if (distinctSelection) {
      const selectedScope = sectionName(s, selectedTodo.scope);
      if (compact.matches) selectedLines.push(["선택한 할 일: " + selectedTodo.task + " (" + selectedScope + ")", "compact"]);
      else selectedLines.push(["선택한 할 일", "label"], [selectedTodo.task, "title"], ["항목: " + selectedScope, "scope"]);
    }
    if (selectedFocus && selectedFocus !== focus) {
      const selectedName = sectionName(s, selectedFocus);
      if (compact.matches) selectedLines.push(["선택한 항목: " + selectedName, "compact"]);
      else selectedLines.push(["선택한 항목", "label"], [selectedName, "title"]);
    }
    putWorkHeading("outline-selected-target", selectedLines);
    put("outline-review-recommendation", view?.review_recommendation ? "전체 평가 권유: " + view.review_recommendation : "");
    const activeRefs = (view?.history_refs || []).filter(ref => ref.work_key === "todo:" + activeTodo?.id);
    const failedFirstTurn = activeTodo && (view.auto_guide_retry_todo_id === activeTodo.id ||
      s.failedTodoStarts.has(activeTodo.id) || activeRefs.length && !activeRefs.some(ref => ref.plot_accepted));
    const inlineFirstGuide = activeTodo && retryRequests(s).some(retry => retry.todo_id === activeTodo.id &&
      ["start-todo", "auto-guide"].includes(retry.operation));
    controls["retry-start-todo"].hidden = !failedFirstTurn || inlineFirstGuide || waiting || recovering || view?.work_paused;
    controls["retry-start-todo"].disabled = reviewing || recovering;
    element("outline-work-paused").hidden = !view?.work_paused;
    const recordedGuidance = s.turns.some(turn => turn.response) || s.localTurns.some(turn => turn.response);
    put("outline-dialogue-warning", s.historyState === "partial" ?
      "이전 대화의 일부를 확인할 수 없습니다. 확인된 대화는 계속 볼 수 있습니다." :
      s.historyUnavailable ? "이전 대화를 불러올 수 없습니다." : "");
    const guidance = s.guidance;
    const responseId = guidance?.response_record_id;
    const shownInDialogue = responseId && s.turns.some(turn => turn.id === responseId && turn.response);
    const shownLive = s.liveResponses.has(guidance?.response_id);
    const reviewGuidance = Boolean(guidance && s.reviewGuidance &&
      JSON.stringify(guidance) === JSON.stringify(s.reviewGuidance)) || Boolean(guidance?.response_record_id && (
      (s.historyPreview ?? s.turns).some(turn => turn.id === guidance.response_record_id && isReviewOutput(turn)) ||
      [...s.liveResponses.values()].some(row => row.record_id === guidance.response_record_id && isReviewOutput(row)) ||
      (view?.item_review?.results || []).some(row => row.id === guidance.response_record_id) ||
      (s.appliedReview?.results || []).some(row => row.record_id === guidance.response_record_id)));
    const showGuidance = !reviewGuidance && !shownLive && !shownInDialogue &&
      (view?.discussion_restored || !recordedGuidance || s.historyUnavailable);
    put("outline-message", !showGuidance ? "" : view?.discussion_restored && guidance ?
      "이전 논의 이어가기: " + guidance.message : guidance?.message);
    put("outline-question", showGuidance ? guidance?.question : "");
    const guidanceMetadata = element("outline-response-metadata");
    guidanceMetadata.hidden = !showGuidance || !guidance?.response_metadata || !(guidance.message || guidance.question);
    guidanceMetadata.replaceChildren(...(guidanceMetadata.hidden ? [] :
      [responseMetadataFooter(guidance.response_metadata)]));
    put("outline-edit-label", currentProposal ? "수정 제안" : s.lastProposalState ||
      (proposal && (hasLocal(s) || proposal.basis_sha256 !== view?.draft_sha256) ? "오래된 제안 (초안 변경됨)" : "이전 제안"));
    put("outline-edit-target", proposal?.section ?
      "대상: " + sectionName(s, proposal.section) + (proposal.preset && !view?.preset ? ", 유형: " + presetLabels[proposal.preset] : "") : "");
    const matchingPreset = !proposal?.preset || view?.preset === proposal.preset ||
      (!view?.preset && chooser.value === proposal.preset);
    put("outline-edit-reason", proposal ? proposal.message + (currentProposal && !matchingPreset ?
      " 이 제안을 적용하려면 " + presetLabels[proposal.preset] + " 유형을 선택하세요." : "") : "");
    const retainedProposal = retained.find(item => item.edit.id === proposal?.id);
    put("outline-edit-record-warning", retainedProposal && !retainedProposal.history_record_id ? "대화 기록 연결 정보 없음" : "");
    put("outline-edit-before", proposal?.original);
    element("outline-edit-original").hidden = !proposal?.original;
    put("outline-edit-after", proposal?.replacement);
    proposalCard.hidden = !proposal || recovering || (!currentProposal && retained.some(item => item.edit.id === proposal.id));
    proposalCard.dataset.outlineProposalId = proposal?.id || "";
    proposalCard.toggleAttribute("data-previous", !currentProposal);
    for (const action of ["apply-edit", "discuss-edit", "reject-edit"]) {
      controls[action].hidden = recovering || (action === "discuss-edit" ? !proposal : !currentProposal);
      controls[action].disabled = locked || Boolean(s.pending || s.opinion) || recovering ||
        (action === "apply-edit" && !matchingPreset);
    }
    drawTranscript(s);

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

    const opinion = s.opinion;
    const hasReply = Boolean(reply.value.trim());
    const canSendOpinion = opinionAvailable(s);
    const editRequest = s.requestEdit && opened && !opinion;
    const autoReview = interruptibleReview(s);
    const sending = s.action === "submit-reply" || writerBusy(s);
    const canSend = !locked && !restoring && !sending && (!s.pending || (!opinion && !editRequest && autoReview));
    const completed = s.heldCompletionWorkKey && s.heldCompletionWorkKey === protectedReplyWork(s);
    const blockedInput = sending || (waiting && !autoReview && !completed);
    reply.disabled = !view || recovering || restoring || (blockedInput && !s.composingReply);
    reply.parentElement.hidden = false;
    reply.readOnly = Boolean((opinion || editRequest) && reviewing);
    const replyState = s.writerSubmission?.state === "waiting" && sending ?
      "이전 검토 종료를 확인한 뒤 원래 작업으로 보냅니다." :
      sending ? "원래 작업으로 메시지를 보내는 중입니다." :
        completed ? "현재 작업 완료 · 작성 중인 메시지를 보내거나 비울 때까지 다음 작업 이동을 보류합니다." :
          autoReview ? "변경 효과 검토 중입니다. 메시지를 보내면 진행 중인 검토를 중단합니다." :
            s.pending ? "현재 요청이 끝나면 메시지를 보낼 수 있습니다." : "";
    put("outline-reply-state", replyState);
    put("outline-reply-shortcuts", restoring ? "대화 복원 후 입력할 수 있습니다." : "Enter 줄바꿈");
    reply.setAttribute("aria-describedby", restoring ?
      "outline-history-label outline-reply-shortcuts" : "outline-reply-shortcuts outline-reply-state");
    reply.placeholder = opinion ? "의견을 자유롭게 작성하세요 (선택)" : view?.blank && !view.answers.length ?
      "아이디어를 한 줄로 작성하세요" : "메시지를 입력하세요";
    put("outline-reply-label", opinion ? "내 의견 (선택)" : editRequest ? "내 수정 요청" : "내 메시지");
    element("outline-opinion-context").hidden = !opinion || recovering || waiting;
    put("outline-opinion-target", opinion && (opinion.mode === "reject" ? "거절 의견" : "추가 논의") +
      (opinion.edit.section ? ": " + sectionName(s, opinion.edit.section) : ": 작성안"));
    put("outline-opinion-quote", opinion?.edit.replacement);
    put("outline-opinion-error", opinion && (!canSendOpinion ? "선택한 작성안의 상태가 바뀌었습니다. 의견을 복사한 뒤 다시 선택하세요." :
      opinion.error || ""));
    controls.guide.hidden = editRequest || recovering;
    controls.guide.disabled = !canSend || recovering || !hasReply || draftComposition(s) || s.composingReply ||
      Boolean(opinion && !canSendOpinion);
    controls.propose.hidden = !editRequest || recovering || waiting;
    controls.propose.disabled = reviewing || recovering || !hasReply;
    controls["omit-opinion"].hidden = !opinion || hasReply || waiting || recovering;
    controls["omit-opinion"].disabled = reviewing || recovering || !canSendOpinion;
    controls["omit-opinion"].textContent = opinion?.mode === "reject" ? "이유 없이 거절" : "의견 없이 전송";
    controls["cancel-opinion"].hidden = !opinion || waiting || recovering;
    controls["cancel-opinion"].disabled = Boolean(s.action);
    controls["toggle-answers"].hidden = !opened || !view?.answers?.length || recovering || Boolean(opinion);
    controls["toggle-answers"].disabled = reviewing || recovering;
    const reviewDisabled = reviewing || recovering || writerBusy(s) || draftComposition(s) || Boolean(s.composingReply);
    renderItemReview(s, reviewDisabled);
    renderReview(s, reviewDisabled);
    controls["toggle-answers"].setAttribute("aria-expanded", String(s.showAnswers));
    element("outline-answer-picker").hidden = !opened || !s.showAnswers || !view?.answers?.length || recovering || Boolean(opinion);
    controls.add.disabled = reviewing || recovering || !s.selected.size;
    for (const check of answers.querySelectorAll("input")) check.disabled = reviewing || recovering;

    const viewDisabled = !view || recovering;
    for (const action of ["working-context", "original", "more-original"]) controls[action].disabled = viewDisabled;
    for (const action of ["reevaluate", "more-reevaluate", "confirm-completion", "more-confirm-completion"]) {
      controls[action].disabled = locked || recovering || restoring || Boolean(s.queuedReview);
    }
    for (const action of ["finish-work", "more-finish-work"]) {
      controls[action].hidden = Boolean(view?.work_paused);
      controls[action].disabled = locked || recovering || !view;
    }
    for (const action of ["resume-work", "more-resume-work"]) {
      controls[action].hidden = !view?.work_paused;
      controls[action].disabled = locked || recovering || restoring || Boolean(s.pending);
    }
    controls["cancel-queued-review"].hidden = !s.queuedReview;
    controls["cancel-queued-review"].disabled = Boolean(s.action) || recovering;
    controls["choose-preset"].disabled = locked || recovering || (!view?.can_preview && view?.blank);
    controls["request-edit"].disabled = reviewing || recovering || !opened || Boolean(opinion);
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
    const showCreativeProgress = waiting && !activeReviewKind(s) && !sending;
    composerPending.hidden = !showCreativeProgress;
    if (showCreativeProgress) {
      composerPending.dataset.state = s.accepted ? "waiting" : "sending";
      element("outline-composer-label").textContent = "플롯 및 구성 설계: " + taskLabel(s);
      element("outline-composer-time").textContent = progressTime(s);
      element("outline-composer-reason").textContent = (evaluation ? "평가가 끝나면 플롯 설계에 질문하세요." :
        "이 요청이 끝나면 다음 메시지를 보내세요.") + observation;
      composerPending.querySelector(".waiting-track").hidden = Boolean(showOverlay && !intro && !documentPanel.hidden &&
        (!compact.matches || s.pane === "draft"));
    }
    controls.guide.textContent = opinion?.mode === "reject" ? "거절 확인" : autoReview ? "검토 중단 후 전송" : "전송";
    renderWaitingSummary(element("outline-composer-summary"), showCreativeProgress ? s.progress?.reasoning_summary : "");
    if (!waiting && !s.action && s.focusReplyAfterTurn) {
      const handoff = s.focusReplyAfterTurn;
      const canReturnFocus = dialog.open &&
        [document.body, dialog, composerPending].includes(document.activeElement);
      if (handoff === true) {
        s.focusReplyAfterTurn = false;
        if (canReturnFocus && s.pane === "guide" && s.area === "conversation") reply.focus();
      } else if (!canReturnFocus || recovering || s.referencePicker || s.area !== "conversation" || (compact.matches && s.pane !== "guide")) {
        s.focusReplyAfterTurn = false;
      } else if (!reply.disabled && reply.getClientRects().length) {
        s.focusReplyAfterTurn = false;
        if (reply.value === handoff.value) reply.setSelectionRange(...handoff.selection);
        reply.focus({ preventScroll: true });
      }
    }
    const authStatus = s.authentication?.status;
    const authPending = s.pending && ["required", "signing_in", "code_required"].includes(authStatus);
    const enteringCode = authPending && authStatus === "code_required";
    element("outline-authentication-actions").hidden = !authPending;
    controls["sign-in"].hidden = authStatus !== "required";
    controls["sign-in"].disabled = Boolean(s.action);
    authCode.hidden = !enteringCode;
    authCode.disabled = Boolean(s.action);
    if (!enteringCode) authCode.value = "";
    controls["sign-in-code"].hidden = !enteringCode;
    controls["sign-in-code"].disabled = Boolean(s.action) || !authCode.value.trim();
    controls["cancel-sign-in"].disabled = Boolean(s.action);
    const authNotice = authStatus === "required" ? "AGY를 사용하려면 Google 로그인이 필요합니다." :
      authStatus === "code_required" ? "Google에서 발급된 인증 코드를 입력하세요." :
      authStatus === "signing_in" ? "Google 로그인을 확인하고 있습니다." :
      authStatus === "authenticated" ? "Google 로그인이 완료되었습니다. 원래 요청을 재개했습니다." : "";
    const info = s.error || (waiting ? authNotice :
      [authNotice, s.completionNotice || (!reviewGuidance && view?.notice)].filter(Boolean).join("  "));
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
    scheduleReviewMeasure();
    renderContext(s);
    dialog.dispatchEvent(new Event("outline-reply-rendered"));
    if (s.readingArmed && !s.historyDeferred && !s.opening) loadReading(s);
    syncDialogueScroll(s);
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
    const priorExecution = s.plotExecution;
    const priorApplied = s.appliedReview;
    const priorRequest = s.requestId;
    const priorSettlement = s.settledRequestId;
    s.pending = result.pending;
    s.plotExecution = result.plot_execution;
    s.appliedReview = result.applied_review;
    s.writerSubmission = result.writer_submission;
    s.workKey = result.work_key;
    s.heldCompletionWorkKey = result.held_completion_work_key;
    s.authentication = result.authentication;
    s.queuedReview = result.queued_review;
    s.requestId = s.pending ? result.request_id : undefined;
    if (result.settled_request) s.settledRequestId = result.settled_request.request_id;
    s.evaluating = Boolean(result.evaluating || view.evaluating);
    s.progress = s.pending ? result.progress : undefined;
    if (result.history_group_id && s.historyGroup !== result.history_group_id) {
      clearHistoryArm(s);
      clearTimeout(s.historyPoll);
      s.historyGroup = result.history_group_id;
      s.turns = [];
      s.historyPreview = undefined;
      s.localTurns = [];
      s.liveResponses.clear();
      s.supersededHistoryIds.clear();
      s.historyLoadKey = undefined;
      s.historyDeferred = typeof result.history_state === "string";
      s.historyState = result.history_state;
      s.historyUnavailable = false;
      s.missingHistoryRecords.clear();
      s.historyReady = result.history_state === "empty";
      s.historyArmed = false;
      s.historyInteracted = false;
      s.transcriptSignature = undefined;
      clearReadingEvidence(s);
      clearTimeout(s.reading.saveTimer);
      clearTimeout(s.reading.pulseTimer);
      for (const target of [dialogueJump, ...unreadBadges]) target?.classList.remove("outline-unread-pulse");
      s.reading = outlineReadingState();
      clearTimeout(s.reviewReading.sampleTimer);
      s.reviewReading = outlineReadingState();
      s.reviewArrivals = new Set();
      s.reviewDiagnostics = new Map();
      s.reviewGuidance = undefined;
      s.dialogueScroll = dialogueScrollState();
    }
    if (s.historyDeferred && !s.historyArmed && !conflict(s) && result.history_state === "empty") {
      s.historyState = "empty";
      s.historyReady = true;
    }
    if (view.history_refs) {
      const activeIds = historyRecordIds(view);
      s.turns = s.turns.filter(turn => activeIds.has(turn.id));
      if (old && [...historyRecordIds(old)].some(id => !activeIds.has(id))) {
        s.localTurns = s.localTurns.filter(turn => turn === s.currentTurn);
        s.liveResponses.clear();
      }
    }
    const settled = result.settled_request;
    const execution = settled?.plot_execution ||
      (settled?.request_id && settled.request_id === priorExecution?.request_id ? priorExecution : null);
    const settledKind = execution?.review_kind || (settled?.operation === "review-items" ? "item-review" :
      settled?.operation === "review-applied-edit" ? "applied-review" :
        reviewActions.has(settled?.operation) ? "full-review" : null);
    const freshSettlement = settled?.request_id && settled.request_id !== priorSettlement;
    if (freshSettlement && settledKind && settled.error && !settled.superseded) {
      s.reviewDiagnostics.set(settled.request_id, { ...settled, kind: settledKind, record_id: execution?.record_id });
    }
    const liveExecution = Boolean(priorRequest || result.request_id || freshSettlement);
    if (old && !restoringHistory(s) && liveExecution) {
      const oldItemIds = new Set((old.item_review?.results || []).map(row => row.id));
      const doneAppliedIds = new Set((priorApplied?.results || []).filter(row => ["complete", "partial"].includes(row.status))
        .map(row => row.id));
      for (const row of view.item_review?.results || [])
        if (!oldItemIds.has(row.id)) s.reviewArrivals.add("item:" + row.id);
      for (const row of s.appliedReview?.results || [])
        if (!doneAppliedIds.has(row.id) && ["complete", "partial"].includes(row.status))
          s.reviewArrivals.add("applied:" + row.id);
    }
    for (const response of settled?.responses || []) {
      if (!response.response_id || !response.response || !response.response_metadata ||
          s.liveResponses.has(response.response_id)) continue;
      s.liveResponses.set(response.response_id, { ...response, request_id: settled.request_id });
      if (response.review_kind === "full-review" && response.review)
        s.reviewArrivals.add("full:" + (response.record_id || response.response_id));
    }
    const writer = s.writerSubmission, writerDraft = s.writerDraft;
    if (writer && writerDraft && writer.submission_id === writerDraft.id) {
      if (writer.request_id && !writerDraft.started && ["sending", "sent", "failed"].includes(writer.state)) {
        writerDraft.started = true;
        beginTurn(s, "guide", { answer: writerDraft.answer }, { keepReply: true, previousView: old });
        if (s.currentTurn) s.currentTurn.id = writer.request_id;
      }
      if (writer.state === "sent") {
        if (writerDraft.targetSerial === s.targetSerial) {
          s.requestedSection = undefined;
          s.caretRequested = false;
        }
        if (!s.composingReply && reply.value === writerDraft.answer) {
          reply.value = "";
          s.replyWorkKey = null;
        }
      }
      if (writer.state === "failed" && writer.error) s.error = writer.error;
      if (["sent", "failed"].includes(writer.state)) s.writerDraft = undefined;
    }
    const turnTargetSerial = s.currentTurn?.targetSerial ?? s.targetSerial;
    finishTurn(s, result, old);
    s.accepted = result.accepted === true;
    if (result.error && !settledKind) s.error = result.error;
    const guidanceChanged = JSON.stringify(old?.guidance) !== JSON.stringify(view.guidance);
    if (view.guidance && freshSettlement && settledKind && guidanceChanged &&
        !(settled.responses || []).some(response => !isReviewOutput(response) &&
          response.response_id === view.guidance.response_id)) {
      s.reviewGuidance = view.guidance;
      if (!view.guidance.response_metadata && !settled.error && !settled.superseded &&
          view.guidance.message && !s.reviewDiagnostics.has(settled.request_id)) {
        s.reviewDiagnostics.set(settled.request_id, { ...settled, kind: settledKind,
          record_id: execution?.record_id, error: view.guidance.message });
      }
    }
    s.guidance = view.guidance;
    if (result.completion_checked) s.completionNotice = "현재 평가 결과: " + (writingLabels[view.status] || "평가 필요") +
      (view.actual_required_unmet ? ", 필수 내용 미충족" : "");
    if (view.proposed_edit) {
      if (s.lastProposal?.id !== view.proposed_edit.id) s.lastProposalState = "";
      s.lastProposal = view.proposed_edit;
      s.lastProposalState = "";
    }
    if (!old || old.preset !== view.preset || old.preset_suggestion?.preset !== view.preset_suggestion?.preset) {
      chooser.value = view.preset || view.preset_suggestion?.preset || "novel";
    }
    const visible = visibleTodos(s);
    const selected = visible.find(todo => todo.id === s.selectedTodoId);
    const active = view.work_paused ? null : visible.find(todo => todo.id === view.current_todo_id);
    const workChanged = old?.work_paused !== view.work_paused || old?.current_section !== view.current_section ||
      (active && old?.current_todo_id !== active.id);
    const followWork = workChanged && (s.todoSelectionSerial ?? -1) <= turnTargetSerial;
    const pausedSelection = selected?.id === s.directTarget?.todoId ? selected : null;
    const nextSelection = (view.work_paused ? pausedSelection : followWork ? active : selected ?? active)?.id;
    if (nextSelection !== s.selectedTodoId) {
      s.selectedTodoId = nextSelection;
      s.reasonOpen = false;
      decisionReason.value = "";
    }
    const todoSignature = JSON.stringify(view.todos);
    if (s.todoSignature !== todoSignature && s.expandedTodoEvidence.size) reconcileTodoEvidence(s, view.todos);
    s.todoSignature = todoSignature;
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
        label.append(check, answer.text + (answer.applied ? " (추가됨)" : ""));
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
    const result = await call("view", viewArguments(s));
    if (!live(s) || !snapshot(s, result)) return false;
    settleRequest(s, prior);
    if (!s.dirty && !s.edit && !protectedDraft(s) && s.view.preview_open) await loadDraft(s);
    if (live(s)) render(s);
    return live(s);
  }

  function schedulePoll(s) {
    clearTimeout(s.poll);
    if (live(s) && (s.pending || writerBusy(s))) s.poll = setTimeout(() => observe(s), 250);
  }

  async function observe(s) {
    if (!live(s) || (!s.pending && !writerBusy(s))) return;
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

  function startInitialEvaluation(s) {
    if (!live(s) || conflict(s) || restoringHistory(s) || !s.view.needs_initial_evaluation ||
        s.initialEvaluationStarted || draftComposition(s) || s.composingReply || hasLocal(s) || s.action || s.pending) return;
    s.initialEvaluationStarted = true;
    s.initialEvaluationActive = true;
    return perform("reevaluate");
  }

  async function opened(s) {
    if (!live(s)) return;
    const originalPane = s.pane, originalReader = s.reader;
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
        if (s.pane === originalPane && s.reader === originalReader) {
          s.reader = "draft";
          s.pane = s.view.blank && !s.view.preview_open ? (s.area === "review" ? "review" : "guide") : "draft";
        }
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
    if (dialog.open && s.pane === "guide" && !reply.disabled) reply.focus();
    else if (dialog.open && s.pane === "draft") focusDraft(s);
    s.readingArmed = true;
    if (s.historyDeferred) armDialogueAfterDraft(s);
    else {
      loadReading(s);
      await startInitialEvaluation(s);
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
    if (!proposalCurrent(s, identity)) throw new Error("초안을 여는 동안 내용이 변경되었습니다. 플롯 설계에 새 제안을 요청하세요.");
    const result = await call("apply-edit", { ...qualified(s), proposal_id: identity, review_items: true });
    if (!live(s)) return;
    if (result.pending === "review-items" || result.pending === "follow-up") {
      s.feedbackProposalId = identity;
      beginTurn(s, result.pending, {});
    }
    if (!snapshot(s, result)) return;
    s.lastProposalState = "적용된 제안";
    await loadDraft(s);
    render(s);
  }

  function reportClosed(s, result) {
    retainHistory(s, result);
    retainPersistence(s, result);
    if (s.historyWarning) reportHistoryWarning?.(s.historyWarning);
    const warning = [s.reviewWarning, s.recoveryWarning].filter(Boolean).join(" ");
    if (warning) report(warning);
  }

  async function perform(action, args = {}, options = {}) {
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
    if (!s?.view) return;
    const retrying = action === "retry-request" ? retryRequest(s, args.retry_id) : null;
    if (action === "retry-request" && !retrying) return;
    const chosenTodo = args.todo_id ? s.view.todos.find(todo => todo.id === args.todo_id) : null;
    const replacingGuide = action === "start-todo" && canReplaceAutomaticGuide(s, chosenTodo);
    const finishingGuide = action === "finish-work" && s.pending === "auto-guide";
    const automaticRequestId = (replacingGuide || finishingGuide) ? s.requestId : undefined;
    const reservationStop = ["cancel-applied-review", "cancel-queued-review"].includes(action);
    if (s.opening || s.action || s.loadingDraft ||
        (protectedDraft(s) && action !== "interrupt" && !reservationStop) ||
        (providerAction(s, action) && s.pending && !replacingGuide) ||
        (restoringHistory(s) && historyCommand(s, action))) return;
    const interruptId = action === "interrupt" ? s.requestId : undefined;
    if (action === "interrupt" && !interruptId) return;
    if (conflict(s) && !["resolve-recovery", "close"].includes(action)) return;
    if (draftComposition(s) || s.composingReply) {
      s.error = "계속하기 전에 작성을 마치세요.";
      render(s);
      return;
    }
    if (options.opinion && (s.opinion !== options.opinion || !opinionAvailable(s))) return;
    const record = action === "edit-structured" ? s.record : null;
    const originalPane = s.pane, originalArea = s.area;
    const focused = document.activeElement;
    if (retrying && (focused === reply || focused?.dataset?.outlineRetryId === retrying.id)) {
      s.focusReplyAfterTurn = {
        retryId: retrying.id, value: reply.value,
        selection: [reply.selectionStart, reply.selectionEnd, reply.selectionDirection]
      };
    }
    s.action = action;
    if (action === "review-items") s.itemReviewMode = args.mode;
    s.error = "";
    s.completionNotice = undefined;
    if (action === "follow-up") s.feedbackProposalId = args.proposal_id;
    if (!replacingGuide && !retrying) beginTurn(s, action, args, options);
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
      } else if (!["discard", "cancel-queued-review", "cancel-applied-review"].includes(action)) await flushDraft(s);
      if (!live(s)) return;
      if (["apply", "close", "discard", "resolve-recovery"].includes(action)) {
        rememberGuidePosition(s, guideGeometry());
        // Enqueue the latest presentation checkpoint before the bridge
        // closes this group. The desktop owns the actual asynchronous write.
        persistReading(s);
      }
      // An ordinary Plot turn can advance review state while an action is
      // being selected. Refresh before using its expected state revision.
      if (s.pending && action !== "cancel-queued-review" &&
          (action !== "finish-work" || finishingGuide)) await refresh(s);
      if (options.menuExit) {
        const blocked = navigationBlock(s, true);
        if (blocked) throw new Error(blocked);
        const expected = qualified(s);
        const stored = await call("retry-checkpoint", expected);
        if (!live(s)) return;
        if (!snapshot(s, stored) || stored.outline.revision !== expected.revision ||
            stored.outline.state_revision !== expected.state_revision) {
          throw new Error("개요 작업이 변경되었습니다. 확인 후 메뉴에서 다시 선택하세요.");
        }
        const changed = navigationBlock(s, true);
        if (changed) throw new Error(changed);
        if (!Array.isArray(stored.persistence_notices)) throw new Error("개요 작업 보관 결과를 확인할 수 없습니다.");
        const failure = stored.persistence_notices.find(notice => notice.area === "checkpoint");
        if (failure) throw new Error(failure.message);
      }
      if (!live(s) || (finishingGuide && protectedDraft(s)) ||
          (providerAction(s, action) && s.pending && !(replacingGuide && canReplaceAutomaticGuide(s, chosenTodo)))) return;
      if (action === "interrupt") {
        if (!s.pending || s.requestId !== interruptId) return;
        args = { request_id: interruptId };
      }
      if ((finishingGuide && s.view.work_paused) || (replacingGuide && s.view.current_todo_id === chosenTodo.id)) return;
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
      if (options.opinion && (s.opinion !== options.opinion || !opinionAvailable(s))) {
        throw new Error("선택한 작성안의 상태가 변경되었습니다.");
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
          const inspectedTodo = args.answer && s.todoSelectionSerial === s.targetSerial &&
            s.directTarget?.todoId === s.selectedTodoId &&
            s.view.todos.find(todo => todo.id === s.selectedTodoId);
          const focus = args.answer ? inspectedTodo?.scope || local : local || (!s.view.current_section ? draftFocus(s) : null);
          args = { ...args, focus: focus || null };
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
      if (retrying && !retryRequest(s, retrying.id)) return;
      if (retrying) beginTurn(s, action, { todo_id: retrying.todo_id }, { retryOperation: retrying.operation });
      if (replacingGuide && !s.pending) beginTurn(s, action, args, options);
      const prior = s.pending;
      const submitted = qualified(s);
      let result;
      try {
        result = await call(action, { ...submitted, ...args });
      } catch (error) {
        // The bridge sends the stale-revision message without a typed error code.
        if (!automaticRequestId || !staleOutlineErrors.has(error.message)) throw error;
        retainHistory(s, error);
        if (!await refresh(s)) throw error;
        const latest = replacingGuide ? s.view.todos.find(todo => todo.id === chosenTodo.id) : null;
        const alreadyHandled = finishingGuide ? s.view.work_paused : s.view.current_todo_id === chosenTodo.id;
        if (alreadyHandled) {
          if (replacingGuide && s.currentTurn?.operation === action && s.currentTurn.todoId === chosenTodo.id &&
              !s.currentTurn.id) {
            s.localTurns = s.localTurns.filter(turn => turn !== s.currentTurn);
            s.currentTurn = undefined;
          }
          return;
        }
        const sameGuide = s.pending ? s.pending === "auto-guide" && s.requestId === automaticRequestId :
          s.settledRequestId === automaticRequestId;
        if (!sameGuide || protectedDraft(s) || conflict(s) || s.view.revision !== submitted.revision ||
            s.view.state_revision === submitted.state_revision || draftComposition(s) || s.composingReply ||
            (replacingGuide && (s.targetSerial !== targetSerial || !latest?.actions?.includes("start") ||
                JSON.stringify(latest) !== JSON.stringify(chosenTodo)))) throw error;
        if (replacingGuide && !s.pending && !s.currentTurn) beginTurn(s, action, args, options);
        s.error = "";
        result = await call(action, { ...qualified(s), ...args });
      }
      if (!live(s)) return;
      if (action === "close" || action === "discard" || result.closed) {
        close(s, true);
        reportClosed(s, result);
        return true;
      } else if (action === "apply") {
        close(s, false);
        replaceEditorBuffer(s.entry, result.buffer);
        reportClosed(s, result);
      } else {
        if (options.opinion && result.outline) {
          closeOpinion(s);
          s.focusReplyAfterTurn = true;
        }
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
        if (action === "reject-edit") s.lastProposalState = "거절된 제안";
        if (action === "decide-todo") {
          s.reasonOpen = false;
          decisionReason.value = "";
        }
        if (action === "start-todo") {
          const followSelection = s.pane === originalPane && s.area === originalArea;
          s.focusReplyAfterTurn = followSelection;
          if (s.targetSerial === targetSerial) {
            s.requestedSection = undefined;
            s.caretRequested = false;
          }
          if (s.view.structured) s.pendingFocus = s.pending ? chosenTodo?.scope : undefined;
          if (followSelection) select("guide");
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
        else if (options.opinion && s.opinion === options.opinion) s.opinion.error = error.message;
        else s.error = error.message;
        if (s.currentTurn && !s.pending) {
          const turn = s.currentTurn;
          turn.state = "failed";
          turn.error = error.message;
          if (turn.error) queueDialogueResult(s, turn);
          if (turn.operation === "start-todo" && turn.todoId) s.failedTodoStarts.add(turn.todoId);
          if (!turn.opinion && turn.text && !reply.value) reply.value = turn.text;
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
    if (pane !== "guide" && s.focusReplyAfterTurn?.retryId) s.focusReplyAfterTurn = false;
    rememberReviewPosition(s);
    syncDialogueScroll(s);
    s.pane = pane;
    if (pane === "guide" || pane === "review") s.area = pane === "guide" ? "conversation" : "review";
    if (pane === "review") s.reviewReading.intent = "review";
    if (pane === "draft" || pane === "context") s.reader = pane;
    if (pane === "todo" && !compact.matches) s.todosOpen = true;
    render(s);
    if (!dialog.open) return;
    if (pane === "guide") (reply.disabled ? guideScroll : reply).focus({ preventScroll: true });
    else if (pane === "review") reviewScroll.focus({ preventScroll: true });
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
    clearReviewMeasure();
    closeReferencePicker(s, false);
    clearReadingEvidence(s);
    clearTimeout(s.reading.saveTimer);
    clearTimeout(s.reading.pulseTimer);
    clearTimeout(s.reviewReading.sampleTimer);
    for (const target of [dialogueJump, ...unreadBadges]) target?.classList.remove("outline-unread-pulse");
    current = undefined;
    dialogueJump.hidden = true;
    structuredEditor.reset();
    renderWaitingSummary(element("editor-outline-pending-summary"), "");
    renderWaitingSummary(element("outline-evaluation-summary"), "");
    renderWaitingSummary(element("outline-composer-summary"), "");
    clearTimeout(s.editTimer);
    clearTimeout(s.poll);
    clearTimeout(s.historyPoll);
    clearHistoryArm(s);
    historyLoader.hidden = true;
    if (dialog.open) {
      moveToolbar(false);
      dialog.close();
    }
    wasProtected = false;
    updateControls?.();
    if (restore) s.restore?.();
  }

  function suspend(s) {
    if (!dialog.open) return;
    rememberReviewPosition(s);
    persistReading(s);
    clearReadingEvidence(s);
    clearReviewMeasure();
    historyLoader.hidden = true;
    moveToolbar(false);
    dialog.close();
    s.restore?.();
    updateControls?.();
  }

  async function open(entry, restore) {
    if (current) {
      if (current.entry.session !== entry.session || current.entry.path !== entry.path) return;
      current.restore = restore;
      if (!dialog.open) {
        dialog.showModal();
        moveToolbar(true);
      }
      render(current);
      return;
    }
    const s = current = {
      entry, restore, pane: "guide", area: "conversation", reader: "draft", selected: new Set(),
      todosOpen: true, sectionsExpanded: false, expandedSectionGroups: new Set(),
      raw: "", readSerial: 0, scopeLabels: new Map(), targetSerial: 0, turns: [], localTurns: [], liveResponses: new Map(),
      supersededHistoryIds: new Set(), missingHistoryRecords: new Set(),
      dialogueScroll: dialogueScrollState(), reading: outlineReadingState(), reviewReading: outlineReadingState(),
      reviewArrivals: new Set(), reviewDiagnostics: new Map(),
      ideaHistoryOpen: new Set(), failedTodoStarts: new Set(), expandedReviewItems: new Set(), expandedTodoEvidence: new Map(),
      editorNodes: new Map(), fieldEdits: new Map()
    };
    reply.value = draft.value = original.value = decisionReason.value = "";
    originalSource.value = "original";
    answers.replaceChildren();
    dialog.showModal();
    moveToolbar(true);
    render(s);
    try {
      const result = await call("start", {
        path: entry.path, buffer: entry.buffer, item_review: true, auto_continue: true, defer_history: true, separate_review: true
      });
      if (!live(s)) return;
      snapshot(s, result);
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
    if (s.opinion && !s.action) { closeOpinion(s, true); return; }
    if (s.more) { showMore(s, false); return; }
    if (s.confirmDiscard) { s.confirmDiscard = false; render(s); controls.more.focus(); return; }
    if (pendingProvider(s)) suspend(s);
    else if (conflict(s)) perform("resolve-recovery", { choice: "cancel" });
    else perform("close");
  }

  // A first evaluation may protect the draft. Leave it for a later opening
  // once the author has started using the editable workspace.
  for (const event of ["pointerdown", "click", "keydown", "wheel", "input"]) {
    dialog.addEventListener(event, () => {
      if (current && restoringHistory(current)) current.historyInteracted = true;
    }, { capture: true, passive: true });
  }

  referenceOpen.addEventListener("pointerdown", () => { if (current) current.referenceFocus = document.activeElement; });
  referenceOpen.addEventListener("click", openReferencePicker);
  referenceBack.addEventListener("click", () => { if (current?.referencePicker) backFromReferencePicker(current); });
  referenceUse.addEventListener("click", applyReferenceChoices);
  views.forEach(control => control.addEventListener("click", () => select(control.dataset.outlineView)));
  function chooseArea(area) {
    const s = current;
    if (!s?.view || s.referencePicker || conflict(s) || draftComposition(s)) return;
    rememberReviewPosition(s);
    syncDialogueScroll(s);
    s.area = area;
    s.pane = area === "review" ? "review" : "guide";
    if (area === "review") s.reviewReading.intent = "review";
    render(s);
    if (area === "review") restoreReviewPosition(s);
  }
  for (const [area, tab] of Object.entries(areaTabs)) {
    tab.addEventListener("click", () => chooseArea(area));
    tab.addEventListener("keydown", event => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      event.stopPropagation();
      const next = event.key === "Home" ? "conversation" : event.key === "End" ? "review" :
        area === "conversation" ? "review" : "conversation";
      chooseArea(next);
      areaTabs[next].focus({ preventScroll: true });
    });
  }
  for (const direction of ["prev", "next", "jump"]) {
    element("outline-review-" + direction).addEventListener("click", () => {
      if (current) selectReviewResult(current, direction === "jump" ? "unread" : direction);
    });
  }
  reviewScroll.addEventListener("wheel", () => {
    if (current) current.reviewReading.selected = null;
  }, { passive: true });
  reviewScroll.addEventListener("scroll", () => {
    const s = current;
    if (!s || !reviewGeometry()) return;
    s.reviewReading.intent = "review";
    rememberReviewPosition(s);
    updateReviewReading(s);
    scheduleReadingSave(s);
  }, { passive: true });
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
  guideScroll.addEventListener("scroll", () => {
    const s = current;
    const view = s && guideGeometry();
    if (!view) return;
    // A clamp from content or viewport layout is not an author scroll.
    if (!sameGuideLayout(view, s.dialogueScroll.viewport)) syncDialogueScroll(s);
    else if (trackDialogueScroll(s, view)) activateReading(s, false);
    updateReading(s, guideGeometry());
  }, { passive: true });
  const observeDialogueLayout = new ResizeObserver(() => {
    if (current) syncDialogueScroll(current);
  });
  observeDialogueLayout.observe(guideScroll);
  observeDialogueLayout.observe(dialogue);
  dialogueJump.addEventListener("click", () => { if (current) selectMessage(current, "unread"); });
  for (const [action, control] of Object.entries(messageControls)) {
    control?.addEventListener("click", () => { if (current) selectMessage(current, action); });
  }
  dialoguePane.addEventListener("pointerenter", () => { if (current) activateReading(current, false); });
  function noteReadingContext(event) {
    const s = current;
    if (!s) return;
    if (dialoguePane.contains(event.target) || messageNav?.contains(event.target) || event.target === dialogueJump) {
      if (!s.referencePicker) activateReading(s, false);
    } else {
      const guideTab = event.target.closest?.("[data-outline-view=guide]");
      if (guideTab) return;
      if (!event.isTrusted && event.type === "focusin" && event.target === dialog) return;
      s.reading.intent = "outside";
      s.reading.directWait = false;
      clearReadingEvidence(s);
    }
  }
  for (const type of ["pointerdown", "focusin", "input", "wheel"]) {
    dialog.addEventListener(type, noteReadingContext, { passive: true });
  }
  for (const type of ["blur", "focus"]) {
    window.addEventListener(type, () => {
      if (!current) return;
      if (type === "blur") clearReadingEvidence(current);
      else scheduleReadingSample(current);
    });
  }
  dialog.addEventListener("outline-layout-will-change", () => {
    if (current) rememberGuidePosition(current, guideGeometry());
  });
  dialog.addEventListener("outline-layout-change", event => {
    if (!current) return;
    if (current.reading.intent === "outside" && dialog.hasAttribute("data-dialogue-focus")) {
      activateReading(current, false);
    }
    syncDialogueScroll(current);
    if (event.detail?.persist) scheduleReadingSave(current);
  });
  sectionList.addEventListener("scroll", () => {
    // Keep intentional browsing away from the focused row intact. A scroll
    // caused by a new viewport size must not replace the previous geometry.
    if (!sectionViewportChanged()) rememberSectionViewport();
  }, { passive: true });
  const observeReviewSize = new ResizeObserver(scheduleReviewMeasure);
  for (const item of [workingArea, sectionToggle, sectionList, sectionDetail]) observeReviewSize.observe(item);
  document.fonts.ready.then(scheduleReviewMeasure);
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
    const visible = visibleTodos(s);
    if (!visible.some(todo => todo.id === s.selectedTodoId)) {
      const active = s.view?.work_paused ? null : visible.find(todo => todo.id === s.view?.current_todo_id);
      selectTodo(s, active?.id);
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

  document.addEventListener("focusin", event => {
    const handoff = current?.focusReplyAfterTurn;
    if (handoff?.retryId && ![reply, dialog, composerPending].includes(event.target) &&
        event.target.dataset?.outlineRetryId !== handoff.retryId) current.focusReplyAfterTurn = false;
  });
  reply.addEventListener("compositionstart", () => {
    if (!current) return;
    current.composingReply = true;
    rememberReplyWork(current);
  });
  reply.addEventListener("compositionend", () => {
    if (!current) return;
    current.composingReply = false;
    rememberReplyWork(current);
    render(current);
  });
  reply.addEventListener("input", () => {
    if (!current) return;
    rememberReplyWork(current);
    render(current);
  });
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

  controls.guide.addEventListener("click", () => submitReply());
  controls.propose.addEventListener("click", () => submitReply());
  controls["omit-opinion"].addEventListener("click", () => submitReply(true));
  controls["cancel-opinion"].addEventListener("click", () => { if (current) closeOpinion(current, true); });
  controls["start-applied-review"].addEventListener("click", () => {
    const state = current?.appliedReview?.active;
    if (state?.can_start && !controls["start-applied-review"].disabled)
      perform("start-applied-review", { review_id: state.id });
  });
  controls["cancel-applied-review"].addEventListener("click", () => {
    const state = current?.appliedReview?.active;
    if (state) perform("cancel-applied-review", { review_id: state.id });
  });
  controls["review-full-outline"].addEventListener("click", () => perform("reevaluate"));
  controls["review-current-items"].addEventListener("click", () => perform("review-items", { mode: "current" }));
  controls["review-changed-items"].addEventListener("click", () => perform("review-items", { mode: "changed" }));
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
  controls["apply-edit"].addEventListener("click", () => {
    if (current?.view?.proposed_edit) perform("apply-edit", { proposal_id: current.view.proposed_edit.id });
  });
  controls["reject-edit"].addEventListener("click", () => {
    if (current?.view?.proposed_edit) openOpinion(current, "reject", current.view.proposed_edit.id, controls["reject-edit"]);
  });
  controls["discuss-edit"].addEventListener("click", () => {
    const proposal = current?.view?.proposed_edit || current?.lastProposal;
    if (proposal) openOpinion(current, "discuss", proposal.id, controls["discuss-edit"]);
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
  controls["working-context"].addEventListener("click", () => select(current?.reader === "context" ? "draft" : "context"));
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
  controls["retry-start-todo"].addEventListener("click", () => {
    const s = current;
    const id = s?.view?.current_todo_id;
    if (id) perform(s.view.auto_guide_retry_todo_id === id ? "retry-auto-guide" : "start-todo", { todo_id: id });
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
    if (!s || restoringHistory(s)) return;
    if (s.pane === "draft" && !s.requestedSection) trackCaret(s);
    showMore(s, false);
    s.requestEdit = true;
    select("guide");
  });
  async function submitAuthentication(action, expected, args = {}) {
    const s = current;
    if (!s?.requestId || s.action || s.authentication?.status !== expected) return;
    s.action = action;
    s.error = "";
    render(s);
    try {
      const result = await call(action, { ...qualified(s), request_id: s.requestId, ...args });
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
  }
  controls["sign-in"].addEventListener("click", () => submitAuthentication("sign-in", "required"));
  controls["sign-in-code"].addEventListener("click", () => {
    const code = authCode.value.trim();
    if (!code) return;
    authCode.value = "";
    submitAuthentication("sign-in-code", "code_required", { code });
  });
  authCode.addEventListener("input", () => { controls["sign-in-code"].disabled = !authCode.value.trim(); });
  authCode.addEventListener("keydown", event => {
    if (event.key === "Enter") {
      event.preventDefault();
      event.stopPropagation();
      controls["sign-in-code"].click();
    }
  });
  controls["cancel-sign-in"].addEventListener("click", () => perform("interrupt"));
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
  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    if (current?.opinion && !current.action && !current.composingReply) closeOpinion(current, true);
    else if (!current?.opinion) normalClose();
  });
  dialog.addEventListener("keydown", event => {
    const s = current;
    if (!s?.view || event.defaultPrevented) return;
    const unmodified = !event.metaKey && !event.ctrlKey && !event.altKey && !event.shiftKey;
    if (unmodified && menuOpen() && ["F2", "F8", "F9"].includes(event.key)) {
      event.preventDefault();
      return;
    }
    if (event.key === "F5" && unmodified) { event.preventDefault(); return; }
    if (event.isComposing || event.keyCode === 229 || draftComposition(s) || s.composingReply ||
        event.repeat || event.altKey || event.ctrlKey || event.shiftKey) return;
    if (event.key === "Enter" && event.metaKey && event.target === reply && document.activeElement === reply) {
      event.preventDefault();
      submitReply();
      return;
    }
    if (event.metaKey) return;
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
      F6: () => compact.matches ? select("todo") : controls["toggle-todo"].click(),
      F8: () => controls.more.click(), F9: () => controls.apply.click(),
      Escape: () => { if (s.opinion) { if (!s.action) closeOpinion(s, true); } else normalClose(); }
    };
    const action = actions[event.key];
    if (!action) return;
    event.preventDefault();
    action();
  });
  compact.addEventListener("change", () => {
    if (!current) return;
    if (["guide", "review"].includes(current.pane))
      current.pane = current.area === "review" ? "review" : "guide";
    render(current);
  });
  document.addEventListener("visibilitychange", () => {
    const s = current;
    if (s) {
      if (document.visibilityState === "hidden") clearReadingEvidence(s);
      else scheduleReadingSample(s);
    }
    if (s && (s.historyFrame !== undefined || s.historyArmTimer !== undefined)) {
      clearHistoryArm(s);
      armDialogueAfterDraft(s);
    }
  });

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
  function composing() {
    return Boolean(current && (draftComposition(current) || current.composingReply));
  }

  function navigationBlock(s, closing = false) {
    if (!s?.view || s.opening || (s.action && !closing) || s.loadingDraft || s.pending || protectedDraft(s)) {
      return "개요 작업이 끝난 뒤 이동할 수 있습니다.";
    }
    if (composing()) return "입력 조합을 마친 뒤 이동하세요.";
    if (conflict(s) || s.referencePicker || s.record || s.opinion || s.confirmDiscard ||
        s.reasonOpen || s.more || dialog.querySelector(".outline-editor-record-menu:not([hidden])")) {
      return "현재 개요 작업의 선택이나 결정을 마친 뒤 이동하세요.";
    }
    if (reply.value.trim()) return "작성 중인 메시지를 보내거나 입력을 비운 뒤 이동하세요.";
    return "";
  }

  async function leaveForMenu() {
    const s = current;
    const blocked = navigationBlock(s);
    if (!s || !dialog.open) return false;
    if (blocked) {
      s.error = blocked;
      render(s);
      return false;
    }
    return await perform("close", {}, { menuExit: true }) === true;
  }

  return { open, showing: () => dialog.open, composing,
    navigationBlock: () => navigationBlock(current), leaveForMenu,
    protects: path => Boolean(current && current.entry.path === path && protectedDraft(current)),
    reset: () => { if (current) close(current, false); } };
}
