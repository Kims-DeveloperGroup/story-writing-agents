"use strict";

function installStoryShortcuts({ canActivate, closeEditor }) {
  const focusable = "button, input, textarea, select, a[href], [contenteditable], [tabindex]";
  const directKeys = /^(?:F[1-9]|F10|Escape)$/;
  const buttonKeys = "1234567890ABCDEFGHIJKLMNOPQRSTUVWXYZ";
  const blocked = ":disabled, [aria-disabled=true], [hidden], [inert]";
  let bindings = new Map();
  let dense = false;
  let composing = false;

  function visible(node) {
    return !node.closest(blocked) && node.getClientRects().length > 0 &&
      getComputedStyle(node).visibility === "visible";
  }

  function onScreen(button) {
    const rect = button.getBoundingClientRect();
    if (rect.bottom <= 0 || rect.top >= innerHeight || rect.right <= 0 || rect.left >= innerWidth) return false;
    for (let parent = button.parentElement; parent; parent = parent.parentElement) {
      const style = getComputedStyle(parent);
      if (style.overflowY === "visible" && style.overflowX === "visible") continue;
      const area = parent.getBoundingClientRect();
      if (style.overflowY !== "visible" && (rect.bottom <= area.top || rect.top >= area.bottom)) return false;
      if (style.overflowX !== "visible" && (rect.right <= area.left || rect.left >= area.right)) return false;
    }
    return true;
  }

  function modalScope() {
    return document.activeElement?.closest("dialog:modal") || document.querySelector("dialog:modal");
  }

  function setBadge(button, key) {
    const face = button.matches(".advice-citation") ? button.querySelector("strong") : button;
    if (key) {
      const label = key === "Escape" ? "Esc" : key;
      button.dataset.storyShortcut = label;
      if (face) face.dataset.storyShortcut = label;
    } else {
      delete button.dataset.storyShortcut;
      if (face) delete face.dataset.storyShortcut;
    }
    if (key?.length === 1) {
      button.setAttribute("aria-description", `Button shortcut: ${key}.`);
    } else if (button.getAttribute("aria-description")?.startsWith("Button shortcut: ")) {
      button.removeAttribute("aria-description");
    }
  }

  function refreshBindings() {
    const buttons = [...(modalScope() || document).querySelectorAll("button")].filter(visible);
    const next = new Map();
    const claimed = new Set();
    const fallback = [];
    for (const button of buttons) {
      const declared = button.getAttribute("aria-keyshortcuts");
      if (directKeys.test(declared) && !claimed.has(declared)) {
        next.set(button, declared);
        claimed.add(declared);
      } else {
        fallback.push(button);
      }
    }
    dense = fallback.length > buttonKeys.length;
    const available = dense ? fallback.filter(onScreen) : fallback;
    available.slice(0, buttonKeys.length).forEach((button, index) => next.set(button, buttonKeys[index]));
    for (const button of bindings.keys()) {
      if (!next.has(button)) setBadge(button);
    }
    for (const [button, key] of next) {
      if (bindings.get(button) !== key) setBadge(button, key);
    }
    bindings = next;
  }

  new MutationObserver(records => {
    if (records.some(record => !record.target.parentElement?.closest("[contenteditable], textarea, input"))) refreshBindings();
  }).observe(document.body, {
    childList: true, subtree: true, attributes: true,
    attributeFilter: ["hidden", "disabled", "aria-disabled", "inert", "open", "class", "style", "data-layout", "data-view", "aria-keyshortcuts"]
  });
  document.addEventListener("scroll", () => { if (dense) refreshBindings(); }, { capture: true, passive: true });
  window.addEventListener("resize", refreshBindings);
  document.addEventListener("compositionstart", () => { composing = true; });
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

  window.addEventListener("keydown", event => {
    if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || composing ||
        event.repeat || event.altKey || !canActivate()) return;
    const pressed = event.key;
    const plain = !event.metaKey && !event.ctrlKey;
    const tab = plain && pressed === "Tab";
    const modal = modalScope();
    if (tab) {
      event.preventDefault();
      focusNext(modal || document, event.shiftKey);
      return;
    }
    if (event.shiftKey) return;
    const save = event.metaKey && !event.ctrlKey && pressed.toLowerCase() === "s";
    const quit = event.ctrlKey && !event.metaKey && pressed.toLowerCase() === "q";
    const typed = plain && /^[a-z0-9]$/i.test(pressed);
    const active = document.activeElement;
    if (typed && (active?.isContentEditable || active?.matches("input, textarea, select"))) return;
    if ((!save && !quit && !typed && (!plain || !directKeys.test(pressed))) || (save && modal)) return;
    refreshBindings();
    const key = save ? "F9" : quit ? "Control+Q" : typed ? pressed.toUpperCase() : pressed;
    const match = [...bindings].find(([button, assigned]) =>
      (assigned === key || quit && button.getAttribute("aria-keyshortcuts") === key) &&
      (!save || button.id === "editor-save")
    );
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
