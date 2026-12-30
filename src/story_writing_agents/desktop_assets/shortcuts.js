"use strict";

function installStoryShortcuts({ canActivate, activateEditorShortcut }) {
  const focusable = "button, input, textarea, select, a[href], [contenteditable], [tabindex]";
  const directKeys = /^(?:F[1-9]|F10|Escape|Meta\+Enter|Control\+[GOQRSX])$/;
  const buttonKeys = "1234567890ABCDEFGHIJKLMNOPQRSTUVWXYZ";
  const blocked = ":disabled, [aria-disabled=true], [hidden], [inert]";
  let bindings = new Map();
  let dense = false;
  let composing = false;

  function visible(node, includeDisabled = false) {
    return !node.closest(includeDisabled ? "[hidden], [inert]" : blocked) && node.getClientRects().length > 0 &&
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
    return document.querySelector("#operation-wait:modal") ||
      document.activeElement?.closest("dialog:modal") || document.querySelector("dialog:modal");
  }

  function setBadge(button, key) {
    if (key) {
      const label = key === "Escape" ? "Esc" : key.replace(/^Control\+/, "Ctrl+").replace(/^Meta\+Enter$/, "⌘+Enter");
      button.dataset.storyShortcut = label;
    } else {
      delete button.dataset.storyShortcut;
    }
    if (key?.length === 1) {
      button.setAttribute("aria-description", `버튼 단축키: ${key}.`);
    } else if (button.getAttribute("aria-description")?.startsWith("버튼 단축키: ")) {
      button.removeAttribute("aria-description");
    }
  }

  function refreshBindings() {
    const menu = document.querySelector(":is(#writing-editor:not([hidden]), #outline-help:modal) #editor-dropdown:not([hidden])");
    const positionMenu = document.querySelector("#writing-editor:not([hidden]) #editor-advice-position-menu:not([hidden])");
    const modal = modalScope();
    const scope = menu && (!modal || modal.contains(menu)) ? menu.closest(".editor-toolbar") : modal || positionMenu || document;
    if (scope.id === "operation-wait") return;
    const candidates = [...scope.querySelectorAll("button")];
    // F7 remains an Advice header action while its position menu is open.
    if (scope === positionMenu) candidates.push(document.getElementById("editor-hide-advice"));
    const buttons = candidates.filter(button =>
      button.id !== "editor-advice-position" &&
      visible(button, button.id === "editor-save" || Boolean(button.closest("#editor-advice")))
    );
    const advice = document.querySelector("#editor-advice[data-view]");
    if (scope === document && advice) buttons.sort((a, b) => Number(advice.contains(b)) - Number(advice.contains(a)));
    const next = new Map();
    const claimed = new Set();
    const fallback = [];
    for (const button of buttons) {
      // Both Save controls represent the same keys. The open menu receives them first.
      const menuBarCommand = menu && scope.contains(menu) && !menu.contains(button);
      const keys = button.getAttribute("aria-keyshortcuts")?.split(/\s+/)
        .filter(key => (directKeys.test(key) || /^[0-9A-Z]$/.test(key)) && (menuBarCommand || !claimed.has(key))) || [];
      if (keys.length) {
        next.set(button, keys);
        for (const key of keys) claimed.add(key);
      } else if (!menuBarCommand && scope !== positionMenu) {
        fallback.push(button);
      }
    }
    const remaining = [...buttonKeys].filter(key => !claimed.has(key));
    dense = fallback.length > remaining.length;
    const available = dense ? fallback.filter(onScreen) : fallback;
    available.slice(0, remaining.length).forEach((button, index) => next.set(button, [remaining[index]]));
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
    attributeFilter: ["hidden", "disabled", "aria-disabled", "inert", "open", "class", "style", "data-layout", "data-view", "data-advice", "aria-keyshortcuts"]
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
    if (modal?.id === "operation-wait") {
      if (tab || pressed === "Escape" || directKeys.test(pressed)) event.preventDefault();
      return;
    }
    if (tab) {
      event.preventDefault();
      const adviceDock = document.activeElement?.closest(".editor-advice-dock:has(#editor-advice[data-view])");
      focusNext(modal || adviceDock || document, event.shiftKey);
      return;
    }
    if (event.shiftKey) return;
    const letter = /^[a-z]$/i.test(pressed) ? pressed.toUpperCase() : /^Key([A-Z])$/.exec(event.code)?.[1];
    const commandSave = event.metaKey && !event.ctrlKey && letter === "S";
    if (commandSave && modal) return;
    const typed = plain && /^[a-z0-9]$/i.test(pressed);
    const active = document.activeElement;
    if (typed && (active?.isContentEditable || active?.matches("input, textarea, select"))) return;
    if (plain && pressed === "Escape" && active?.matches("#settings select")) return;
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
