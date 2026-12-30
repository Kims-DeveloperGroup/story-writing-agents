"use strict";

const coreDocuments = [
  ["전체 개요", "core_documents/global_outline.md"],
  ["부별 개요", "core_documents/part_outlines.md"],
  ["인물 설정", "core_documents/character_sheets.md"],
  ["서사 규칙", "core_documents/narrative_rules.md"]
];

function normalizeLineEndings(text) {
  return text.replace(/\r\n?/g, "\n");
}

function rawOffset(raw, offset) {
  for (let pair = raw.indexOf("\r\n"); pair !== -1 && pair < offset; pair = raw.indexOf("\r\n", pair + 2)) {
    offset++;
  }
  return offset;
}

function changedText(before, after) {
  const shared = Math.min(before.length, after.length);
  let start = 0;
  while (start < shared && before[start] === after[start]) start++;
  let tail = 0;
  while (tail < shared - start && before[before.length - tail - 1] === after[after.length - tail - 1]) tail++;
  return { start, end: before.length - tail, inserted: after.slice(start, after.length - tail) };
}

function spliceRawText(raw, start, end, replacement) {
  const prefix = raw.slice(0, rawOffset(raw, start));
  const suffix = raw.slice(rawOffset(raw, end));
  if (!replacement && prefix.endsWith("\r") && suffix.startsWith("\n")) {
    // Keep the preceding CR and encode the following LF as CRLF without moving the caret.
    return { raw: prefix + "\r" + suffix, caret: normalizeLineEndings(prefix).length };
  }
  if (prefix.endsWith("\r") && replacement.startsWith("\n")) replacement = "\r" + replacement;
  if (replacement.endsWith("\r") && suffix.startsWith("\n")) replacement += "\n";
  const head = prefix + replacement;
  return { raw: head + suffix, caret: normalizeLineEndings(head).length };
}

function replaceRawText(raw, start, end, inserted) {
  const ending = raw.match(/\r\n|\r|\n/)?.[0] || "\n";
  return spliceRawText(raw, start, end, normalizeLineEndings(inserted).replaceAll("\n", ending));
}

function preserveLineEndings(raw, edited) {
  const normalized = normalizeLineEndings(raw);
  if (normalized === edited) return raw;
  const { start, end, inserted } = changedText(normalized, edited);
  return replaceRawText(raw, start, end, inserted).raw;
}

function createDraftEditor(paper, plain, { changed, compositionChanged }) {
  const paragraphLimit = 8192;
  const historyLimit = 128;
  const historyTextLimit = 16 * 1024 * 1024;
  const history = [];
  let position = 0;
  let raw = "";
  let value = "";
  let control = paper || plain;
  let visible = false;
  let selection = [0, 0];
  let beforeInput;
  let composition;
  let compositionTimer;
  let historyTimer;

  const inPaper = node => node && (node === paper || paper?.contains(node));
  const canEdit = field => visible && field === control && !field.readOnly;
  const selectionFor = (anchor, focus) => ({
    start: Math.min(anchor, focus), end: Math.max(anchor, focus),
    direction: anchor > focus ? "backward" : anchor === focus ? "none" : "forward"
  });

  function paperOffset(node, offset) {
    let index = 0;
    if (node === paper) {
      for (const row of paper.childNodes) {
        if (offset-- <= 0) break;
        index += row.textContent.length + 1;
      }
      return index;
    }
    let row = node;
    while (row.parentNode !== paper) row = row.parentNode;
    for (let previous = row.previousSibling; previous; previous = previous.previousSibling) {
      index += previous.textContent.length + 1;
    }
    const prefix = document.createRange();
    prefix.selectNodeContents(row);
    prefix.setEnd(node, offset);
    return index + prefix.toString().length;
  }

  function readSelection(leavingPaper = false) {
    if (control === plain) {
      const { selectionStart: start, selectionEnd: end, selectionDirection: direction } = plain;
      selection = direction === "backward" ? [end, start] : [start, end];
    } else if (leavingPaper || document.activeElement === paper) {
      const current = window.getSelection();
      if (inPaper(current.anchorNode) && inPaper(current.focusNode)) {
        selection = [
          paperOffset(current.anchorNode, current.anchorOffset),
          paperOffset(current.focusNode, current.focusOffset)
        ];
      }
    }
    return selection;
  }

  function paperPoint(offset) {
    let tail = paper;
    for (const row of paper.children) {
      tail = row;
      const length = row.textContent.length;
      if (offset <= length) return [length ? row.firstChild : row, offset];
      offset -= length + 1;
    }
    return tail.textContent.length ? [tail.firstChild, tail.textContent.length] : [tail, 0];
  }

  function applySelection(anchor, focus) {
    selection = [anchor, focus].map(offset => Math.min(Math.max(offset, 0), value.length));
    if (control === plain) {
      const { start, end, direction } = selectionFor(...selection);
      plain.setSelectionRange(start, end, direction);
    } else if (visible && document.activeElement === paper) {
      window.getSelection().setBaseAndExtent(...paperPoint(selection[0]), ...paperPoint(selection[1]));
    }
  }

  function setVisibility(show) {
    visible = show;
    if (paper) paper.hidden = !show || control !== paper;
    plain.hidden = !show || control !== plain;
  }

  function needsPlainText(next) {
    if (!paper) return true;
    let end = -1;
    for (let row = 1; row <= paragraphLimit; row++) {
      end = next.indexOf("\n", end + 1);
      if (end === -1) return false;
    }
    return true;
  }

  function isParagraph(node) {
    if (node?.nodeName !== "DIV" || node.childNodes.length !== 1) return false;
    const child = node.firstChild;
    return child.nodeName === "BR" || (child.nodeType === Node.TEXT_NODE && !child.data.includes("\n"));
  }

  function writeParagraphs(lines) {
    const rows = [...paper.childNodes];
    const matches = (row, line) => isParagraph(row) && row.textContent === line;
    let first = 0;
    while (first < rows.length && first < lines.length && matches(rows[first], lines[first])) first++;
    let oldEnd = rows.length;
    let newEnd = lines.length;
    while (oldEnd > first && newEnd > first && matches(rows[oldEnd - 1], lines[newEnd - 1])) {
      oldEnd--;
      newEnd--;
    }
    if (oldEnd === first && newEnd === first) return;
    const added = document.createDocumentFragment();
    for (let row = first; row < newEnd; row++) {
      const paragraph = document.createElement("div");
      paragraph.append(lines[row] ? document.createTextNode(lines[row]) : document.createElement("br"));
      added.append(paragraph);
    }
    for (let row = first; row < oldEnd; row++) rows[row].remove();
    paper.insertBefore(added, rows[oldEnd] || null);
  }

  function project(targetSelection) {
    const focused = document.activeElement === control;
    control = needsPlainText(value) ? plain : paper;
    if (control === plain) {
      paper?.replaceChildren();
      if (plain.value !== value) plain.value = value;
    } else {
      plain.value = "";
      writeParagraphs(value.split("\n"));
    }
    setVisibility(visible);
    if (focused && visible) control.focus({ preventScroll: true });
    applySelection(...targetSelection);
  }

  function offsetSelection() {
    const [anchor, focus] = readSelection().map(offset => Math.min(offset, value.length));
    return { ...selectionFor(anchor, focus), value };
  }

  function removeOldHistory() {
    let units = history.reduce((size, item) => size + item.removed.length + item.inserted.length, 0);
    while (history.length > 1 && (history.length > historyLimit || units > historyTextLimit)) {
      const oldest = history.shift();
      units -= oldest.removed.length + oldest.inserted.length;
      position--;
    }
  }

  function record(rawNext, before, after, inputType) {
    if (raw === rawNext) return null;
    const range = changedText(raw, rawNext);
    const item = { ...range, removed: raw.slice(range.start, range.end), before, after,
      time: performance.now(), typing: inputType === "insertText" && !range.inserted.includes("\n") &&
        !range.inserted.includes("\r") && range.end === range.start };
    history.splice(position);
    const previous = history.at(-1);
    if (previous?.typing && item.typing && item.time - previous.time < 750 &&
        previous.start + previous.inserted.length === item.start &&
        previous.after[0] === before[0] && previous.after[1] === before[1]) {
      previous.inserted += item.inserted;
      previous.after = after;
      previous.time = item.time;
    } else {
      history.push(item);
      position++;
    }
    removeOldHistory();
    return item;
  }

  function accept(rawNext, before, after, inputType, reconcile = true) {
    const item = record(rawNext, before, after, inputType);
    raw = rawNext;
    value = normalizeLineEndings(raw);
    if (reconcile) project(after);
    else selection = after;
    if (item) changed();
    return item;
  }

  function write(rawNext, start, end = start, direction = "none") {
    if (composition || !canEdit(control)) return null;
    const before = readSelection();
    const after = direction === "backward" ? [end, start] : [start, end];
    return accept(rawNext, before, after, "explicit");
  }

  function historyMove(undo, expected) {
    if (composition || !canEdit(control)) return false;
    const index = undo ? position - 1 : position;
    const item = history[index];
    if (!item || (expected && expected !== item)) return false;
    const [remove, insert, nextSelection] = undo ?
      [item.inserted, item.removed, item.before] : [item.removed, item.inserted, item.after];
    if (raw.slice(item.start, item.start + remove.length) !== remove) return false;
    raw = raw.slice(0, item.start) + insert + raw.slice(item.start + remove.length);
    value = normalizeLineEndings(raw);
    position += undo ? -1 : 1;
    item.typing = false;
    control.focus({ preventScroll: true });
    project(nextSelection);
    changed();
    return true;
  }

  function nativeHistory(undo) {
    if (composition || historyTimer !== undefined) return;
    const priorSelection = selection;
    // WebKit can deliver several history callbacks for one native edit group.
    historyTimer = setTimeout(() => {
      historyTimer = undefined;
      if (!composition && !historyMove(undo)) project(priorSelection);
    });
  }

  function applyPlainEdit(start, end, inserted) {
    const replacement = replaceRawText(raw, start, end, inserted);
    write(replacement.raw, replacement.caret);
  }

  function eventRange(event) {
    const [target] = event.getTargetRanges();
    if (target && inPaper(target.startContainer) && inPaper(target.endContainer)) {
      return [paperOffset(target.startContainer, target.startOffset), paperOffset(target.endContainer, target.endOffset)];
    }
    const { start, end } = offsetSelection();
    return [start, end];
  }

  function prepareNativeInput(event) {
    if (!canEdit(event.currentTarget)) return;
    const type = event.inputType;
    beforeInput = undefined;
    if (type === "historyUndo" || type === "historyRedo") {
      if (event.cancelable) event.preventDefault();
      nativeHistory(type === "historyUndo");
      return;
    }
    const [start, end] = eventRange(event);
    if (composition) {
      composition.range ??= [start, end];
      return;
    }
    if (event.isComposing) return;
    const newLine = type === "insertParagraph" || type === "insertLineBreak";
    const structural = value.slice(start, end).includes("\n");
    const inserted = newLine ? "\n" : type.startsWith("delete") ? "" : event.data;
    if (event.cancelable && typeof inserted === "string" && (newLine || structural || inserted.includes("\n"))) {
      event.preventDefault();
      applyPlainEdit(start, end, inserted);
      return;
    }
    beforeInput = { selection: readSelection(), type, range: [start, end] };
  }

  function nativeRaw(next, range, inputType) {
    if (next === value) return raw;
    if (range) {
      let [start, end] = range;
      if (control === plain && start === end && next.length < value.length) {
        const units = value.length - next.length;
        if (inputType.endsWith("Backward")) start = Math.max(0, start - units);
        if (inputType.endsWith("Forward")) end = Math.min(value.length, end + units);
      }
      const suffix = value.slice(end);
      const insertionEnd = next.length - suffix.length;
      if (insertionEnd >= start && next.startsWith(value.slice(0, start)) && next.endsWith(suffix)) {
        return replaceRawText(raw, start, end, next.slice(start, insertionEnd)).raw;
      }
    }
    return preserveLineEndings(raw, next);
  }

  function readNativeInput(before, inputType, range) {
    const rows = control === paper ? [...paper.childNodes] : [];
    const canonical = control === plain || (rows.length > 0 && rows.every(isParagraph));
    const next = normalizeLineEndings(control === plain ? plain.value :
      canonical ? rows.map(row => row.textContent).join("\n") : paper.innerText);
    const rawNext = nativeRaw(next, range, inputType);
    const projected = normalizeLineEndings(rawNext);
    const target = readSelection().map(offset => Math.min(offset, projected.length));
    const reconcile = !canonical || (control === plain) !== needsPlainText(projected) || projected !== next;
    accept(rawNext, before, target, inputType, reconcile);
  }

  function finishComposition() {
    if (!composition || composition.marked) return;
    clearTimeout(compositionTimer);
    const { selection: before, range } = composition;
    composition = undefined;
    readNativeInput(before, "composition", range);
    compositionChanged(false);
  }

  for (const field of paper ? [paper, plain] : [plain]) {
    field.addEventListener("beforeinput", prepareNativeInput);
    field.addEventListener("input", event => {
      if (!canEdit(field)) return;
      if (event.inputType === "historyUndo" || event.inputType === "historyRedo") {
        nativeHistory(event.inputType === "historyUndo");
        return;
      }
      if (composition || event.isComposing) {
        if (event.inputType === "insertReplacementText" || event.inputType === "insertFromComposition") finishComposition();
        return;
      }
      const prepared = beforeInput;
      beforeInput = undefined;
      readNativeInput(prepared?.selection || selection, prepared?.type || event.inputType || "", prepared?.range);
    });
    field.addEventListener("compositionstart", () => {
      if (!canEdit(field)) return;
      clearTimeout(compositionTimer);
      beforeInput = undefined;
      composition ??= { selection: readSelection() };
      composition.marked = true;
      compositionChanged(true);
    });
    field.addEventListener("compositionend", () => {
      if (!composition) return;
      composition.marked = false;
      // WebKit can end and restart a marked-text update in the same task.
      compositionTimer = setTimeout(finishComposition);
    });
    field.addEventListener("keydown", event => {
      const key = event.key.toLowerCase();
      const redo = key === "z" && event.shiftKey || key === "y" && event.ctrlKey && !event.metaKey;
      if (key !== "z" && !redo || !event.metaKey && !event.ctrlKey || event.altKey) return;
      if (!canEdit(field) || composition || event.isComposing) return;
      event.preventDefault();
      historyMove(!redo);
    });
    field.addEventListener("paste", event => {
      if (!canEdit(field) || composition || !event.clipboardData?.types.includes("text/plain")) return;
      event.preventDefault();
      const { start, end } = offsetSelection();
      applyPlainEdit(start, end, event.clipboardData.getData("text/plain"));
    });
    for (const type of ["copy", "cut"]) {
      field.addEventListener(type, event => {
        if ((type === "cut" && !canEdit(field)) || composition || !event.clipboardData) return;
        const { start, end } = offsetSelection();
        if (start === end) return;
        event.clipboardData.setData("text/plain", value.slice(start, end));
        event.preventDefault();
        if (type === "cut") applyPlainEdit(start, end, "");
      });
    }
  }
  document.addEventListener("selectionchange", () => {
    if (visible) readSelection();
  });
  paper?.addEventListener("focusout", () => readSelection(true));

  return {
    get raw() { return raw; },
    get value() { return value; },
    get selectionStart() { return offsetSelection().start; },
    get selectionEnd() { return offsetSelection().end; },
    get selectionDirection() { return offsetSelection().direction; },
    setSelectionRange(start, end, direction) {
      applySelection(...(direction === "backward" ? [end, start] : [start, end]));
    },
    focus() {
      const current = readSelection();
      control.focus();
      applySelection(...current);
    },
    load(next, reset = false) {
      if (!reset && next === raw) return;
      clearTimeout(compositionTimer);
      clearTimeout(historyTimer);
      historyTimer = undefined;
      composition = undefined;
      beforeInput = undefined;
      raw = next;
      value = normalizeLineEndings(raw);
      position = 0;
      history.length = 0;
      project([0, 0]);
    },
    setVisibility, historyMove, write
  };
}

function createEditorMenubar(toolbar, toolbarPopup, { options, captureFocus, runAction, canOpen, positionTrigger, positionPopup }) {
  const triggers = [...toolbar.querySelectorAll('[aria-haspopup="menu"]')];
  const allTriggers = [...triggers, positionTrigger];
  let current;
  let popup;
  let restore;
  let consumeClick = false;
  for (const trigger of triggers) {
    trigger.tabIndex = trigger === triggers[0] ? 0 : -1;
    trigger.addEventListener("focus", () => {
      for (const item of triggers) item.tabIndex = item === trigger ? 0 : -1;
    });
  }

  function position() {
    if (!current) return;
    if (current !== positionTrigger) {
      popup.style.left = Math.max(4, Math.min(current.offsetLeft, toolbar.clientWidth - popup.offsetWidth - 4)) + "px";
      return;
    }
    const anchor = current.getBoundingClientRect();
    if (!anchor.width) return close(false);
    const below = innerHeight - anchor.bottom - 8;
    const above = anchor.top - 8;
    const placeAbove = below < popup.scrollHeight && above > below;
    const left = Math.max(4, Math.min(anchor.right - popup.offsetWidth, innerWidth - popup.offsetWidth - 4));
    popup.style.maxHeight = Math.max(32, placeAbove ? above : below) + "px";
    popup.style.left = left + "px";
    popup.style.top = (placeAbove ? anchor.top - popup.offsetHeight - 4 : anchor.bottom + 4) + "px";
  }
  const alignment = new ResizeObserver(position);
  alignment.observe(toolbar);
  alignment.observe(positionTrigger.parentElement);
  window.addEventListener("resize", position);
  document.addEventListener("scroll", event => {
    if (current === positionTrigger && event.target !== positionPopup) position();
  }, { capture: true, passive: true });

  function close(returnFocus = true) {
    if (!current) return;
    const refocus = restore;
    current.setAttribute("aria-expanded", "false");
    current = restore = undefined;
    popup.hidden = true;
    popup.replaceChildren();
    popup = undefined;
    if (returnFocus) refocus?.();
  }

  function open(trigger, last = false) {
    if (trigger.disabled || !canOpen()) return;
    const local = trigger === positionTrigger;
    if (local && !trigger.getClientRects().length) return;
    const targetPopup = local ? positionPopup : toolbarPopup;
    if (current && popup !== targetPopup) close(false);
    if (current) current.setAttribute("aria-expanded", "false");
    else {
      const previous = document.activeElement;
      restore = captureFocus(trigger) || (() => {
        const target = previous && previous !== document.body && previous.getClientRects().length ? previous : trigger;
        target.focus({ preventScroll: true });
      });
    }
    current = trigger;
    popup = targetPopup;
    current.setAttribute("aria-expanded", "true");
    popup.setAttribute("aria-labelledby", trigger.id);
    const nodes = options[trigger.id]().map(option => {
      if (!option) return document.createElement("hr");
      if (typeof option === "string") {
        const heading = document.createElement("div");
        heading.className = "eyebrow";
        heading.textContent = option;
        return heading;
      }
      const [label, run, key, disabled, path, selected] = option;
      const item = document.createElement("button");
      item.type = "button";
      item.className = "quiet";
      item.tabIndex = -1;
      item.textContent = label;
      item.setAttribute("role", local ? "menuitemradio" : "menuitem");
      item.disabled = Boolean(disabled);
      if (key) item.setAttribute("aria-keyshortcuts", key);
      if (path) item.title = path;
      if (local) item.setAttribute("aria-checked", Boolean(selected));
      else if (selected) item.setAttribute("aria-current", "page");
      item.addEventListener("click", () => { close(); runAction(run); });
      return item;
    });
    popup.replaceChildren(...nodes);
    popup.hidden = false;
    position();
    if (!popup) return;
    const enabled = popup.querySelectorAll("button:enabled");
    const initial = local && !last ? popup.querySelector('[aria-checked="true"]') : undefined;
    (initial || enabled[last ? enabled.length - 1 : 0] || trigger).focus({ preventScroll: local });
  }

  for (const trigger of allTriggers) {
    trigger.addEventListener("click", () => current === trigger ? close() : open(trigger));
  }
  function readMenuKey(event) {
    if (event.isComposing || event.keyCode === 229 || event.altKey || event.metaKey || event.ctrlKey) return;
    const trigger = allTriggers.find(item => item === event.target);
    if (!trigger && !popup?.contains(event.target)) return;
    const key = event.key;
    if (key === "Tab" && current) {
      const anchor = current;
      close(false);
      anchor.focus();
      return;
    }
    if (key === "Escape" && current) close();
    else if (current !== positionTrigger && trigger !== positionTrigger && (key === "ArrowLeft" || key === "ArrowRight")) {
      const offset = key === "ArrowRight" ? 1 : -1;
      const next = triggers[(triggers.indexOf(current || trigger) + offset + triggers.length) % triggers.length];
      if (current) open(next);
      else next.focus();
    } else if (trigger && (key === "ArrowDown" || key === "ArrowUp")) open(trigger, key === "ArrowUp");
    else if (current && ["ArrowDown", "ArrowUp", "Home", "End"].includes(key)) {
      const items = [...popup.querySelectorAll("button:enabled")];
      const index = items.indexOf(document.activeElement);
      const next = key === "Home" ? 0 : key === "End" ? items.length - 1 :
        (index + (key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      items[next]?.focus();
    } else return;
    event.preventDefault();
  }
  toolbar.addEventListener("keydown", readMenuKey);
  positionTrigger.addEventListener("keydown", readMenuKey);
  positionPopup.addEventListener("keydown", readMenuKey);

  document.addEventListener("pointerdown", event => {
    consumeClick = Boolean(current && !popup.contains(event.target) && !allTriggers.some(item => item.contains(event.target)));
    if (consumeClick) {
      event.preventDefault();
      close();
    }
  }, true);
  document.addEventListener("click", event => {
    if (consumeClick && event.detail) {
      consumeClick = false;
      event.stopImmediatePropagation();
      event.preventDefault();
    }
  }, true);
  document.addEventListener("focusin", event => {
    if (current && !popup.contains(event.target) && !allTriggers.includes(event.target)) close(false);
  });
  return {
    close,
    closePosition() { if (current === positionTrigger) close(false); }
  };
}

function createAdviceDock(root, toolbar, compact) {
  const dock = root.querySelector(".editor-advice-dock");
  const grip = dock.querySelector('[role="separator"]');
  const documents = root.querySelector(".document-rail");
  const positions = ["Right", "Left", "Bottom"];
  let position = "Right";
  let sideWidth;
  let bottomHeight;
  let drag;

  function range() {
    if (position === "Bottom") {
      const available = root.clientHeight - toolbar.offsetHeight;
      const max = Math.max(0, available - Math.min(240, Math.ceil(available * 0.45)));
      return { min: Math.min(248, max), max, preferred: bottomHeight ?? 300, axis: "height", direction: -1 };
    }
    const width = root.clientWidth;
    const max = compact.matches ? Math.floor(width * 0.63) :
      Math.max(0, width - documents.offsetWidth - Math.min(420, Math.ceil(width * 0.45)));
    const preferred = sideWidth ?? (width > 1120 || compact.matches ? 343 : 310);
    return { min: Math.min(272, max), max, preferred, axis: "width", direction: position === "Left" ? 1 : -1 };
  }

  function setSize(next, commit = false) {
    const { min, max, axis, preferred } = range();
    const size = Math.max(min, Math.min(max, next ?? preferred));
    const cssName = "--advice-" + axis;
    const cssValue = size + "px";
    if (root.style.getPropertyValue(cssName) !== cssValue) root.style.setProperty(cssName, cssValue);
    grip.setAttribute("aria-valuemin", min);
    grip.setAttribute("aria-valuemax", max);
    grip.setAttribute("aria-valuenow", size);
    if (commit) {
      if (axis === "height") bottomHeight = size;
      else sideWidth = size;
    }
  }

  function stopDrag(commit) {
    if (!drag) return;
    const pointer = drag.pointer;
    drag = undefined;
    if (grip.hasPointerCapture(pointer)) grip.releasePointerCapture(pointer);
    setSize(commit ? Number(grip.getAttribute("aria-valuenow")) : undefined, commit);
  }

  function sync() {
    if (root.hidden || dock.hidden) return stopDrag(false);
    const current = drag ? Number(grip.getAttribute("aria-valuenow")) : undefined;
    setSize(current);
  }

  function select(next) {
    stopDrag(false);
    position = next;
    root.dataset.advicePosition = next.toLowerCase();
    grip.setAttribute("aria-orientation", next === "Bottom" ? "horizontal" : "vertical");
    grip.setAttribute("aria-label", next === "Bottom" ? "에이전트 영역 높이 조절" : "에이전트 영역 너비 조절");
    sync();
  }

  const observer = new ResizeObserver(sync);
  observer.observe(root);
  observer.observe(toolbar);
  grip.addEventListener("pointerdown", event => {
    if (event.button !== 0 || drag) return;
    event.preventDefault();
    const { axis } = range();
    drag = {
      pointer: event.pointerId, start: axis === "height" ? event.clientY : event.clientX,
      size: Number(grip.getAttribute("aria-valuenow"))
    };
    grip.setPointerCapture(event.pointerId);
  });
  grip.addEventListener("pointermove", event => {
    if (drag?.pointer !== event.pointerId) return;
    const { axis, direction } = range();
    const coordinate = axis === "height" ? event.clientY : event.clientX;
    setSize(drag.size + direction * (coordinate - drag.start));
  });
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
    grip.addEventListener(type, event => {
      if (drag?.pointer !== event.pointerId) return;
      const changed = drag.size !== Number(grip.getAttribute("aria-valuenow"));
      stopDrag(type === "pointerup" && changed);
    });
  }
  grip.addEventListener("keydown", event => {
    if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    const { axis, direction, min, max } = range();
    const [back, forward] = axis === "height" ? ["ArrowUp", "ArrowDown"] : ["ArrowLeft", "ArrowRight"];
    const size = Number(grip.getAttribute("aria-valuenow"));
    const step = event.shiftKey ? 32 : 8;
    const targets = { Home: min, End: max, [back]: size - step * direction, [forward]: size + step * direction };
    if (!Object.hasOwn(targets, event.key)) return;
    event.preventDefault();
    setSize(targets[event.key], true);
  });

  return {
    setVisible(visible) {
      if (dock.hidden === visible) dock.hidden = !visible;
      sync();
    },
    reset() { sideWidth = bottomHeight = undefined; select("Right"); },
    options() {
      return ["에이전트 위치", ...positions.map(next => [{ Right: "오른쪽", Left: "왼쪽", Bottom: "아래쪽" }[next], () => select(next), null, false, null, next === position])];
    }
  };
}

function createStoryEditor({ request, button, report, pauseSession, returnToLobby, quitStory, showSettings,
  showProviderSignIn }) {
  const element = id => document.getElementById(id);
  const root = element("writing-editor");
  const toolbar = root.querySelector(".editor-toolbar");
  const outlineDialog = element("outline-help");
  const toolbarPopup = element("editor-dropdown");
  const showAdvice = element("editor-show-advice");
  const hideAdvice = element("editor-hide-advice");
  const reviewSaved = element("editor-review");
  const title = element("manuscript-title");
  const writer = createDraftEditor(element("manuscript-body"), element("manuscript-plain-body"), {
    changed: changeBuffer, compositionChanged: setComposing
  });
  const preview = element("manuscript-preview");
  const sourcePanel = element("editor-source-panel");
  const sourceText = element("editor-source-text");
  const sourceBuffer = createDraftEditor(null, sourceText, {
    changed: updateSource, compositionChanged: setComposing
  });
  const revisionBanner = document.createElement("div");
  revisionBanner.className = "editor-revision-conflict writing-revision-conflict";
  revisionBanner.setAttribute("role", "status");
  const revisionTitle = document.createElement("strong");
  revisionTitle.textContent = "버전이 변경되어 저장할 수 없습니다";
  const revisionGuidance = document.createElement("p");
  revisionGuidance.textContent = "초안을 보존했습니다. 다시 시도하기 전에 최신 저장 버전을 비교하세요.";
  revisionBanner.append(revisionTitle, revisionGuidance);
  revisionBanner.hidden = true;
  const revisionSlot = document.createElement("div");
  revisionSlot.className = "writing-paper writing-revision-slot";
  revisionSlot.append(revisionBanner);
  element("writing-paper").closest(".writing-panel").append(revisionSlot);
  const compact = matchMedia("(max-width: 900px)");
  const dock = createAdviceDock(root, toolbar, compact);
  let state;
  let active;
  let source = "";
  let writerSource = "";
  let titlePrefix = "";
  let titleEnd = "";
  let rawTitle = "";
  let view = "write";
  let comparison;
  let sourceLineCount = 1;
  let countedSource;
  let words = 0;
  let composing = false;
  let deferredDocument;
  let pending = false;
  let pointerFocus;
  let pointerAdviceFocus;
  let documentRequest = 0;
  const drafts = new Map();
  const blockedRevisions = new Set();
  const unsavedDrafts = () => [...drafts.values()].filter(item => item.source !== item.document.text || !item.document.sha256);
  const flows = createEditorFlows({
    request, button, element,
    getState: () => ({ ...state, manuscripts: visibleManuscripts() }),
    getDocument: () => active,
    isDirty: () => Boolean(active && source !== active.text),
    hasDrafts: () => unsavedDrafts().length > 0,
    openDocument, applyDocument, save, pause: pauseSession, returnToLobby, quitStory, formatDocumentName, captureFocus, report,
    reportHistoryWarning
  });
  function reportHistoryWarning(text) {
    const warning = element("editor-history-warning");
    warning.textContent = text || "";
    warning.hidden = !text;
  }
  const outline = createOutlineHelp({
    element, button, request, editorBuffer, replaceEditorBuffer, report, reportHistoryWarning,
    updateControls: renderStatus,
    moveToolbar: inOutline => {
      menubar.close(false);
      (inOutline ? outlineDialog : root).prepend(toolbar);
      const keys = inOutline ? ["Control+G", "Control+R"] : ["Control+G F2", "Control+R F8"];
      for (const [index, id] of ["editor-documents", "editor-tools"].entries()) {
        const trigger = element(id);
        trigger.setAttribute("aria-keyshortcuts", keys[index]);
        trigger.title = trigger.textContent + " (" + keys[index].replace("Control+", "Ctrl+").replace(" ", " / ") + ")";
      }
    },
    menuOpen: () => !toolbarPopup.hidden
  });
  const advice = createAdvicePanel({
    element, button, request, getDocument: () => active, openDocument, documentName: formatDocumentName,
    captureFocus, focusWriter: () => { if (active) (view === "source" ? sourceBuffer : writer).focus(); },
    showProviderSignIn,
    visible: adviceVisible, reveal: () => setAdvice(true), updateControls: renderStatus,
    clearHistoryWarning: () => reportHistoryWarning("")
  });
  const menubar = createEditorMenubar(toolbar, toolbarPopup, {
    options: {
      "editor-file": () => menuOptions(flows.fileOptions()),
      "editor-documents": () => menuOptions(documentOptions()),
      "editor-tools": () => menuOptions(toolOptions()),
      "editor-advice-position": dock.options
    },
    positionTrigger: element("editor-advice-position"),
    positionPopup: element("editor-advice-position-menu"),
    captureFocus: trigger => {
      if (outline.showing()) {
        const previous = pointerOutlineFocus || document.activeElement;
        pointerOutlineFocus = undefined;
        return () => {
          if (outlineDialog.contains(previous) && previous.getClientRects().length &&
              !previous.closest("[inert], :disabled")) previous.focus({ preventScroll: true });
          else trigger.focus({ preventScroll: true });
        };
      }
      const restore = captureFocus() || pointerAdviceFocus;
      pointerAdviceFocus = undefined;
      return restore;
    },
    runAction: runMenuAction,
    canOpen: () => !outline.showing() || !outline.composing()
  });

  function changeBuffer() {
    if (outline.protects(active?.path)) return;
    rawTitle = title.value;
    source = titlePrefix ? titlePrefix + rawTitle + titleEnd + writer.raw : writer.raw;
    writerSource = source;
    rememberDraft();
    renderStatus();
  }

  function setComposing(next) {
    composing = next;
    renderStatus();
    if (!composing && deferredDocument) {
      const { document, focus } = deferredDocument;
      deferredDocument = undefined;
      applyDocument(document, focus);
    }
  }

  function lineNumbers() {
    const shown = Math.min(500, sourceLineCount);
    const first = Math.min(sourceLineCount - shown + 1, Math.max(1, Math.floor(sourceText.scrollTop / 18) + 1));
    element("editor-source-lines").textContent = Array.from({ length: shown }, (_, i) => first + i).join("\n");
  }

  function formatDocumentName(path) {
    const piece = path.split("/").at(-1)?.replace(/\.md$/i, "") || path;
    return piece.split(/[-_]+/).map(word => word[0]?.toUpperCase() + word.slice(1)).join(" ");
  }

  function formatPartName(part) {
    const match = /^part-(\d+)$/.exec(part);
    if (match) return "제" + match[1].replace(/^0+(?=\d)/, "") + "부";
    return formatDocumentName(part);
  }

  function visibleManuscripts() {
    const paths = new Set(state.manuscripts);
    for (const [path, draft] of drafts) if (draft.document.mode === "manuscript") paths.add(path);
    return [...paths].sort();
  }

  function row(label, path) {
    const item = document.createElement("p");
    item.className = "rail-row";
    item.setAttribute("aria-current", active?.path === path ? "page" : "false");
    item.textContent = label;
    item.title = path;
    return item;
  }

  function manuscriptGroups() {
    const groups = new Map();
    for (const path of visibleManuscripts()) {
      const part = path.split("/").slice(1, -1).join("/");
      if (!groups.has(part)) groups.set(part, []);
      groups.get(part).push(path);
    }
    return groups;
  }

  function renderRail() {
    element("writing-session").textContent = state.session;
    element("core-choices").replaceChildren(...coreDocuments.map(([label, path]) => row(label, path)));
    const list = element("manuscript-choices");
    const rows = [];
    for (const [part, paths] of manuscriptGroups()) {
      if (part) {
        const heading = document.createElement("p");
        heading.className = "part-heading";
        heading.textContent = formatPartName(part.split("/").at(-1));
        rows.push(heading);
      }
      rows.push(...paths.map(path => row(formatDocumentName(path), path)));
    }
    list.replaceChildren(...rows);
  }

  function renderStatus() {
    const dirty = Boolean(active && (source !== active.text || !active.sha256));
    const badge = element("writing-status");
    const shownRevision = comparison?.document.sha256 || active?.sha256;
    badge.dataset.state = dirty && !comparison ? "dirty" : "saved";
    badge.textContent = dirty && !comparison ? "저장하지 않은 편집 내용" : shownRevision ? "저장됨 (버전 " + shownRevision.slice(0, 7) + ")" : "";
    const unavailable = composing || pending;
    const blocked = unavailable || advice.deciding();
    const protectedOutline = outline.protects(active?.path);
    const writingPaper = element("writing-paper");
    const pendingOverlay = element("editor-outline-pending");
    const writingScroll = writingPaper.parentElement;
    writingPaper.inert = protectedOutline;
    writingScroll.toggleAttribute("data-protected", protectedOutline);
    pendingOverlay.hidden = !protectedOutline;
    const saveControl = element("editor-save");
    saveControl.disabled = !active || blocked || Boolean(comparison) || protectedOutline;
    saveControl.classList.toggle("primary", dirty);
    for (const id of ["editor-documents", "editor-tools", "editor-file", "editor-specialist-picker",
      "editor-ask", "editor-reference-picker", "editor-advice-more"]) {
      element(id).disabled = blocked;
    }
    showAdvice.disabled = hideAdvice.disabled = unavailable;
    reviewSaved.disabled = blocked || !active;
    reviewSaved.title = active?.sha256 ? "" : "검토를 요청하기 전에 이 문서를 저장하세요.";
    const path = active?.path || "";
    revisionBanner.hidden = view !== "write" || !blockedRevisions.has(path);
    if (countedSource !== source) {
      countedSource = source;
      const text = source.replace(/^#[ \t]+(?=[^\r\n]*[\r\n])/, "");
      const token = /\S+/gu;
      words = 0;
      while (token.exec(text)) words++;
    }
    element("editor-location").textContent = root.dataset.layout === "focus" ? "집중 모드: " + (path.startsWith("manuscript/") ? "원고" : "핵심 문서") : path.startsWith("manuscript/") ?
      ["원고", ...path.split("/").slice(1, -1).map(formatPartName)].join(" › ") :
      path ? "핵심 문서" : "집필 세션";
    element("editor-summary").textContent = active ? words + "단어, UTF-8, Markdown" : "";
  }

  function displayWriterBuffer(reset = false) {
    // Keep the Markdown marker and original line break separate from the visual title.
    const heading = /^(#[ \t]+)([^\r\n]*)([ \t]*(?:\r\n|\n|\r)(?:[ \t]*(?:\r\n|\n|\r))*)/.exec(source);
    titlePrefix = heading?.[1] || "";
    titleEnd = heading?.[3] || "";
    rawTitle = heading?.[2] || "";
    title.value = rawTitle;
    writer.load(heading ? source.slice(heading[0].length) : source, reset);
    writerSource = source;
  }

  function rememberDraft() {
    if (!active) return;
    if (active.text === source && active.sha256) drafts.delete(active.path);
    else drafts.set(active.path, { document: active, source });
  }

  function applyDocument(document, focus = false) {
    if (composing) {
      deferredDocument = { document, focus };
      return;
    }
    menubar.close(false);
    const switched = active && active.path !== document?.path;
    const buffered = document ? drafts.get(document.path) : undefined;
    if (document && !buffered) blockedRevisions.delete(document.path);
    active = buffered?.document || document;
    if (switched) advice.documentChanged();
    source = buffered?.source ?? (document?.text || "");
    displayWriterBuffer(true);
    sourceBuffer.load("", true);
    element("current-document-path").textContent = document?.path || "";
    element("writing-paper").hidden = !document;
    element("writer-empty").hidden = Boolean(document);
    changeView("write");
    renderRail();
    renderStatus();
    if (focus && document) writer.focus();
  }

  function changeView(next) {
    if (composing) return;
    if (next !== "source" && comparison) {
      const { start, end, direction } = comparison.selection;
      sourceText.value = sourceBuffer.value;
      sourceBuffer.setSelectionRange(start, end, direction);
      comparison = undefined;
    }
    view = next;
    if (next === "write" && writerSource !== source) displayWriterBuffer();
    preview.hidden = next !== "preview";
    element("editor-preview-label").hidden = preview.hidden;
    sourcePanel.hidden = next !== "source";
    writer.setVisibility(next === "write");
    sourceBuffer.setVisibility(next === "source" && !comparison);
    title.hidden = next !== "write" || !titlePrefix;
    if (next === "preview") flows.preview(preview, source).catch(error => report(error.message));
    if (next === "source") {
      sourceText.readOnly = true;
      sourceText.setAttribute("aria-label", comparison ? "저장된 Markdown 원문 (읽기 전용)" : "Markdown 원문");
      if (comparison) {
        sourceText.hidden = false;
        sourceText.value = comparison.document.text;
        sourceText.setSelectionRange(0, 0);
        sourceText.scrollTop = 0;
      } else {
        sourceBuffer.load(source);
      }
      updateSourceLines();
    }
    renderStatus();
  }

  function showRevisionConflict(document, current) {
    blockedRevisions.add(document.path);
    renderStatus();
    const session = state.session;
    flows.revisionConflict(document.sha256, current?.sha256, () => {
      if (state.session !== session || composing || pending) return;
      if (current?.sha256) return compare(current);
      const origin = active;
      const data = { mode: document.mode, path: document.path };
      return flows.perform("editor-open", data, result => compare(result.document), undefined, undefined, {
        action: "editor-open", data,
        isCurrent: () => state.session === session && active === origin && !composing
      });
    });

    function compare(saved) {
      if (!saved?.sha256 || saved.path !== document.path) throw new Error("비교할 저장 버전이 없습니다. 초안을 보존했습니다.");
      if (state.session !== session || composing) return;
      rememberDraft();
      if (active?.path !== saved.path) applyDocument(document);
      blockedRevisions.add(saved.path);
      comparison = {
        base: active,
        document: saved,
        selection: comparison?.selection || { start: sourceBuffer.selectionStart, end: sourceBuffer.selectionEnd, direction: sourceBuffer.selectionDirection }
      };
      flows.close();
      changeView("source");
    }
  }

  async function openDocument(mode, path, { citedRevision, initial = false, originCurrent, onOpened } = {}) {
    if (composing) return;
    const requested = ++documentRequest;
    const isCurrent = () => requested === documentRequest && (!originCurrent || originCurrent());
    const local = drafts.get(path);
    if (local && !local.document.sha256 && !blockedRevisions.has(path)) {
      flows.close();
      applyDocument(local.document, true);
      onOpened?.(local.document);
      return true;
    }
    const run = () => flows.perform("editor-open", { mode, path }, result => {
      if (!result.document || result.document.path !== path || result.document.mode !== mode) {
        throw new Error("Story에서 요청한 문서를 열 수 없습니다.");
      }
      const buffered = drafts.get(result.document.path);
      if (buffered && buffered.document.sha256 !== result.document.sha256) {
        showRevisionConflict(buffered.document, result.document);
        return;
      }
      if (!initial) flows.close();
      const focus = !initial || (!document.querySelector("dialog:modal") && !advice.active());
      applyDocument(result.document, focus);
      if (citedRevision && result.document.sha256 !== citedRevision) report("현재 문서가 인용된 저장 버전과 다릅니다.");
      onOpened?.(result.document);
      return true;
    }, undefined, undefined, { action: "editor-open", isCurrent });
    rememberDraft();
    return run();
  }

  async function save(onSaved, onCancelled) {
    if (!active || composing || pending || comparison || outline.protects(active.path)) return onCancelled?.();
    pending = true;
    renderStatus();
    const requestedText = source;
    const document = active;
    const session = state.session;
    const data = { path: document.path, expected_sha256: document.sha256, buffer: requestedText };
    let settled = false;
    const settle = callback => {
      if (settled) return;
      settled = true;
      return callback?.();
    };
    const abandon = () => settle(onCancelled);
    try {
      await flows.perform("editor-save", data, result => {
        if (active !== document || !result.document) return abandon();
        // Save may finish after another keystroke. Update the saved revision without replacing the input.
        active = result.document;
        blockedRevisions.delete(document.path);
        rememberDraft();
        renderStatus();
        if (source === requestedText && !composing) return settle(onSaved);
        return abandon();
      }, "editor-decide", () => {
        flows.close();
        return abandon();
      }, {
        action: "editor-save", data, onFailure: abandon,
        onStale: result => {
          if (state.session === session) showRevisionConflict(document, result.document);
        }
      });
    } finally {
      pending = false;
      renderStatus();
    }
  }

  function adviceVisible() {
    const { layout, advice } = root.dataset;
    return layout !== "focus" && advice !== "closed" && (!compact.matches || advice === "open");
  }

  function setAdvice(visible) {
    root.dataset.advice = visible ? "open" : "closed";
    setLayout(visible ? "" : "wide");
  }

  function setLayout(mode) {
    root.dataset.layout = mode;
    const showPanel = adviceVisible();
    if (!showPanel) menubar.closePosition();
    dock.setVisible(showPanel);
    showAdvice.hidden = showPanel;
    hideAdvice.hidden = !showPanel;
    if (mode === "focus" && view !== "write") changeView("write");
    renderStatus();
  }

  function update(next) {
    const was = state?.session;
    const sameWorkspace = state?.workspace.path === next.workspace.path;
    state = next;
    const visible = Boolean(next.session);
    root.hidden = !visible || flows.committing();
    if (root.hidden) menubar.close(false);
    element("editor-footer").hidden = root.hidden;
    element("workspace-lobby").hidden = visible;
    element("lobby-footer").hidden = visible;
    if (!visible) {
      if (was) {
        documentRequest++;
        drafts.clear();
        blockedRevisions.clear();
        flows.reset();
        outline.reset();
        advice.reset();
        reportHistoryWarning("");
        applyDocument(null);
      }
      return false;
    }
    if (was === next.session && sameWorkspace) {
      renderRail();
      return true;
    }
    menubar.close(false);
    drafts.clear();
    blockedRevisions.clear();
    flows.reset();
    outline.reset();
    advice.reset();
    reportHistoryWarning("");
    dock.reset();
    root.dataset.advice = "";
    setLayout("");
    applyDocument(null);
    const [, outlinePath] = coreDocuments[0];
    openDocument(outlinePath, outlinePath, { initial: true }).catch(error => report(error.message));
    return true;
  }

  title.addEventListener("input", changeBuffer);
  title.addEventListener("compositionstart", () => setComposing(true));
  title.addEventListener("compositionend", () => { changeBuffer(); setComposing(false); });
  function editSource() {
    if (composing || outline.protects(active?.path)) return;
    if (comparison) {
      const reviewed = comparison;
      flows.confirmRevisionReload(() => {
        if (comparison !== reviewed || active !== reviewed.base || composing || pending) return;
        drafts.delete(reviewed.document.path);
        applyDocument(reviewed.document, true);
        flows.close();
      });
      return;
    }
    sourceText.readOnly = !sourceText.readOnly;
    if (!sourceText.readOnly) sourceBuffer.focus();
  }

  function currentWritingFocus() {
    const field = document.activeElement;
    const paper = element("manuscript-body");
    if (!active || (field !== title && field !== paper && field !== sourceText &&
        field !== element("manuscript-plain-body"))) return;
    const session = state.session;
    const path = active.path;
    const raw = source;
    const mode = view;
    const selection = field === paper ? writer : field;
    const { selectionStart: start, selectionEnd: end, selectionDirection: direction } = selection;
    return () => {
      if (root.hidden || field.hidden || !field.getClientRects().length ||
          state.session !== session || active?.path !== path || view !== mode) return;
      field.focus({ preventScroll: true });
      if (source === raw && !composing) selection.setSelectionRange(start, end, direction);
    };
  }

  let pointerOutlineFocus;
  document.addEventListener("pointerdown", event => {
    const outlineMenuTrigger = outline.showing() && event.target.closest?.(".editor-menubar button");
    pointerOutlineFocus = outlineMenuTrigger ? document.activeElement : undefined;
    if (outlineMenuTrigger && outline.composing()) event.preventDefault();
    pointerFocus = event.target.closest?.(".editor-toolbar button, .advice-rail button") ? currentWritingFocus() : undefined;
    const field = document.activeElement;
    pointerAdviceFocus = event.target.closest?.(".editor-menubar button, #editor-advice-position") && field?.closest("#editor-advice")
      ? () => { if (field.isConnected && field.getClientRects().length) field.focus({ preventScroll: true }); }
      : undefined;
  }, { capture: true });

  function captureFocus() {
    const restore = currentWritingFocus() || pointerFocus;
    pointerFocus = undefined;
    return restore;
  }
  function updateSourceLines() {
    sourceLineCount = 1;
    const value = comparison ? sourceText.value : sourceBuffer.value;
    for (let newline = value.indexOf("\n"); newline !== -1; newline = value.indexOf("\n", newline + 1)) {
      sourceLineCount++;
    }
    lineNumbers();
  }

  function updateSource() {
    if (outline.protects(active?.path)) return;
    source = sourceBuffer.raw;
    rememberDraft();
    updateSourceLines();
    renderStatus();
  }

  sourceText.addEventListener("scroll", lineNumbers);
  compact.addEventListener("change", () => { if (!root.hidden) setLayout(root.dataset.layout || ""); });

  function beginEdit() {
    if (!active || composing || pending || outline.protects(active.path)) return;
    if (view === "preview" || (view === "source" && sourceText.readOnly)) changeView("write");
    const control = view === "source" ? sourceBuffer : writer;
    const documentVersion = active;
    const isCurrent = () => active === documentVersion && !composing && !pending && !outline.protects(active.path) &&
      (control === sourceBuffer ? view === "source" && !sourceText.readOnly : view === "write");
    flows.edit(control, {
      isCurrent, mutate,
      history: undo => control.historyMove(undo)
    });

    function mutate(selection, kind) {
      if (!isCurrent() || control.value !== selection.value || selection.end <= selection.start) return;
      const before = { ...selection, raw: control.raw };
      if (normalizeLineEndings(before.raw) !== before.value) return;
      let first = selection.start;
      let last = selection.end;
      if (kind === "indent") {
        first = first ? control.value.lastIndexOf("\n", first - 1) + 1 : 0;
        if (control.value[last - 1] === "\n") last--;
      }
      const start = rawOffset(before.raw, first);
      const end = rawOffset(before.raw, last);
      const replacement = kind === "indent"
        ? "  " + before.raw.slice(start, end).replace(/\r\n|\r|\n/g, "$&  ")
        : "";
      const { raw, caret } = spliceRawText(before.raw, first, last, replacement);
      control.focus();
      control.setSelectionRange(selection.start, selection.end, selection.direction);
      const edit = control.write(raw, caret);
      if (!edit) return;
      return {
        selection: { value: control.value, start: caret, end: caret, direction: "none" },
        undo: () => { if (isCurrent()) control.historyMove(true, edit); }
      };
    }
  }

  function toggleAdvice() {
    const visible = adviceVisible();
    const toggleHadFocus = document.activeElement === (visible ? hideAdvice : showAdvice);
    const restore = captureFocus();
    setAdvice(!visible);
    if (visible && advice.active()) advice.suspend();
    else if (!visible && advice.resume(restore)) return;
    else if (restore) restore();
    else if (toggleHadFocus) (visible ? showAdvice : hideAdvice).focus({ preventScroll: true });
  }

  function documentOptions() {
    function choice(label, mode, path) {
      return [label, () => openDocument(mode, path), null, false, path, active?.path === path];
    }
    const options = ["핵심 문서", ...coreDocuments.map(([label, path]) => choice(label, path, path))];
    for (const [part, paths] of manuscriptGroups()) {
      const group = part ? "원고 › " + part.split("/").map(formatPartName).join(" › ") : "원고";
      options.push(null, group, ...paths.map(path => choice(formatDocumentName(path), "manuscript", path)));
    }
    options.push(null, ["세션 전환…", flows.sessions]);
    return options;
  }

  function editorBuffer() {
    return { path: active?.path, buffer: source, session: state.session };
  }

  function openOutlineHelp() {
    if (!active || active.path !== coreDocuments[0][1] || composing || pending) return;
    const restore = captureFocus();
    return outline.open(editorBuffer(), restore || (() => {
      (view === "source" ? sourceBuffer : writer).focus();
    }));
  }
  element("editor-resume-outline").addEventListener("click", openOutlineHelp);

  function replaceEditorBuffer(entry, replacement) {
    if (active?.path !== entry.path || state.session !== entry.session || source !== entry.buffer) {
      report("편집기가 변경되었습니다. 현재 개요에서 작성 지원을 여세요.");
      return;
    }
    if (replacement === source) {
      (view === "source" ? sourceBuffer : writer).focus();
      return;
    }
    // The editable source holds the complete Markdown, including the title.
    if (comparison) changeView("write");
    changeView("source");
    sourceText.readOnly = false;
    sourceBuffer.write(replacement, 0);
    sourceBuffer.focus();
  }

  function toolOptions() {
    const options = [
      [view === "source" ? "원문 닫기" : "원문", () => changeView(view === "source" ? "write" : "source"), null, !active],
      [view === "preview" ? "미리보기 닫기" : "미리보기", () => changeView(view === "preview" ? "write" : "preview"), null, !active],
      [root.dataset.layout === "focus" ? "집중 모드 종료" : "집중 모드", () => {
        if (root.dataset.layout === "focus") {
          setLayout(root.dataset.advice === "closed" ? "wide" : "");
          if (adviceVisible()) advice.resume();
        } else {
          setLayout("focus");
          advice.suspend();
        }
      }],
      null, ["편집…", beginEdit, null, !active],
      ["에이전트", () => { setAdvice(true); if (!advice.resume()) element("editor-specialist-picker").focus(); }],
      ...(active?.path === coreDocuments[0][1] ? [["전체 개요 작성", openOutlineHelp]] : []),
      null, ["설정…", showSettings], ["도움말…", () => flows.help(), "F1"]
    ];
    if (view === "source") {
      const label = comparison ? "저장 버전 다시 불러오기" : sourceText.readOnly ? "원문 편집" : "편집 완료";
      options.push([label, editSource]);
    }
    return options;
  }

  const shortcuts = {
    F1: () => flows.help(),
    F3: () => advice.pickSpecialist(),
    F4: () => advice.ask(),
    F5: () => advice.review(),
    F6: () => advice.pickReferences(),
    "Control+O": advice.more,
    F7: toggleAdvice,
    "Control+Q": flows.closeEditor
  };
  const handlers = {
    "editor-save": () => save(),
    "editor-show-advice": shortcuts.F7,
    "editor-hide-advice": shortcuts.F7,
    "editor-specialist-picker": shortcuts.F3,
    "editor-ask": shortcuts.F4,
    "editor-review": shortcuts.F5,
    "editor-reference-picker": shortcuts.F6,
    "editor-advice-more": shortcuts["Control+O"]
  };

  function menuOptions(options) {
    if (!outline.showing()) return options;
    const blocked = outline.navigationBlock();
    const entries = options.map(option => {
      if (!Array.isArray(option)) return option;
      const [label, run, key, disabled, path, selected] = option;
      return [label, run, key?.replace(/\bF9\b/, "").trim() || null,
        disabled || Boolean(blocked) || selected || run === openOutlineHelp, path, selected];
    });
    return blocked ? [blocked, ...entries] : entries;
  }

  function runMenuAction(run) {
    if (!outline.showing()) return runEditorAction(run);
    const entry = editorBuffer();
    outline.leaveForMenu().then(closed => {
      if (closed && !root.hidden && active?.path === entry.path && state.session === entry.session &&
          !composing && !pending && !flows.showingDecision()) runEditorAction(run);
    }).catch(error => report(error.message));
  }

  function runEditorAction(run) {
    menubar.close();
    Promise.resolve().then(() => {
      if (!advice.deciding() || run === toggleAdvice) return run();
    }).catch(error => report(error.message));
  }

  function activateShortcut(key) {
    if (root.hidden || composing || pending) return false;
    if (key === "Escape" && advice.deciding() && !adviceVisible()) return true;
    if (!Object.hasOwn(shortcuts, key)) return false;
    if (advice.active() && adviceVisible() && !advice.conversing() && !["F7", "Control+Q"].includes(key)) return true;
    runEditorAction(shortcuts[key]);
    return true;
  }

  for (const [id, run] of Object.entries(handlers)) {
    element(id).addEventListener("click", () => runEditorAction(run));
  }
  window.storyWindowCloseRequested = token => {
    let answered = false;
    const decide = approved => {
      if (answered) return;
      answered = true;
      return request("window-close-decision", { token, approved });
    };
    if (composing || pending || outline.showing() || flows.showingDecision() || advice.deciding()) return decide(false).catch(error => report(error.message));
    rememberDraft();
    const unsaved = unsavedDrafts();
    if (!unsaved.length) return decide(true).catch(error => report(error.message));
    const onlyActive = unsaved.length === 1 && unsaved[0].document.path === active?.path;
    return flows.closeWindow({
      save: onlyActive ? abandon => save(() => decide(true), abandon) : undefined,
      discard: () => decide(true),
      cancel: () => decide(false)
    });
  };
  function guardNavigation(run, dismiss) {
    if (composing || pending || outline.showing() || flows.showingDecision() || advice.deciding()) {
      report("현재 편집 또는 결정을 마친 후 나가세요.");
      return;
    }
    rememberDraft();
    const unsaved = unsavedDrafts();
    if (!unsaved.length) return run();
    const onlyActive = unsaved.length === 1 && unsaved[0].document.path === active?.path;
    dismiss?.();
    return flows.closeWindow({
      save: onlyActive ? abandon => save(run, abandon) : undefined,
      discard: run,
      cancel: async () => {}
    });
  }

  return {
    update, guardNavigation, help: flows.help, activateShortcut, canActivate: () => !composing,
    commitStatus: flows.commitStatus, refreshAdviceProvider: advice.refreshProvider
  };
}
