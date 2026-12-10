"use strict";

function installStoryShortcuts({ canActivate, activateEditorShortcut }) {
  const focusable = "button, input, textarea, select, a[href], [contenteditable], [tabindex]";
  const directKeys = /^(?:F[1-9]|F10|Escape|Control\+[GQRSX])$/;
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
      const label = key === "Escape" ? "Esc" : key.replace(/^Control\+/, "Ctrl+");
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
      const keys = button.getAttribute("aria-keyshortcuts")?.split(/\s+/)
        .filter(key => directKeys.test(key) && !claimed.has(key)) || [];
      if (keys.length) {
        next.set(button, keys);
        for (const key of keys) claimed.add(key);
      } else {
        fallback.push(button);
      }
    }
    dense = fallback.length > buttonKeys.length;
    const available = dense ? fallback.filter(onScreen) : fallback;
    available.slice(0, buttonKeys.length).forEach((button, index) => next.set(button, [buttonKeys[index]]));
    for (const button of bindings.keys()) {
      if (!next.has(button)) setBadge(button);
    }
    for (const [button, [primary]] of next) {
      if (bindings.get(button)?.[0] !== primary) setBadge(button, primary);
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
    const letter = /^[a-z]$/i.test(pressed) ? pressed.toUpperCase() : /^Key([A-Z])$/.exec(event.code)?.[1];
    const commandSave = event.metaKey && !event.ctrlKey && letter === "S";
    if (commandSave && modal) return;
    const typed = plain && /^[a-z0-9]$/i.test(pressed);
    const active = document.activeElement;
    if (typed && (active?.isContentEditable || active?.matches("input, textarea, select"))) return;
    const key = commandSave ? "Control+S" :
      event.ctrlKey && !event.metaKey ? "Control+" + letter :
      plain ? pressed.toUpperCase() : "";
    const resolved = plain && pressed === "Escape" ? pressed : key;
    if (!typed && !directKeys.test(resolved)) return;
    refreshBindings();
    const control = [...bindings].find(([, keys]) => keys.includes(resolved))?.[0];
    if (control) {
      event.preventDefault();
      control.click();
    } else if (modal && resolved === "Escape") {
      event.preventDefault();
      if (modal.dispatchEvent(new Event("cancel", { cancelable: true }))) modal.close();
    } else if (!modal && activateEditorShortcut(resolved)) {
      event.preventDefault();
    }
  });
}
