"use strict";

function installOutlineDialogueLayout() {
  const find = id => document.getElementById(id);
  const dialog = find("outline-help");
  const layout = dialog.querySelector(".outline-layout");
  const guide = find("outline-plot-panel");
  const todo = find("outline-todo-panel");
  const divider = find("outline-dialogue-divider");
  const focus = find("outline-dialogue-focus");
  const reply = find("outline-reply");
  const replyField = reply.closest(".outline-reply-field");
  const replyToggle = find("outline-reply-toggle");
  const opinion = find("outline-opinion-context");
  const replyTools = dialog.querySelector(".outline-composer-tools");
  const compact = window.matchMedia("(max-width: 900px)");
  const initialWidth = 343;
  const minimumWidth = 292;
  const minimumDraft = 300;
  const maximumWidth = 760;
  let preferredWidth = initialWidth;
  let drag = null;
  let replyWidth = 0;
  let lastReplyValue = null;
  let lastReplyDisabled = false;
  let composing = false;
  let keepingToolsOpen = false;

  function layoutChange(change, persist = false) {
    dialog.dispatchEvent(new CustomEvent("outline-layout-will-change"));
    change();
    dialog.dispatchEvent(new CustomEvent("outline-layout-change", { detail: { persist } }));
  }

  function widthRange() {
    const available = layout.clientWidth - (todo.offsetWidth || 0) - minimumDraft;
    return Math.max(minimumWidth, Math.min(maximumWidth, available));
  }

  function visibleWidth() {
    return Math.max(minimumWidth, Math.min(widthRange(), preferredWidth));
  }

  function applyWidth() {
    const width = visibleWidth();
    dialog.style.setProperty("--outline-guide-width", width + "px");
    divider.setAttribute("aria-valuemin", minimumWidth);
    divider.setAttribute("aria-valuemax", widthRange());
    divider.setAttribute("aria-valuenow", width);
  }

  function setWidth(requested, persist) {
    if (!Number.isFinite(requested)) return;
    preferredWidth = Math.max(minimumWidth, Math.min(maximumWidth, Math.round(requested)));
    dialog.dataset.dialogueWidth = String(preferredWidth);
    layoutChange(applyWidth, persist);
  }

  divider.addEventListener("pointerdown", event => {
    if (event.button !== 0 || compact.matches || !event.isPrimary) return;
    event.preventDefault();
    divider.focus({ preventScroll: true });
    divider.setPointerCapture(event.pointerId);
    drag = { pointer: event.pointerId, x: event.clientX, width: guide.offsetWidth };
    dialog.dataset.dialogueResizing = "";
  });
  divider.addEventListener("pointermove", event => {
    if (drag?.pointer !== event.pointerId) return;
    const width = drag.width + drag.x - event.clientX;
    setWidth(Math.min(widthRange(), width), false);
  });
  function finishDrag(event) {
    if (drag?.pointer !== event.pointerId) return;
    drag = null;
    delete dialog.dataset.dialogueResizing;
    dialog.dispatchEvent(new CustomEvent("outline-layout-change", { detail: { persist: true } }));
  }
  divider.addEventListener("lostpointercapture", finishDrag);
  divider.addEventListener("pointercancel", finishDrag);
  divider.addEventListener("keydown", event => {
    const step = event.shiftKey ? 40 : 16;
    const widths = {
      ArrowLeft: visibleWidth() + step, ArrowRight: visibleWidth() - step,
      Home: minimumWidth, End: widthRange()
    };
    if (!Object.hasOwn(widths, event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    setWidth(Math.min(widthRange(), widths[event.key]), true);
  });

  function focusDialogue(on) {
    const changed = dialog.hasAttribute("data-dialogue-focus") !== on;
    if (!changed) return;
    layoutChange(() => {
      dialog.toggleAttribute("data-dialogue-focus", on);
      focus.textContent = on ? "축소" : "집중 모드";
      focus.setAttribute("aria-pressed", String(on));
      applyWidth();
    });
  }
  focus.addEventListener("click", () => focusDialogue(!dialog.hasAttribute("data-dialogue-focus")));

  function refreshReply({ fromInput = false } = {}) {
    if (!dialog.open || !replyField.offsetWidth) return;
    const hasText = reply.value.length > 0;
    const priorCollapsed = dialog.hasAttribute("data-reply-collapsed");
    const inOpinion = !opinion.hidden;
    const collapsed = priorCollapsed && hasText && !inOpinion;
    const idle = !hasText && !inOpinion && !keepingToolsOpen &&
      document.activeElement !== reply && !replyTools.contains(document.activeElement);
    const wasIdle = dialog.hasAttribute("data-reply-idle");
    if (!fromInput && priorCollapsed === collapsed && wasIdle === idle &&
        replyWidth === replyField.offsetWidth && lastReplyValue === reply.value && lastReplyDisabled === reply.disabled) return;
    layoutChange(() => {
      dialog.toggleAttribute("data-reply-idle", idle);
      dialog.toggleAttribute("data-reply-collapsed", collapsed);
      replyToggle.hidden = !hasText || inOpinion || reply.disabled;
      replyToggle.textContent = collapsed ? "답변 펼치기" : "접기";
      replyToggle.setAttribute("aria-expanded", String(!collapsed));
      if (!collapsed) {
        reply.style.height = "auto";
        const limit = Math.max(38, Math.min(160, dialog.clientHeight * .24));
        reply.style.height = Math.min(limit, Math.max(38, reply.scrollHeight + 2)) + "px";
      }
      replyWidth = replyField.offsetWidth;
      lastReplyValue = reply.value;
      lastReplyDisabled = reply.disabled;
    });
  }

  replyToggle.addEventListener("click", () => {
    if (composing || opinion.hidden === false || reply.disabled) return;
    const open = dialog.hasAttribute("data-reply-collapsed");
    layoutChange(() => {
      dialog.toggleAttribute("data-reply-collapsed", !open);
      replyToggle.textContent = open ? "접기" : "답변 펼치기";
      replyToggle.setAttribute("aria-expanded", String(open));
      if (open) reply.focus({ preventScroll: true });
    });
    if (open) refreshReply({ fromInput: true });
  });
  reply.addEventListener("input", () => {
    if (!composing) refreshReply({ fromInput: true });
  });
  reply.addEventListener("compositionstart", () => { composing = true; });
  reply.addEventListener("compositionend", () => {
    composing = false;
    refreshReply({ fromInput: true });
  });
  dialog.addEventListener("focusin", event => {
    if (event.target === reply || replyTools.contains(event.target)) keepingToolsOpen = true;
    else if (!dialog.hasAttribute("data-reference-picker")) keepingToolsOpen = false;
    if (!composing) refreshReply();
  });
  dialog.addEventListener("outline-reply-rendered", () => {
    if (!composing) refreshReply();
  });
  dialog.addEventListener("outline-reading-restored", event => {
    const width = event.detail?.width;
    if (Number.isFinite(width)) setWidth(width, false);
  });
  dialog.addEventListener("close", () => {
    focusDialogue(false);
    preferredWidth = initialWidth;
    delete dialog.dataset.dialogueWidth;
    delete dialog.dataset.replyCollapsed;
    delete dialog.dataset.replyIdle;
    lastReplyValue = null;
    keepingToolsOpen = false;
    drag = null;
    composing = false;
    applyWidth();
  });
  const observeLayout = new MutationObserver(() => {
    if (!dialog.open) return;
    if (dialog.dataset.recovery === "conflict" || dialog.hasAttribute("data-intro") ||
        (compact.matches && dialog.dataset.pane !== "guide")) focusDialogue(false);
    applyWidth();
    if (!composing) refreshReply();
  });
  observeLayout.observe(dialog, { attributes: true, attributeFilter: [
    "open", "data-todos", "data-recovery", "data-reference-picker", "data-intro", "data-pane"
  ] });
  const observeWidth = new ResizeObserver(() => {
    if (!dialog.open || compact.matches) return;
    const oldWidth = Number(divider.getAttribute("aria-valuenow"));
    if (oldWidth !== visibleWidth()) layoutChange(applyWidth);
    if (!composing) refreshReply();
  });
  observeWidth.observe(layout);
  observeWidth.observe(guide);
}

installOutlineDialogueLayout();
