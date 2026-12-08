"use strict";

const coreDocuments = [
  ["Global outline", "core_documents/global_outline.md"],
  ["Part outlines", "core_documents/part_outlines.md"],
  ["Character sheets", "core_documents/character_sheets.md"],
  ["Narrative rules", "core_documents/narrative_rules.md"]
];

function preserveLineEndings(raw, edited) {
  const normalized = raw.replace(/\r\n?/g, "\n");
  if (normalized === edited) return raw;
  const shared = Math.min(normalized.length, edited.length);
  let leading = 0;
  while (leading < shared && normalized[leading] === edited[leading]) leading++;
  let trailing = 0;
  while (trailing < shared - leading &&
         normalized[normalized.length - trailing - 1] === edited[edited.length - trailing - 1]) trailing++;

  function rawOffset(offset) {
    let length = 0;
    let index = 0;
    while (length < offset) {
      index += raw.startsWith("\r\n", index) ? 2 : 1;
      length++;
    }
    return index;
  }

  const start = rawOffset(leading);
  const end = rawOffset(normalized.length - trailing);
  const ending = raw.match(/\r\n|\n|\r/)?.[0] || "\n";
  return raw.slice(0, start) + edited.slice(leading, edited.length - trailing).replaceAll("\n", ending) + raw.slice(end);
}

function createStoryEditor({ request, button, report, signIn }) {
  const element = id => document.getElementById(id);
  const root = element("writing-editor");
  const title = element("manuscript-title");
  const body = element("manuscript-body");
  const preview = element("manuscript-preview");
  const sourcePanel = element("editor-source-panel");
  const sourceText = element("editor-source-text");
  const sourceEdit = element("editor-source-edit");
  const compact = matchMedia("(max-width: 900px)");
  let state;
  let active;
  let source = "";
  let titlePrefix = "";
  let titleEnd = "";
  let rawTitle = "";
  let rawBody = "";
  let view = "write";
  let sourceLineCount = 1;
  let composing = false;
  let pending = false;
  const drafts = new Map();
  const flows = createEditorFlows({
    request, button, element,
    getState: () => ({ ...state, manuscripts: visibleManuscripts() }),
    getDocument: () => active,
    isDirty: () => Boolean(active && source !== active.text),
    hasDrafts: () => [...drafts.values()].some(item => item.source !== item.document.text || !item.document.sha256),
    openDocument, applyDocument, save, pause, returnToSession, report
  });

  function resizeBody() {
    if (body.hidden || !active || composing) return;
    body.style.height = "";
    body.style.height = body.scrollHeight + "px";
  }

  function changeBuffer() {
    rawTitle = title.value;
    rawBody = preserveLineEndings(rawBody, body.value);
    source = titlePrefix ? titlePrefix + rawTitle + titleEnd + rawBody : rawBody;
    rememberDraft();
    resizeBody();
    renderStatus();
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

  function visibleManuscripts() {
    const paths = new Set(state.manuscripts);
    for (const [path, draft] of drafts) if (draft.document.mode === "manuscript") paths.add(path);
    return [...paths].sort();
  }

  const selectedRow = path => active?.path === path ? "page" : "false";
  function row(label, mode, path) {
    const control = button(label, () => openDocument(mode, path), "quiet rail-row");
    control.setAttribute("aria-current", selectedRow(path));
    if (path) control.title = path;
    return control;
  }

  function renderRail() {
    element("writing-session").firstElementChild.textContent = state.session;
    element("core-choices").replaceChildren(...coreDocuments.map(([label, path]) => row(label, path, path)));
    const list = element("manuscript-choices");
    const groups = new Map();
    for (const path of visibleManuscripts()) {
      const part = path.split("/").slice(1, -1).join("/");
      if (!groups.has(part)) groups.set(part, []);
      groups.get(part).push(path);
    }
    const rows = [];
    for (const [part, paths] of groups) {
      if (part) {
        const heading = document.createElement("p");
        heading.className = "part-heading";
        heading.textContent = formatDocumentName(part);
        rows.push(heading);
      }
      rows.push(...paths.map(path => row(formatDocumentName(path), "manuscript", path)));
    }
    list.replaceChildren(...rows);
  }

  function renderStatus() {
    const dirty = Boolean(active && (source !== active.text || !active.sha256));
    const badge = element("writing-status");
    badge.dataset.state = dirty ? "dirty" : "saved";
    badge.textContent = dirty ? "Unsaved edits" : active?.sha256 ? "Saved · rev " + active.sha256.slice(0, 7) : "";
    const saveControl = element("editor-save");
    saveControl.disabled = !active || composing || pending;
    saveControl.classList.toggle("primary", dirty);
    element("editor-review").disabled = !active?.sha256;
    element("editor-review").title = active?.sha256 ? "" : "Save this document before requesting a review.";
    for (const id of ["editor-source", "editor-preview", "editor-edit", "editor-file"]) {
      element(id).disabled = !active;
    }
    const path = active?.path || "";
    const words = (rawTitle + " " + rawBody).trim().split(/\s+/u).filter(Boolean).length;
    element("editor-location").textContent = root.dataset.layout === "focus" ? "Focus mode · " + (path.startsWith("manuscript/") ? "Manuscript" : "Core documents") : path.startsWith("manuscript/") ?
      ["Manuscript", ...path.split("/").slice(1, -1).map(formatDocumentName)].join("  /  ") :
      path ? "Core documents" : "Writing session";
    element("editor-summary").textContent = active ? words + " words  ·  UTF-8  ·  Markdown" : "";
  }

  function displayWriterBuffer() {
    // Keep the Markdown marker and original line break separate from the visual title.
    const heading = /^(#[ \t]+)([^\r\n]*)([ \t]*(?:\r\n|\n|\r)(?:[ \t]*(?:\r\n|\n|\r))*)/.exec(source);
    titlePrefix = heading?.[1] || "";
    titleEnd = heading?.[3] || "";
    rawTitle = heading?.[2] || "";
    rawBody = heading ? source.slice(heading[0].length) : source;
    title.value = rawTitle;
    body.value = rawBody;
  }

  function rememberDraft() {
    if (!active) return;
    if (active.text === source && active.sha256) drafts.delete(active.path);
    else drafts.set(active.path, { document: active, source });
  }

  function applyDocument(document, focus = false) {
    const buffered = document ? drafts.get(document.path) : undefined;
    active = buffered?.document || document;
    source = buffered?.source ?? (document?.text || "");
    displayWriterBuffer();
    element("current-document-path").textContent = document?.path || "";
    element("writing-paper").hidden = !document;
    element("writer-empty").hidden = Boolean(document);
    changeView("write");
    resizeBody();
    renderRail();
    renderStatus();
    if (focus && document) body.focus();
  }

  function changeView(next) {
    if (composing) return;
    view = next;
    preview.hidden = next !== "preview";
    element("editor-preview-label").hidden = preview.hidden;
    sourcePanel.hidden = next !== "source";
    body.hidden = next !== "write";
    title.hidden = next !== "write" || !titlePrefix;
    element("editor-preview").setAttribute("aria-pressed", String(next === "preview"));
    element("editor-source").setAttribute("aria-pressed", String(next === "source"));
    if (next === "preview") flows.preview(preview, source).catch(error => report(error.message));
    if (next === "source") {
      sourceText.readOnly = true;
      sourceEdit.setAttribute("aria-pressed", "false");
      sourceEdit.textContent = "Edit source";
      sourceText.value = source;
      sourceLineCount = sourceText.value.split("\n").length;
      lineNumbers();
    }
    resizeBody();
  }

  async function openDocument(mode, path, citedRevision) {
    const local = drafts.get(path);
    if (local && !local.document.sha256) {
      applyDocument(local.document, true);
      flows.close();
      return;
    }
    const run = () => flows.perform("editor-open", { mode, path }, result => {
      applyDocument(result.document, true);
      flows.close();
      if (citedRevision && result.document.sha256 !== citedRevision) report("The current document differs from the cited saved revision.");
    });
    rememberDraft();
    return run();
  }

  async function save(onSaved, onCancelled) {
    if (!active || composing || pending) return;
    pending = true;
    renderStatus();
    const requestedText = source;
    const path = active.path;
    try {
      await flows.perform("editor-save", { path, expected_sha256: active.sha256, buffer: requestedText }, result => {
        if (active?.path !== path) return;
        // Save may finish after another keystroke. Update the saved revision without replacing the input.
        active = result.document;
        rememberDraft();
        renderStatus();
        if (source === requestedText) return onSaved?.();
        return onCancelled?.();
      }, "editor-decide", onCancelled);
    } finally {
      pending = false;
      renderStatus();
    }
  }

  function returnToSession() {
    rememberDraft();
    applyDocument(null);
    flows.documents();
  }

  async function pause() {
    await request("back");
    flows.close();
  }

  function setLayout(mode) {
    root.dataset.layout = mode;
    element("editor-focus").textContent = mode === "focus" ? "Exit focus mode" : "Focus";
    if (mode === "focus" && view !== "write") changeView("write");
    element("editor-focus").setAttribute("aria-pressed", String(mode === "focus"));
    element("editor-advice-show").hidden = !compact.matches && mode !== "wide";
    resizeBody();
    renderStatus();
  }

  function update(next) {
    const was = state?.session;
    state = next;
    const visible = Boolean(next.session);
    root.hidden = !visible || flows.committing();
    element("editor-footer").hidden = root.hidden;
    element("workspace-lobby").hidden = visible;
    element("lobby-footer").hidden = visible;
    if (!visible) {
      if (was) {
        drafts.clear();
        flows.reset();
        applyDocument(null);
      }
      return false;
    }
    if (was === next.session) {
      renderRail();
      return true;
    }
    drafts.clear();
    flows.reset();
    setLayout("");
    applyDocument(null);
    flows.documents();
    return true;
  }

  for (const control of [title, body]) {
    control.addEventListener("input", changeBuffer);
    control.addEventListener("compositionstart", () => { composing = true; renderStatus(); });
    control.addEventListener("compositionend", () => { composing = false; changeBuffer(); });
  }
  sourceEdit.addEventListener("click", () => {
    sourceText.readOnly = !sourceText.readOnly;
    sourceEdit.setAttribute("aria-pressed", String(!sourceText.readOnly));
    sourceEdit.textContent = sourceText.readOnly ? "Edit source" : "Done editing";
    if (!sourceText.readOnly) sourceText.focus();
  });
  function updateSource() {
    source = preserveLineEndings(source, sourceText.value);
    rememberDraft();
    displayWriterBuffer();
    sourceLineCount = sourceText.value.split("\n").length;
    lineNumbers();
    renderStatus();
  }
  sourceText.addEventListener("scroll", lineNumbers);
  sourceText.addEventListener("input", updateSource);
  sourceText.addEventListener("compositionstart", () => { composing = true; renderStatus(); });
  sourceText.addEventListener("compositionend", () => { composing = false; updateSource(); });
  compact.addEventListener("change", () => { if (!root.hidden) setLayout(root.dataset.layout || ""); });
  const handlers = {
    "writing-session": flows.sessions,
    "editor-documents": flows.documentSelector,
    "writer-choose": flows.documents,
    "new-manuscript": flows.newDocument,
    "editor-source": () => changeView(view === "source" ? "write" : "source"),
    "editor-preview": () => changeView(view === "preview" ? "write" : "preview"),
    "editor-focus": () => setLayout(root.dataset.layout === "focus" ? "" : "focus"),
    "editor-advice-hide": () => { root.dataset.advice = ""; setLayout("wide"); },
    "editor-advice-show": () => { root.dataset.advice = "open"; setLayout(""); },
    "editor-edit": () => {
      if (view === "preview") changeView("write");
      return flows.edit(view === "source" && !sourceText.readOnly ? sourceText : body);
    },
    "editor-file": flows.file,
    "editor-save": () => save(),
    "review-changes": flows.commits,
    "pause-session": () => flows.pause(),
    "editor-specialist": flows.specialists,
    "editor-ask": flows.ask,
    "editor-review": flows.review,
    "editor-references": flows.references,
    "editor-auth": signIn
  };
  for (const [id, run] of Object.entries(handlers)) {
    element(id).addEventListener("click", () => Promise.resolve().then(run).catch(error => report(error.message)));
  }
  const shortcuts = {
    F2: flows.documentSelector,
    F3: flows.specialists,
    F4: flows.ask,
    F5: flows.review,
    F6: flows.references,
    F7: () => setLayout(root.dataset.layout === "wide" ? "" : "wide"),
    F9: () => save()
  };
  window.addEventListener("keydown", event => {
    if (root.hidden || event.isComposing || document.querySelector("dialog[open]")) return;
    const key = event.key.toLowerCase();
    const run = event.metaKey && key === "s" ? () => save() :
      event.ctrlKey && key === "q" ? flows.closeEditor : shortcuts[event.key];
    if (!run) return;
    event.preventDefault();
    Promise.resolve().then(run).catch(error => report(error.message));
  });
  window.storyWindowCloseRequested = token => {
    const decide = approved => request("window-close-decision", { token, approved });
    if (composing || pending || flows.showingDecision()) return decide(false).catch(error => report(error.message));
    rememberDraft();
    const unsaved = [...drafts.values()].filter(item => item.source !== item.document.text || !item.document.sha256);
    if (!unsaved.length) return decide(true).catch(error => report(error.message));
    const onlyActive = unsaved.length === 1 && unsaved[0].document.path === active?.path;
    return flows.closeWindow({
      save: onlyActive ? () => save(() => decide(true), () => decide(false)) : undefined,
      discard: () => decide(true),
      cancel: () => decide(false)
    });
  };
  return { update, help: flows.help };
}
