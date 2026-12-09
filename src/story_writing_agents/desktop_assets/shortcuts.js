"use strict";

function installStoryShortcuts({ canActivate, closeEditor }) {
  const focusable = "button, input, textarea, select, a[href], [contenteditable], [tabindex]";
  const directKeys = /^(?:F[1-9]|F10|Escape|Control\+Q)$/;
  const keyLabel = { Escape: "Esc", "Control+Q": "Ctrl+Q" };
  const blocked = ":disabled, [aria-disabled=true], [hidden], [inert]";
  const sequenceKey = "F12";
  let activeScope = document;
  let bindings = new Map();
  let sequence = null;
  let composing = false;

  function visible(node) {
    return !node.closest(blocked) && node.getClientRects().length > 0 &&
      getComputedStyle(node).visibility === "visible";
  }

  function modalScope() {
    return document.activeElement?.closest("dialog:modal") || document.querySelector("dialog:modal");
  }

  function stopSequence() {
    if (!sequence) return;
    clearTimeout(sequence.timer);
    sequence = null;
    delete document.body.dataset.storyShortcutPrefix;
  }

  function setBadge(button, label, code) {
    const face = button.matches(".advice-citation") ? button.querySelector("strong") : button;
    if (label) {
      button.dataset.storyShortcut = label;
      if (face) face.dataset.storyShortcut = label;
    } else {
      delete button.dataset.storyShortcut;
      if (face) delete face.dataset.storyShortcut;
    }
    if (code) {
      button.setAttribute("aria-description", `Shortcut: F12, then ${Array.from(code).join(", ")}.`);
    } else if (button.getAttribute("aria-description")?.startsWith("Shortcut: F12, then ")) {
      button.removeAttribute("aria-description");
    }
  }

  function refreshBindings() {
    const scope = modalScope() || document;
    const buttons = [...scope.querySelectorAll("button")].filter(visible);
    const next = new Map();
    const claimed = new Set();
    const codeSize = Math.max(2, buttons.length.toString(36).length);
    let ordinal = 0;
    for (const button of buttons) {
      const key = button.getAttribute("aria-keyshortcuts");
      if (directKeys.test(key) && !claimed.has(key)) {
        claimed.add(key);
        next.set(button, { key, label: keyLabel[key] || key });
      } else {
        const code = (++ordinal).toString(36).toUpperCase().padStart(codeSize, "0");
        next.set(button, { code, label: `${sequenceKey}·${code}` });
      }
    }
    let changed = scope !== activeScope || next.size !== bindings.size;
    for (const button of bindings.keys()) {
      if (!next.has(button)) setBadge(button);
    }
    for (const [button, binding] of next) {
      if (bindings.get(button)?.label !== binding.label) {
        changed = true;
        setBadge(button, binding.label, binding.code);
      }
    }
    if (changed) stopSequence();
    activeScope = scope;
    bindings = next;
  }

  new MutationObserver(records => {
    if (!records.some(record => !record.target.parentElement?.closest("[contenteditable], textarea, input"))) return;
    stopSequence();
    refreshBindings();
  }).observe(document.body, {
    childList: true, subtree: true, attributes: true,
    attributeFilter: ["hidden", "disabled", "aria-disabled", "inert", "open", "class", "style", "data-layout", "data-view", "aria-keyshortcuts"]
  });
  window.addEventListener("resize", () => { stopSequence(); refreshBindings(); });
  window.addEventListener("blur", stopSequence);
  document.addEventListener("pointerdown", stopSequence, true);
  document.addEventListener("compositionstart", () => { composing = true; stopSequence(); });
  document.addEventListener("compositionend", () => { composing = false; });
  refreshBindings();

  function focusNext(scope, reverse) {
    const controls = [...scope.querySelectorAll(focusable)].filter(node =>
      (node.tabIndex >= 0 || node.isContentEditable) && visible(node)
    );
    const index = controls.indexOf(document.activeElement);
    const next = reverse ? (index > 0 ? index - 1 : controls.length - 1) : (index + 1) % controls.length;
    controls[next]?.focus();
  }

  function handleSequence(event, plain) {
    if (!plain || event.shiftKey) {
      stopSequence();
      return false;
    }
    if (event.key === sequenceKey) {
      event.preventDefault();
      if (event.repeat) return true;
      stopSequence();
      refreshBindings();
      if ([...bindings.values()].some(binding => binding.code)) {
        sequence = { prefix: "", timer: setTimeout(stopSequence, 3000) };
        document.body.dataset.storyShortcutPrefix = `${sequenceKey}·`;
      }
      return true;
    }
    if (!sequence) return false;
    if (event.key === "Escape") {
      event.preventDefault();
      stopSequence();
      return true;
    }
    if (!/^[0-9a-z]$/i.test(event.key)) {
      stopSequence();
      return false;
    }
    event.preventDefault();
    if (event.repeat) return true;
    refreshBindings();
    if (!sequence) return true;
    const prefix = sequence.prefix + event.key.toUpperCase();
    const match = [...bindings].find(([, binding]) => binding.code === prefix);
    if (match) {
      stopSequence();
      match[0].click();
    } else if ([...bindings.values()].some(binding => binding.code?.startsWith(prefix))) {
      sequence.prefix = prefix;
      document.body.dataset.storyShortcutPrefix = `${sequenceKey}·${prefix}`;
    } else {
      stopSequence();
    }
    return true;
  }

  window.addEventListener("keydown", event => {
    if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || composing || !canActivate()) {
      stopSequence();
      return;
    }
    const pressed = event.key;
    const plain = !event.metaKey && !event.ctrlKey && !event.altKey;
    if (handleSequence(event, plain) || event.repeat || event.altKey) return;
    const save = event.metaKey && !event.ctrlKey && pressed.toLowerCase() === "s";
    const quit = event.ctrlKey && !event.metaKey && pressed.toLowerCase() === "q";
    const tab = plain && pressed === "Tab";
    if (!tab && (event.shiftKey || !save && !quit && (!plain || !directKeys.test(pressed)))) return;
    const modal = modalScope();
    if (tab) {
      event.preventDefault();
      focusNext(modal || document, event.shiftKey);
      return;
    }
    if (save && modal) return;
    refreshBindings();
    const key = save ? "F9" : quit ? "Control+Q" : pressed;
    const match = [...bindings].find(([button, binding]) => binding.key === key && (!save || button.id === "editor-save"));
    const hiddenEditorControl = !modal && /^F[2-7]$/.test(key) &&
      document.querySelector(`#writing-editor:not([hidden]) button[aria-keyshortcuts="${key}"]:not(:disabled, [aria-disabled=true], [hidden])`);
    const control = match?.[0] || hiddenEditorControl;
    if (control) {
      event.preventDefault();
      control.click();
    } else if (modal && key === "Escape") {
      event.preventDefault();
      if (modal.dispatchEvent(new Event("cancel", { cancelable: true }))) modal.close();
    } else if (!modal && key === "Control+Q" && closeEditor()) {
      event.preventDefault();
    }
  });
}
