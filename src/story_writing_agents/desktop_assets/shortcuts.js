"use strict";

function installStoryShortcuts({ canActivate, closeEditor }) {
  const focusable = "button, input, textarea, select, a[href], [contenteditable], [tabindex]";
  let composing = false;
  document.addEventListener("compositionstart", () => { composing = true; });
  document.addEventListener("compositionend", () => { composing = false; });

  function focusNext(scope, reverse) {
    const controls = [...scope.querySelectorAll(focusable)].filter(node =>
      (node.tabIndex >= 0 || node.isContentEditable) &&
      !node.matches(":disabled") && node.getClientRects().length
    );
    const index = controls.indexOf(document.activeElement);
    const next = reverse ? (index > 0 ? index - 1 : controls.length - 1) : (index + 1) % controls.length;
    controls[next]?.focus();
  }

  window.addEventListener("keydown", event => {
    if (event.defaultPrevented || event.isComposing || event.keyCode === 229 ||
        event.repeat || composing || event.altKey || !canActivate()) return;
    const pressed = event.key;
    const save = event.metaKey && !event.ctrlKey && pressed.toLowerCase() === "s";
    const quit = event.ctrlKey && !event.metaKey && pressed.toLowerCase() === "q";
    const plain = !event.metaKey && !event.ctrlKey;
    const tab = plain && pressed === "Tab";
    if (!tab && (event.shiftKey || !save && !quit && (!plain || !/^(?:F[2-9]|F10|Escape)$/.test(pressed)))) return;
    const modal = document.activeElement?.closest("dialog:modal") || document.querySelector("dialog:modal");
    if (tab) {
      event.preventDefault();
      focusNext(modal || document, event.shiftKey);
      return;
    }
    if (save && modal) return;
    const key = save ? "F9" : quit ? "Control+Q" : pressed;
    const editorShortcut = !modal && /^F[2-7]$/.test(key);
    const control = [...(modal || document).querySelectorAll("button[aria-keyshortcuts]")].find(button =>
      button.getAttribute("aria-keyshortcuts") === key &&
      (!save || button.id === "editor-save") &&
      !button.matches(":disabled, [hidden]") &&
      (button.getClientRects().length || editorShortcut && button.closest("#writing-editor:not([hidden])"))
    );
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
