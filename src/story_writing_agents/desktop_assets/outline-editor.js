"use strict";

// Presentation of the canonical draft. Outline Help owns all requests, leases,
// unsent values and work selection. This component keeps native DOM focus.
function createOutlineEditor({ element, button, onInput, onComposition, onFocus, onSelect, onRaw,
  onRecord, onCancelRecord, onRecordComposition, onRelated, onPrimary, onToggleRelated, onRetry, onDiscardInput }) {
  const frame = element("outline-structured-editor");
  const rows = element("outline-editor-rows");
  const scroll = element("outline-structured-scroll");
  const title = element("outline-structured-title");
  const banner = element("outline-scope-banner");
  const primaryJump = element("outline-primary-jump");
  const relatedToggle = element("outline-related-toggle");
  const relatedTargets = element("outline-related-targets");
  const unsent = element("outline-editor-unsent");
  const recordDialog = element("outline-record-dialog");
  const node = (tag, text, className) => {
    const control = document.createElement(tag);
    if (className) control.className = className;
    if (text) control.textContent = text;
    return control;
  };
  const setText = (control, text) => { if (control.textContent !== text) control.textContent = text; };
  const controls = new Map();
  const optionalControls = new Map();
  const unsentActions = new Map();
  const existing = new Map();
  const children = new Map();
  const collapsed = new Set();
  const optionalOpen = new Set();
  const revealed = new Set();
  let ordered = [];
  let projection;
  let model;
  let menu;
  let recordForm;
  let relatedSignature;
  let unsentSignature;
  let fieldSerial = 0;

  const fieldDisplayLabels = {
    "experience/r:observation:": "경험 또는 관찰",
    "emotion/r:emotion:": "감정 또는 인식",
    "reflection/f:connection": "경험 또는 관찰과의 연결",
    "counterarguments/r:counterargument:": "반론 또는 한계"
  };
  const displayLabel = item => item && (fieldDisplayLabels[item.key] || item.label);

  function parentKeys(key) {
    const ancestors = [];
    let parent = existing.get(key)?.parent;
    while (parent && parent !== "overall" && !ancestors.includes(parent)) {
      ancestors.push(parent);
      parent = existing.get(parent)?.parent;
    }
    return ancestors;
  }

  function path(key) {
    if (key === "overall") return "전체 개요";
    const item = existing.get(key);
    return item ? [...parentKeys(key).reverse().map(parent => displayLabel(existing.get(parent))), displayLabel(item)]
      .filter(Boolean).join(" › ") : "";
  }

  function contains(key, target) { return key === target || parentKeys(key).includes(target); }

  function syncProjection(next) {
    projection = next;
    existing.clear();
    children.clear();
    const nodes = next.nodes;
    for (const item of nodes) {
      existing.set(item.key, item);
      if (!children.has(item.parent)) children.set(item.parent, []);
      children.get(item.parent).push(item);
    }
    for (const keys of [collapsed, optionalOpen, revealed]) {
      for (const key of keys) if (!existing.has(key)) keys.delete(key);
    }
    for (const [key, control] of controls) {
      if (!existing.has(key)) {
        control.row.remove();
        controls.delete(key);
      }
    }
    for (const [key, control] of optionalControls) {
      if (!existing.has(key)) {
        control.remove();
        optionalControls.delete(key);
      }
    }
    if (!existing.has(menu)) menu = undefined;
    // Source-bearing rows already arrive in source order. Add missing fields
    // beside their actual parents without moving any unclassified source.
    ordered = [];
    for (const root of children.get("overall") || []) {
      ordered.push(root);
      if (root.kind !== "section") continue;
      const descendants = nodes.filter(item => item.key !== root.key && contains(item.key, root.key));
      const placed = descendants.filter(item => item.present);
      for (const item of descendants) {
        if (item.present) continue;
        const index = placed.findLastIndex(candidate => contains(candidate.key, item.parent));
        placed.splice(index + 1, 0, item);
      }
      ordered.push(...placed);
    }
  }

  function fieldState(item) { return model.states.get(item.key); }

  function needed(item) {
    const state = fieldState(item);
    return item.required || (item.need === "conditional" && state?.actual_required_unmet) ||
      (item.local_need === "required" && state?.local_incomplete);
  }

  function written(item) { return (item.value || "").length > 0 || model.pending.has(item.key); }

  function fieldHidden(item) {
    return !written(item) && !needed(item) && !optionalOpen.has(item.parent) && !revealed.has(item.key) &&
      document.activeElement !== controls.get(item.key)?.input;
  }

  function optionalGroup(item) {
    return item && ["group", "fixed_group"].includes(item.kind) && item.need === "optional" && !item.present && !needed(item) &&
      !(children.get(item.key) || []).some(child => written(child) || needed(child));
  }

  function groupHidden(item) {
    return optionalGroup(item) && !optionalOpen.has(item.parent) && !revealed.has(item.key);
  }

  function visible(item) {
    return !parentKeys(item.key).some(key => collapsed.has(key) || groupHidden(existing.get(key))) &&
      (item.kind === "field" ? !fieldHidden(item) : !groupHidden(item));
  }

  function measureField(input, measure) {
    // The hidden text supplies intrinsic block height even when WebKit
    // suspends animation frames for an occluded window. The sentinel keeps
    // an intentionally empty final paragraph in the layout.
    setText(measure, input.value + "\u200b");
  }

  function createField(item, row) {
    const label = node("label", displayLabel(item), "outline-editor-field-label");
    const value = node("div", "", "outline-editor-value");
    const marker = node("span", "", "outline-editor-marker");
    const input = node("textarea", "", "outline-editor-input");
    const stack = node("div", "", "outline-editor-input-stack");
    const measure = node("div", "", "outline-editor-input-measure");
    measure.setAttribute("aria-hidden", "true");
    stack.append(measure, input);
    input.dataset.outlineFieldKey = item.key;
    input.spellcheck = false;
    input.rows = 1;
    input.id = `outline-editor-field-${++fieldSerial}`;
    label.htmlFor = input.id;
    value.append(marker, stack);
    // aria-label includes the full parent path while the visible label stays
    // in its own column. Browser editing, selection and IME remain native.
    input.addEventListener("pointerdown", () => onSelect(item.key));
    input.addEventListener("focus", () => onFocus(item.key));
    input.addEventListener("blur", () => queueMicrotask(() => onFocus(document.activeElement?.dataset.outlineFieldKey)));
    input.addEventListener("compositionstart", () => onComposition(item.key, true, input.value));
    input.addEventListener("compositionend", () => {
      measureField(input, measure);
      onComposition(item.key, false, input.value);
    });
    input.addEventListener("input", event => {
      measureField(input, measure);
      onInput(item.key, input.value, event.isComposing);
    });
    row.append(label, value);
    return { row, input, marker, label, measure };
  }

  function recordButton(text, action, click, className = "quiet") {
    const control = button(text, click, className);
    control.dataset.outlineRecordAction = action;
    return control;
  }

  function createHeading(item, row) {
    const headingTag = item.kind === "section" ? "h5" : item.kind === "record" ? "h6" : "strong";
    const heading = node(headingTag, displayLabel(item));
    const marker = node("span", "", "outline-editor-marker");
    const actions = node("div", "", "outline-editor-heading-actions");
    const toggle = button("접기", () => {
      if (collapsed.has(item.key)) collapsed.delete(item.key);
      else {
        if (contains(document.activeElement?.closest("[data-outline-editor-key]")?.dataset.outlineEditorKey, item.key)) {
          toggle.focus({ preventScroll: true });
        }
        collapsed.add(item.key);
      }
      render(model);
    }, "quiet");
    toggle.dataset.outlineEditorToggle = item.key;
    actions.append(toggle);
    let add, manage, recordMenu;
    if (item.kind === "group") {
      add = recordButton(displayLabel(item) + " 추가", "add", () => onRecord("add-record", item.key));
      actions.append(add);
    }
    if (item.kind === "record") {
      manage = recordButton("관리", "manage", () => { menu = menu === item.key ? undefined : item.key; render(model); });
      const menuItems = [
        ["구분 제목 변경", "rename", () => onRecord("rename-record", item.key)],
        ["위로 이동", "move-up", () => onRecord("move-record", item.key, "up")],
        ["아래로 이동", "move-down", () => onRecord("move-record", item.key, "down")],
        ["삭제", "delete", () => onRecord("delete-record", item.key)]
      ];
      recordMenu = node("div", "", "outline-editor-record-menu");
      for (const [text, action, click] of menuItems) recordMenu.append(recordButton(text, action, () => { menu = undefined; click(); }));
      actions.append(manage, recordMenu);
    }
    const text = node("div", "", "outline-editor-heading-text");
    text.append(heading, marker);
    row.append(text, actions);
    return { row, heading, marker, toggle, add, manage, recordMenu };
  }

  function rowFor(item) {
    if (controls.has(item.key)) return controls.get(item.key);
    const row = node("div", "", "outline-editor-node");
    row.dataset.outlineEditorKey = item.key;
    row.dataset.outlineEditorKind = item.kind;
    row.tabIndex = -1;
    let refs;
    if (item.kind === "field") refs = createField(item, row);
    else if (item.kind === "unclassified") {
      const raw = node("pre", item.value, "outline-editor-raw-source");
      const edit = button("Markdown에서 편집", () => onRaw(item.key), "quiet");
      row.append(node("strong", "미분류 원문"), raw, edit);
      refs = { row, raw, edit };
    } else refs = createHeading(item, row);
    controls.set(item.key, refs);
    return refs;
  }

  function markerFor(item, primary) {
    const status = fieldState(item);
    const primaryLabel = primary ? model.primary.kind === "work" ? "진행 중 작업" : "선택한 위치" : "";
    return [primaryLabel, model.relatedFocus === item.key && "관련 위치", model.focus === item.key && "입력 초점",
      status?.deferred && "보류", status?.optional_action === "reopen" && "의도적 생략",
      item.kind === "field" && !written(item) && needed(item) && "필수, 미작성"].filter(Boolean).join(", ");
  }

  function updateRow(item, refs) {
    const { row, marker, input, heading, toggle, add, manage, recordMenu } = refs;
    const primary = model.primary?.key === item.key;
    row.hidden = !visible(item);
    row.style.setProperty("--outline-editor-depth", Math.max(0, parentKeys(item.key).length - 1));
    row.toggleAttribute("data-outline-primary", primary);
    row.toggleAttribute("data-outline-edit-focus", model.focus === item.key);
    row.toggleAttribute("data-outline-related-focus", model.relatedFocus === item.key);
    row.toggleAttribute("data-outline-contains-primary", !primary && collapsed.has(item.key) &&
      Boolean(model.primary && contains(model.primary.key, item.key)));
    if (marker) {
      const text = markerFor(item, primary) || (row.hasAttribute("data-outline-contains-primary") ? "펼쳐서 작업 위치 보기" : "");
      setText(marker, text);
      marker.hidden = !text;
      const state = fieldState(item);
      marker.toggleAttribute("data-outline-warning", !primary && (state?.deferred || state?.optional_action === "reopen" ||
        item.kind === "field" && !written(item) && needed(item)));
    }
    if (input) {
      const value = model.pending.get(item.key)?.value ?? item.value ?? "";
      if (!model.composing && input.value !== value) {
        const selection = [input.selectionStart, input.selectionEnd, input.selectionDirection];
        input.value = value;
        if (input === document.activeElement) input.setSelectionRange(...selection);
      }
      measureField(input, refs.measure);
      input.setAttribute("aria-label", path(item.key));
      input.readOnly = model.readOnly;
      input.placeholder = `${displayLabel(item)} 입력…`;
      row.toggleAttribute("data-outline-blank", !written(item));
      setText(refs.label, displayLabel(item));
    } else if (heading) {
      const records = (children.get(item.key) || []).filter(child => child.kind === "record");
      setText(heading, item.kind === "group" ? `${displayLabel(item)} (${records.length}개)` : displayLabel(item));
      const open = !collapsed.has(item.key);
      const hasChildren = Boolean(children.get(item.key)?.length);
      toggle.hidden = !hasChildren;
      toggle.setAttribute("aria-expanded", String(open));
      toggle.setAttribute("aria-label", `${displayLabel(item)} ${open ? "접기" : "펼치기"}`);
      setText(toggle, open ? "접기" : "펼치기");
      if (add) add.disabled = model.readOnly;
      if (manage) {
        manage.disabled = model.readOnly;
        manage.setAttribute("aria-expanded", String(menu === item.key));
        recordMenu.hidden = menu !== item.key;
        const siblings = (children.get(item.parent) || []).filter(child => child.kind === "record");
        const index = siblings.findIndex(child => child.key === item.key);
        for (const control of recordMenu.children) {
          const operation = control.dataset.outlineRecordAction;
          control.hidden = operation === "move-up" && index === 0 || operation === "move-down" && index === siblings.length - 1;
          control.disabled = model.readOnly;
        }
      }
    } else if (refs.raw) {
      setText(refs.raw, item.value);
      refs.edit.disabled = model.localActionsLocked;
    }
  }

  function optionalButton(parent, count) {
    if (!optionalControls.has(parent)) {
      const toggle = button("", () => {
        if (optionalOpen.has(parent)) {
          if (document.activeElement?.dataset.outlineFieldKey) toggle.focus({ preventScroll: true });
          optionalOpen.delete(parent);
        } else optionalOpen.add(parent);
        render(model);
      }, "quiet outline-editor-optional");
      toggle.dataset.outlineOptionalToggle = parent;
      optionalControls.set(parent, toggle);
    }
    const toggle = optionalControls.get(parent);
    const open = optionalOpen.has(parent);
    toggle.setAttribute("aria-expanded", String(open));
    setText(toggle, `${open ? "▾" : "▸"} 선택 빈칸 ${count}개${open ? " 접기" : ""}`);
    toggle.hidden = !count || collapsed.has(parent) || groupHidden(existing.get(parent)) ||
      parentKeys(parent).some(key => collapsed.has(key) || groupHidden(existing.get(key)));
    return toggle;
  }

  function closeRecordForm() {
    if (recordDialog.open) recordDialog.close();
    recordDialog.replaceChildren();
    recordForm = undefined;
  }

  function focusRecord() {
    (recordForm?.input || recordForm?.cancel)?.focus({ preventScroll: true });
  }

  function renderRecordForm(intent) {
    if (!intent) {
      if (recordForm) closeRecordForm();
      return;
    }
    if (recordForm?.intent !== intent) {
      const form = node("form", "", "outline-editor-record-form");
      form.id = "outline-record-form";
      const label = displayLabel(existing.get(intent.key)) || intent.label;
      const name = { "add-record": `${label} 추가`, "rename-record": "구분 제목 변경", "delete-record": "기록 삭제" }[intent.kind];
      const heading = node("h2", name);
      heading.id = "outline-record-heading";
      const description = node("p", {
        "add-record": "이 임시 초안에서 기록을 구별할 제목을 입력하세요.",
        "rename-record": "같은 기록으로 이어가는지 확인합니다. 실제 이름은 이름 필드에 보존됩니다.",
        "delete-record": `이 임시 초안에서 ‘${intent.oldTitle}’ 기록과 아래 내용을 삭제합니다.`
      }[intent.kind], "outline-editor-record-description");
      description.id = "outline-record-description";
      form.append(heading, description);
      let input;
      if (intent.kind === "delete-record") {
        if (intent.contents) form.append(node("pre", intent.contents));
      } else {
        if (intent.oldTitle) {
          const old = node("div", "", "outline-editor-record-old");
          old.append(node("span", "이전 구분 제목"), node("strong", intent.oldTitle));
          form.append(old);
        }
        const label = node("label", "새 구분 제목");
        input = node("input");
        input.id = "outline-record-title";
        input.value = intent.title;
        input.placeholder = "구분 제목 입력";
        input.addEventListener("input", () => { intent.title = input.value; });
        input.addEventListener("compositionstart", () => {
          intent.composing = true;
          onRecordComposition(true);
        });
        input.addEventListener("compositionend", () => {
          intent.title = input.value;
          intent.composing = false;
          onRecordComposition(false);
        });
        label.append(input);
        form.append(label);
        if (intent.kind === "rename-record") form.append(node("p",
          "같은 기록의 유효한 작업과 결정은 이어집니다. 이전 근거, 승인 및 제안은 당시 이력에 남습니다.",
          "outline-editor-record-note"));
      }
      const error = node("p", "", "outline-warning");
      error.setAttribute("role", "status");
      const actions = node("div", "", "outline-editor-record-actions");
      const confirm = node("button", intent.kind === "rename-record" ? "같은 기록으로 변경" : intent.kind === "delete-record" ? "삭제" : "추가", "primary");
      confirm.type = "submit";
      confirm.id = "outline-record-confirm";
      const cancel = button("취소", onCancelRecord);
      cancel.id = "outline-record-cancel";
      actions.append(cancel, confirm);
      form.append(error, actions);
      form.addEventListener("submit", event => {
        event.preventDefault();
        if (!model.readOnly && !intent.composing) onRecord(intent.kind, intent.key, undefined, true);
      });
      recordForm = { intent, input, error, confirm, cancel };
      recordDialog.replaceChildren(form);
      if (!recordDialog.open) recordDialog.showModal();
      recordDialog.scrollTop = 0;
      focusRecord();
    }
    recordForm.confirm.disabled = model.readOnly;
    recordForm.cancel.disabled = model.readOnly;
    if (recordForm.input) recordForm.input.readOnly = model.readOnly;
    setText(recordForm.error, intent.error || "");
    recordForm.error.hidden = !intent.error;
    if (!model.readOnly && !recordDialog.contains(document.activeElement)) focusRecord();
  }

  function renderRows() {
    const desired = [];
    const tails = new Map();
    for (const item of ordered) for (const parent of parentKeys(item.key)) tails.set(parent, item.key);
    const ending = new Map();
    for (const [parent, tail] of tails) {
      const count = (children.get(parent) || []).filter(item => optionalGroup(item) ||
        (item.kind === "field" && !written(item) && !needed(item))).length;
      const control = optionalButton(parent, count);
      if (!ending.has(tail)) ending.set(tail, []);
      ending.get(tail).push(control);
    }
    const previousFocus = document.activeElement;
    for (const item of ordered) {
      const refs = rowFor(item);
      updateRow(item, refs);
      desired.push(refs.row);
      desired.push(...(ending.get(item.key) || []));
    }
    for (const [index, row] of desired.entries()) {
      if (rows.children[index] !== row) rows.insertBefore(row, rows.children[index] || null);
    }
    while (rows.children.length > desired.length) rows.lastElementChild.remove();
    if (previousFocus?.isConnected && rows.contains(previousFocus) && !previousFocus.closest("[hidden]") &&
        previousFocus !== document.activeElement && !model.readOnly && !model.composing) previousFocus.focus({ preventScroll: true });
  }

  function renderBanner() {
    const primary = model.primary;
    banner.hidden = !primary;
    title.toggleAttribute("data-outline-primary", primary?.key === "overall");
    if (!primary) {
      delete banner.dataset.outlinePrimaryKey;
      delete banner.dataset.outlinePrimaryKind;
      return;
    }
    banner.dataset.outlinePrimaryKey = primary.key;
    banner.dataset.outlinePrimaryKind = primary.kind;
    const label = { work: "진행 중 작업", selection: "선택한 위치", evaluation: "평가 범위" }[primary.kind];
    setText(element("outline-primary-scope"), `${label}: ${path(primary.key)}`);
    primaryJump.textContent = primary.kind === "work" ? "작업 위치로 이동" : "위치로 이동";
    primaryJump.disabled = model.navigationLocked;
    relatedToggle.hidden = !model.related.length;
    relatedToggle.setAttribute("aria-expanded", String(model.relatedOpen && model.related.length > 0));
    setText(relatedToggle, model.relatedOpen ? `관련 항목 ${model.related.length}개 숨기기` : `관련 항목 ${model.related.length}개`);
    relatedTargets.hidden = !model.relatedOpen || !model.related.length;
    const signature = JSON.stringify([model.related.map(key => [key, path(key)]), model.relatedFocus]);
    if (signature !== relatedSignature) {
      relatedSignature = signature;
      const focused = document.activeElement?.dataset.outlineRelatedKey;
      relatedTargets.replaceChildren(...model.related.map(key => {
        const control = button(path(key), () => onRelated(key));
        const arrow = node("span", " ↗");
        arrow.setAttribute("aria-hidden", "true");
        control.append(arrow);
        control.dataset.outlineRelatedKey = key;
        control.setAttribute("aria-pressed", String(key === model.relatedFocus));
        return control;
      }));
      if (!relatedTargets.hidden && focused) [...relatedTargets.children].find(control => control.dataset.outlineRelatedKey === focused)?.focus({ preventScroll: true });
    }
    for (const control of relatedTargets.children) control.disabled = model.navigationLocked;
  }

  function renderUnsent() {
    const entries = [...model.pending].filter(([, entry]) => entry.error);
    const signature = JSON.stringify(entries.map(([key, entry]) => [key, entry, path(key), existing.has(key)]));
    unsent.hidden = !entries.length;
    if (signature !== unsentSignature) {
      unsentSignature = signature;
      unsentActions.clear();
      unsent.replaceChildren(...entries.map(([key, entry]) => {
        const item = node("div", "", "outline-editor-unsent-item");
        item.append(node("strong", `미반영 입력: ${path(key) || entry.label}`), node("p", entry.error));
        if (!existing.has(key) || entry.stale) {
          const text = node("textarea");
          text.value = entry.value;
          text.rows = 2;
          text.readOnly = true;
          text.setAttribute("aria-label", "복사할 미반영 입력");
          item.append(text);
        }
        const actions = node("div", "", "outline-actions");
        const retry = button("다시 시도", () => onRetry(key));
        retry.dataset.outlineRetryField = key;
        const discard = button("이 입력 버리기", () => onDiscardInput(key), "quiet");
        unsentActions.set(key, { retry, discard });
        actions.append(retry, discard);
        item.append(actions);
        return item;
      }));
    }
    for (const [key, entry] of entries) {
      const { retry, discard } = unsentActions.get(key);
      retry.disabled = model.localActionsLocked || entry.stale || !existing.has(key);
      discard.disabled = model.localActionsLocked;
    }
  }

  function render(next) {
    model = next;
    frame.hidden = !model.visible;
    if (!model.visible) {
      if (recordForm) closeRecordForm();
      return;
    }
    if (model.projection !== projection && !model.composing) syncProjection(model.projection);
    if (!projection) return;
    setText(element("outline-structured-preset"), model.preset ? `기본 조합: ${model.preset}` : "");
    if (!model.composing) renderRows();
    renderRecordForm(model.record);
    renderBanner();
    renderUnsent();
  }

  function focus(key) {
    if (frame.hidden || !frame.getClientRects().length) return;
    const target = controls.get(key)?.input || title;
    if (!target.closest("[hidden]")) target.focus({ preventScroll: true });
  }

  function jump(key, focusTarget = false) {
    if (!model || frame.hidden || !frame.getClientRects().length || model.navigationLocked) return false;
    const item = existing.get(key);
    if (!item && key !== "overall") return false;
    for (const parent of parentKeys(key)) { collapsed.delete(parent); revealed.add(parent); }
    if (item) revealed.add(key);
    render(model);
    const target = key === "overall" ? title : controls.get(key)?.row;
    if (!target) return false;
    const viewport = scroll.getBoundingClientRect();
    const extent = target.getBoundingClientRect();
    if (key === "overall") scroll.scrollTop = 0;
    else if (extent.top < viewport.top || extent.top >= viewport.bottom) scroll.scrollTop += extent.top - viewport.top;
    else if (extent.height <= viewport.height && extent.bottom > viewport.bottom) scroll.scrollTop += extent.bottom - viewport.bottom;
    if (focusTarget) target.focus({ preventScroll: true });
    return true;
  }

  function reset() {
    rows.replaceChildren();
    closeRecordForm();
    for (const map of [controls, optionalControls, unsentActions, existing, children]) map.clear();
    for (const set of [collapsed, optionalOpen, revealed]) set.clear();
    ordered = [];
    projection = model = menu = recordForm = relatedSignature = unsentSignature = undefined;
    scroll.scrollTop = 0;
  }

  recordDialog.addEventListener("cancel", event => {
    event.preventDefault();
    if (!model?.composing && !model?.readOnly) onCancelRecord();
  });
  primaryJump.addEventListener("click", onPrimary);
  relatedToggle.addEventListener("click", () => {
    if (relatedTargets.contains(document.activeElement)) relatedToggle.focus({ preventScroll: true });
    onToggleRelated();
  });
  return { render, jump, focus, path, reset,
    focusRecordControl: (key, action) => controls.get(key)?.[action === "add-record" ? "add" : "manage"]?.focus({ preventScroll: true }),
    closeMenu: () => {
      if (!menu) return false;
      const manage = controls.get(menu)?.manage;
      menu = undefined;
      render(model);
      manage?.focus({ preventScroll: true });
      return true;
    } };
}
