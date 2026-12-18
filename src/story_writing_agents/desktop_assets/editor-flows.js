"use strict";

function createEditorFlows({
  request, button, element, getState, getDocument, isDirty, hasDrafts, openDocument, applyDocument, save, pause, returnToLobby, quitStory,
  formatDocumentName, captureFocus, report, reportHistoryWarning
}) {
  const dialog = element("editor-dialog");
  const content = element("editor-dialog-content");
  const actions = element("editor-dialog-actions");
  let cancelAction;
  let restoreFocus;
  let version = 0;
  let commitView = false;
  let previewVersion = 0;

  function node(tag, text, style) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (style) item.className = style;
    return item;
  }

  function showError(message) {
    const error = element("editor-dialog-error");
    error.textContent = message;
    error.hidden = !message;
  }

  function showHistoryWarning(message) {
    const warning = element("editor-dialog-history-warning");
    warning.textContent = message || "";
    warning.hidden = !message;
  }

  function rememberHistoryWarning(result, context) {
    const text = result.history_warning || result.historyWarning;
    if (context && text && !context.historyWarning?.includes(text)) {
      context.historyWarning = [context.historyWarning, text].filter(Boolean).join(" ");
    }
    if (context?.historyWarning) reportHistoryWarning?.(context.historyWarning);
  }

  function invoke(run) {
    const rendered = version;
    return Promise.resolve().then(run).catch(error => {
      if (dialog.open && version === rendered) showError(error.message);
      else report(error.message);
    });
  }

  function close() {
    cancelAction = undefined;
    if (!dialog.open) return;
    const restore = restoreFocus;
    restoreFocus = undefined;
    dialog.close();
    restore?.();
  }

  function show({ title, view, description = "", fields = [], controls, cancel, focus, restore, historyWarning }) {
    if (!dialog.open) restoreFocus = restore || captureFocus();
    version++;
    dialog.dataset.view = view || "";
    element("editor-dialog-title").textContent = title;
    const caption = element("editor-dialog-description");
    caption.textContent = description;
    caption.hidden = !description;
    content.replaceChildren(...fields);
    cancelAction = cancel;
    const definitions = controls || [["Done", close]];
    const buttons = definitions.map(([label, handler, style, disabled, key]) => {
      const control = button(label, () => invoke(handler), style);
      control.disabled = Boolean(disabled);
      const shortcut = key || (handler === cancel || handler === close && /^(Back|Cancel|Close|Done)$/.test(label) ? "Escape" : "");
      if (shortcut) control.setAttribute("aria-keyshortcuts", shortcut);
      return control;
    });
    actions.replaceChildren(...buttons);
    showError("");
    showHistoryWarning(historyWarning);
    if (!dialog.open) dialog.showModal();
    if (view === "warning") dialog.scrollTop = 0;
    (focus || buttons[0])?.focus(view === "warning" ? { preventScroll: true } : undefined);
    return buttons;
  }

  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    if (cancelAction) invoke(cancelAction);
    else close();
  });

  function wrapSelector(input) {
    const selector = node("span", undefined, "editor-select");
    const chevron = node("span", "⌄", "chevron");
    chevron.setAttribute("aria-hidden", "true");
    selector.append(input, chevron);
    return selector;
  }

  function field(label, input) {
    const wrapper = node("label", undefined, "editor-field");
    wrapper.append(node("span", label, "eyebrow"), input.localName === "select" ? wrapSelector(input) : input);
    return wrapper;
  }

  function choices(items, style) {
    const list = node("div", undefined, "editor-choice-list");
    for (const [label, handler, key, disabled] of items) {
      const control = button(label, () => invoke(handler), style);
      control.disabled = Boolean(disabled);
      if (key) control.setAttribute("aria-keyshortcuts", key);
      list.append(control);
    }
    return list;
  }

  function output(contents) {
    return node("pre", contents, "editor-output path");
  }

  function reset() {
    close();
    setCommitOpen(false);
  }

  function documentLabel(path) {
    const parts = path.split("/").slice(1).map(part => part.replace(/\.md$/i, "").split(/[-_]/).map(word =>
      word ? word[0].toUpperCase() + word.slice(1) : ""
    ).join(" "));
    return parts.join(" / ");
  }

  function documentRows(items) {
    const list = node("div", undefined, "document-dialog-rows");
    for (const [label, mode, path] of items) {
      const row = button(label, () => invoke(() => openDocument(mode, path)), "quiet rail-row");
      row.setAttribute("aria-current", getDocument()?.path === path ? "page" : "false");
      row.title = path;
      list.append(row);
    }
    return list;
  }

  function documents() {
    const state = getState();
    const core = coreDocuments.map(([label, path]) => [label, path, path]);
    const manuscript = state.manuscripts.map(path => [documentLabel(path), "manuscript", path]);
    show({
      title: "Open a document", view: "documents",
      description: state.session + " · Select what you want to work on.",
      fields: [
        node("p", "Core documents", "eyebrow advice-field-label"), documentRows(core),
        node("p", "Manuscript", "eyebrow advice-field-label"), documentRows(manuscript)
      ],
      controls: [["Back to lobby", pauseSession], ["New manuscript", newDocument, "primary"]]
    });
  }

  function sessions() {
    const state = getState();
    show({
      title: "Writing sessions",
      fields: [choices(state.sessions.filter(item => item.ready).map(item => [item.name, async () => {
        if (item.name === state.session) return close();
        const change = () => request("open-session", { name: item.name });
        if (hasDrafts()) return leave("Switch sessions?", change);
        return change();
      }]))],
      controls: [["Back to lobby", pauseSession], ["Done", close, "primary"]]
    });
  }

  async function preview(container, markdown) {
    const version = ++previewVersion;
    container.replaceChildren();
    const response = await request("editor-render", { text: markdown });
    if (version !== previewVersion) return;

    const allowed = new Set([
      "blockquote", "br", "code", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr",
      "li", "ol", "p", "pre", "span", "strong", "ul"
    ]);
    const template = node("template");
    template.innerHTML = response.html;
    function appendTextAndMarkup(source, destination) {
      for (const child of source.childNodes) {
        if (child.nodeType === Node.TEXT_NODE) {
          destination.append(document.createTextNode(child.textContent));
        } else if (child.nodeType === Node.ELEMENT_NODE) {
          const tag = child.localName;
          if (!allowed.has(tag)) continue;
          const element = node(tag);
          if (tag === "ol" && child.hasAttribute("start")) {
            const first = child.getAttribute("start");
            if (/^[0-9]+$/.test(first)) element.start = Number(first);
          }
          appendTextAndMarkup(child, element);
          destination.append(element);
        }
      }
    }
    appendTextAndMarkup(template.content, container);
  }

  function leave(title, run) {
    show({
      title,
      view: "leave",
      description: "This session has unsaved changes.",
      controls: [["Keep writing", close], ["Discard changes", run, "primary"]]
    });
  }

  function closeWindow({ save, discard, cancel }) {
    let rendered;
    const stay = async () => {
      await cancel();
      if (version === rendered) close();
    };
    const controls = [["Keep writing", stay], ["Discard drafts", discard, save ? undefined : "primary"]];
    if (save) controls.push(["Save and close", async () => {
      try {
        await save(stay);
      } catch (error) {
        await stay();
        throw error;
      }
    }, "primary"]);
    show({
      title: "Leave the editor?",
      view: "leave",
      description: "This session has unsaved changes.",
      controls,
      cancel: stay
    });
    rendered = version;
  }

  function pauseSession() {
    close();
    return pause();
  }

  function closeEditor() {
    close();
    return returnToLobby();
  }

  function revisionConflict(expected, current, compare) {
    const details = node("div", undefined, "editor-revision-conflict");
    details.append(node("strong", "Save blocked"), node("p",
      "Expected " + (expected?.slice(0, 7) || "new file") + " · Current " + (current?.slice(0, 7) || (current === null ? "missing" : "unavailable"))));
    show({
      title: "Saved revision changed",
      view: "conflict",
      description: "Your draft is retained. Check the saved file before applying your edits again.",
      fields: [details],
      controls: [["Keep editing", close], ["Compare saved version", compare, "primary"]],
      cancel: close
    });
  }

  function confirmRevisionReload(reload) {
    show({
      title: "Reload saved revision?",
      view: "leave",
      description: "Reloading replaces the unsaved draft with the saved version shown here.",
      controls: [["Keep draft", close], ["Discard draft and reload", reload, "danger"]],
      cancel: close
    });
  }

  function present(result, onComplete, decision = "editor-decide", onCancel = close, context) {
    rememberHistoryWarning(result, context);
    if (result.status === "completed") return onComplete(result);
    if (result.status === "awaiting_decision") return warning(result, onComplete, decision, onCancel, context);
    if (result.status === "cancelled") return onCancel();
    const abandoned = context?.onFailure?.();
    if (result.status === "stale") {
      if (context?.onStale) context.onStale(result);
      else show({
        title: "Saved revision changed",
        view: "conflict",
        description: result.message || "This action refers to a revision that is no longer current.",
        controls: [["Keep writing", close], ["Open documents", documents, "primary"]]
      });
      if (context?.historyWarning && dialog.open) showHistoryWarning(context.historyWarning);
      return abandoned;
    }
    if (result.status === "recovery_required" && decision === "commit-decide") return commitStatus();
    show({
      title: result.status === "recovery_required" ? "Action needs inspection" : "Story could not complete the action",
      description: result.message || result.status,
      historyWarning: context?.historyWarning,
      controls: [["Back to editor", close]]
    });
    return abandoned;
  }

  async function perform(action, data, onComplete, decision, onCancel, context = { action, data }) {
    if (action !== "editor-decide" && action !== "commit-decide") {
      context.historyWarning = "";
      reportHistoryWarning?.("");
    }
    try {
      const result = await request(action, data);
      if (context.isCurrent && !context.isCurrent()) return;
      return await present(result, onComplete, decision, onCancel, context);
    } catch (error) {
      if (context.isCurrent && !context.isCurrent()) return;
      rememberHistoryWarning(error, context);
      if (context.historyWarning && dialog.open) showHistoryWarning(context.historyWarning);
      await context.onFailure?.();
      throw error;
    }
  }

  function warning(result, onComplete, decision, onCancel, context) {
    let busy = false;
    const decide = async choice => {
      if (busy) return;
      busy = true;
      try {
        await perform(decision, { pending_id: result.pending_id, choice }, onComplete, decision, onCancel, context);
      } finally {
        busy = false;
      }
    };
    const back = () => decide("cancel");
    function display() {
      const cards = result.warnings.map(warning => {
        const item = node("div", undefined, "editor-warning");
        const reason = warning.code.replaceAll("_", " ");
        const label = reason.charAt(0).toUpperCase() + reason.slice(1);
        item.append(node("strong", [label, warning.heading].filter(Boolean).join(" · ")));
        const path = warning.line == null ? warning.path : warning.path + ":" + warning.line;
        const location = [path, warning.related_path].filter(Boolean).join(" · ");
        if (location) item.append(node("p", location, "path"));
        return item;
      });
      let fields = cards;
      const controls = [["Cancel", back]];
      const explanation = result.advice?.response_text || result.advisory_text;
      if (explanation && decision !== "commit-decide") controls.push(["Explain warning", () => show({
        title: "Lead explanation",
        view: "warning-explanation",
        fields: [output(explanation)],
        historyWarning: context?.historyWarning,
        controls: [["Back", display]],
        cancel: display
      })]);
      const commit = decision === "commit-decide";
      const rename = context?.action === "editor-rename";
      const remove = context?.action === "editor-delete";
      const opening = context?.action === "editor-open" || context?.action === "editor-new";
      const title = commit ? "Commit warning" : rename ? "Rename may break a link" :
        remove ? "A saved document still links here" : opening ? "Open manuscript" : "Review this warning";
      const view = commit ? "warning" : rename ? "rename-warning" : remove ? "delete-warning" : "warning-open";
      const description = commit ? "Your commit confirmation applies to the preview you just reviewed." :
        rename ? "The saved path will change if you continue." :
        remove ? "Story found a reference to the exact file you confirmed for deletion." :
        result.message || "Ignore once continues only this exact request.";
      if (commit) {
        const list = node("div", undefined, "commit-warning-list");
        list.tabIndex = 0;
        list.setAttribute("role", "region");
        list.setAttribute("aria-label", "Commit warnings");
        list.append(...cards);
        const guidance = node("p", "Ignore once continues the confirmed commit. Cancel returns to the saved changes.", "commit-warning-guidance");
        fields = [list, guidance];
      }
      if (rename) {
        fields.push(node("p", "From  " + context.data.path + "\nTo    " + context.data.new_path, "path warning-paths"));
        fields.push(node("p", "Update the reference after renaming.", "editor-dialog-description"));
      }
      if (remove) fields.push(node("p", "Continuing removes the manuscript and leaves that link for you to resolve.", "editor-dialog-description"));
      controls.push([commit ? "Ignore once & commit" : "Ignore once", () => decide("ignore"), remove ? "danger" : "primary"]);
      show({ title, view, description, fields, controls, cancel: back, historyWarning: context?.historyWarning });
      context?.onWarningShown?.(version);
    }
    display();
  }

  function newDocument() {
    choosePart();
  }

  function choosePart() {
    const paths = getState().manuscripts;
    const parts = [...new Set(paths.map(path => path.split("/").slice(0, -1).join("/")))];
    if (!parts.length) parts.push("manuscript/part-01");
    const activePart = getDocument()?.path.split("/").slice(0, -1).join("/");
    const draft = { part: parts.includes(activePart) ? activePart : parts[0], filename: "" };

    function suggestFilename() {
      let number = 1;
      const used = new Set(paths);
      const next = () => "chapter-" + String(number).padStart(2, "0") + ".md";
      while (used.has(draft.part + "/" + next())) number++;
      return next();
    }

    function showForm() {
      const part = button("", showOptions, "selector");
      const chevron = node("span", "⌄", "chevron");
      chevron.setAttribute("aria-hidden", "true");
      part.append(node("span", draft.part.split("/").at(-1)), chevron);
      part.setAttribute("aria-haspopup", "dialog");

      const name = node("input");
      name.value = draft.filename || suggestFilename();
      name.maxLength = 240;
      const row = node("div", undefined, "editor-new-file-inputs");
      row.append(field("Part", part), field("Filename", name));
      const fullPath = node("p", draft.part + "/" + name.value, "path");
      name.addEventListener("input", () => {
        draft.filename = name.value;
        fullPath.textContent = draft.part + "/" + name.value;
      });
      show({
        title: "New manuscript",
        view: "new",
        description: "Choose a part and enter a Markdown filename. Save creates the file.",
        fields: [row, fullPath],
        controls: [
          ["Cancel", close],
          ["Open new draft", () => perform("editor-new", { path: draft.part + "/" + name.value.trim() }, result => {
            close();
            applyDocument(result.document, true);
          }), "primary"]
        ],
        focus: name
      });
    }

    function showOptions() {
      const options = node("div", undefined, "document-dialog-rows");
      for (const item of parts) {
        const choice = button(documentLabel(item), () => { draft.part = item; showForm(); }, "quiet rail-row");
        choice.setAttribute("aria-current", item === draft.part ? "page" : "false");
        options.append(choice);
      }
      show({
        title: "Select manuscript part",
        view: "manuscript-part",
        description: "Choose the part for the new draft.",
        fields: [options], controls: [["Cancel", showForm]], cancel: showForm
      });
    }

    showForm();
  }

  function fileOptions() {
    const document = getDocument();
    const manuscript = document?.mode === "manuscript";
    const options = [
      ["New manuscript…", newDocument],
      ["Save", () => save(), "Control+S F9", element("editor-save").disabled]
    ];
    if (manuscript && document.sha256 && !isDirty()) {
      options.push(null, ["Rename manuscript…", () => rename(document)], ["Delete manuscript…", () => remove(document)]);
    }
    options.push(null, ["Review saved changes…", commits], null, ["Pause session", pauseSession], ["Close editor", closeEditor, "Control+Q"], ["Quit Story", quitStory]);
    return options;
  }

  function rename(document) {
    const input = node("input");
    const split = document.path.lastIndexOf("/");
    input.value = document.path.slice(split + 1);
    input.maxLength = 240;
    const target = () => document.path.slice(0, split + 1) + input.value.trim();
    const proposed = node("p", target(), "path");
    const existing = node("div", undefined, "editor-field");
    existing.append(node("span", "Current path", "eyebrow"), node("p", document.path, "path"));
    const destination = node("div", undefined, "editor-field");
    destination.append(node("span", "Proposed path", "eyebrow"), proposed);
    input.addEventListener("input", () => { proposed.textContent = target(); });
    show({
      title: "Rename manuscript",
      view: "rename",
      description: "Review the current and proposed canonical paths.",
      fields: [existing, field("New filename", input), destination],
      controls: [["Cancel", close], ["Rename", () => perform("editor-rename", {
        path: document.path, new_path: target(), expected_sha256: document.sha256
      }, result => { close(); applyDocument(result.document); }), "primary"]],
      focus: input
    });
  }

  function remove(document) {
    show({
      title: "Delete manuscript?",
      view: "delete",
      description: document.path,
      controls: [["Cancel", close], ["Delete manuscript", () => perform("editor-delete", {
        path: document.path, expected_sha256: document.sha256, confirmed: true
      }, () => {
        applyDocument(null);
        show({
          title: "Manuscript deleted",
          view: "deleted",
          description: document.path,
          fields: [outcomeCard("Saved change recorded", "Review the deletion alongside other local changes.")],
          controls: [["Continue writing", documents], ["Review changes", commits, "primary"]]
        });
      }), "primary"]]
    });
  }

  function edit(input, { isCurrent, mutate, history }) {
    function capture() {
      return {
        value: input.value,
        start: input.selectionStart,
        end: input.selectionEnd,
        direction: input.selectionDirection
      };
    }

    function returnToDraft(selection) {
      close();
      if (!isCurrent()) return false;
      input.focus();
      if (selection?.value === input.value) {
        input.setSelectionRange(selection.start, selection.end, selection.direction);
      }
      return true;
    }

    function applySelection(selection, kind) {
      close();
      const edit = mutate(selection, kind);
      if (!edit) return;
      const indent = kind === "indent";
      const dirty = isDirty() || !getDocument()?.sha256;
      const badge = node("p", dirty ? "Unsaved edits" : "Saved", "writing-status");
      badge.dataset.state = dirty ? "dirty" : "saved";
      show({
        title: indent ? "Draft indent applied" : "Selection removed",
        description: indent ? "Selected Markdown moved one indentation level." :
          "The selected passage was removed from the draft.",
        view: "edit-receipt",
        fields: [badge],
        controls: [
          ["Undo", () => { close(); edit.undo(); }],
          ["Return to draft", () => returnToDraft(edit.selection), "primary"]
        ],
        cancel: () => returnToDraft(edit.selection)
      });
    }

    function showSelection(selection) {
      if (!isCurrent() || selection.end <= selection.start || input.value !== selection.value) return;
      const passage = selection.value.slice(selection.start, selection.end);
      const excerpt = node("div", passage, "editor-selection-passage");
      excerpt.tabIndex = 0;
      excerpt.setAttribute("role", "region");
      excerpt.setAttribute("aria-label", "Selected passage");
      show({
        title: "Text selected",
        view: "edit-selection",
        description: "Selected text can be indented or removed from the draft.",
        fields: [excerpt],
        controls: [
          ["Cancel", () => returnToDraft(selection)],
          ["Indent selection", () => applySelection(selection, "indent")],
          ["Delete selected text", () => applySelection(selection, "delete"), "danger"]
        ],
        cancel: () => returnToDraft(selection)
      });
    }

    const selection = capture();
    const emptySelection = selection.start === selection.end;
    const menu = node("div", undefined, "editor-choice-list");
    for (const [label, run, disabled] of [
      ["Undo", () => { if (returnToDraft(selection)) history(true); }],
      ["Redo", () => { if (returnToDraft(selection)) history(false); }],
      ["Select all", () => {
        if (!isCurrent()) return;
        input.setSelectionRange(0, input.value.length);
        showSelection(capture());
      }, !selection.value],
      ["Indent selection", () => applySelection(selection, "indent"), emptySelection],
      ["Delete selected text", () => showSelection(selection), emptySelection]
    ]) {
      const action = button(label, () => invoke(run), "quiet rail-row");
      action.disabled = Boolean(disabled);
      menu.append(action);
    }
    show({
      title: "Edit manuscript",
      view: "edit",
      description: "Editing commands apply to the active text buffer.",
      fields: [menu],
      controls: [["Close", () => returnToDraft(selection)]],
      cancel: () => returnToDraft(selection)
    });
  }

  function setCommitOpen(visible) {
    commitView = visible;
    element("commit-workspace").hidden = !visible;
    element("commit-footer").hidden = !visible;
    element("writing-editor").hidden = visible || !getState().session;
    element("editor-footer").hidden = visible || !getState().session;
  }

  function commitScreen(title, description, left, right, controls) {
    close();
    setCommitOpen(true);
    element("commit-title").textContent = title;
    element("commit-description").textContent = description;
    element("commit-files").replaceChildren(...left);
    element("commit-details").replaceChildren(...right);
    element("commit-error").hidden = true;
    const buttons = controls.map(([label, action, style]) => button(label, () => {
      Promise.resolve().then(action).catch(error => {
        if (!commitView) return report(error.message);
        element("commit-error").textContent = error.message;
        element("commit-error").hidden = false;
      });
    }, style));
    element("commit-actions").replaceChildren(...buttons);
    buttons[0]?.focus();
    return buttons;
  }

  function diffView(text) {
    const wrapper = node("div", undefined, "commit-diff");
    const result = output("");
    result.tabIndex = 0;
    result.setAttribute("aria-label", "Full unified diff");
    wrapper.append(result);
    const lines = text ? text.split("\n") : [];
    const pageSize = 900;
    const pages = Math.ceil(lines.length / pageSize);
    let page = 0;
    let paging;
    if (pages > 1) {
      paging = node("div");
      paging.setAttribute("role", "group");
      paging.setAttribute("aria-label", "Diff pages");
      wrapper.append(paging);
    }
    function display() {
      result.replaceChildren(...lines.slice(page * pageSize, (page + 1) * pageSize).map(line => {
        const item = node("span", line);
        if (line.startsWith("+") && !line.startsWith("+++ ")) item.dataset.kind = "add";
        if (line.startsWith("-") && !line.startsWith("--- ")) item.dataset.kind = "remove";
        return item;
      }));
      if (!lines.length) result.textContent = "No saved diff to display.";
      result.scrollTop = 0;
      if (paging) {
        const prior = button("Previous page", () => { page--; display(); });
        prior.disabled = page === 0;
        const next = button("Next page", () => { page++; display(); });
        next.disabled = page >= pages - 1;
        paging.replaceChildren(prior, node("span", "Page " + (page + 1) + " of " + pages), next);
      }
    }
    display();
    return wrapper;
  }

  function commitMeta(prepared) {
    const details = node("div", undefined, "commit-meta");
    details.append(node("p", "Session branch", "eyebrow"));
    if (prepared) {
      details.append(node("p", prepared.branch, "path"), node("p", "Base HEAD  " + prepared.base_head.slice(0, 7), "path"));
      if (prepared.author) details.append(node("p", "Author  " + prepared.author.name + " <" + prepared.author.email + ">", "path"));
      if (prepared.index_clean) details.append(node("p", "Index clean at preview"));
    }
    return details;
  }

  function candidateLabel(candidate) {
    const change = !candidate.before_sha256 ? "Added" : candidate.after_sha256 ? "Modified" : "Deleted";
    const part = candidate.path.split("/").at(-2);
    return [change, part].filter(Boolean).join(" · ");
  }

  async function commits() {
    const { paths } = await request("commit-candidates");
    showChanges({
      paths, selected: new Set(paths.map(item => item.path)), inspected: paths[0], message: "", prepared: null
    });
  }

  function showChanges(draft) {
    const rows = node("div", undefined, "commit-file-list");
    if (draft.paths.length === 2) rows.classList.add("commit-file-list-two");
    const count = node("p");
    const activePath = node("p", undefined, "path");
    const activeDiff = node("div");
    const session = node("div", undefined, "commit-meta");
    const message = node("input");
    message.value = draft.message;
    message.placeholder = "Describe the saved changes";
    const messageField = field("Commit message", message);
    messageField.classList.add("commit-message-field");
    let browsing = false;
    let previewing = false;
    let ticket = 0;
    let selectionVersion = 0;
    let continueButton;
    const currentScreen = () => commitView && continueButton?.isConnected;
    let nextCandidate;
    const otherDiff = button("", () => {
      const candidate = nextCandidate;
      if (candidate) invoke(() => inspect(candidate));
    }, "quiet commit-other-diff");

    function renderInspection() {
      const inspected = draft.inspected;
      activePath.textContent = inspected?.path || "Select a file to preview the saved change.";
      activeDiff.classList.toggle("commit-diff-empty", !draft.prepared);
      activeDiff.replaceChildren(...(inspected && draft.prepared ? [diffView(draft.prepared.diff)] : []));
      for (const name of rows.querySelectorAll("button")) {
        name.setAttribute("aria-current", String(name.title === inspected?.path));
      }
    }

    function updateSelection() {
      const selected = draft.selected.size;
      const remaining = draft.paths.length - selected;
      count.textContent = selected + " selected" + (selected && remaining ? " · " + remaining + " left in worktree" : "");
      for (const check of rows.querySelectorAll("input")) check.checked = draft.selected.has(check.value);
      nextCandidate = undefined;
      if (selected > 1 && draft.inspected) {
        const nextIndex = draft.paths.indexOf(draft.inspected) + 1;
        const ordered = [...draft.paths.slice(nextIndex), ...draft.paths.slice(0, nextIndex)];
        nextCandidate = ordered.find(item => item !== draft.inspected && draft.selected.has(item.path));
      }
      otherDiff.hidden = !nextCandidate;
      otherDiff.disabled = previewing;
      if (nextCandidate) {
        otherDiff.textContent = "View " + formatDocumentName(nextCandidate.path) + " diff";
        otherDiff.title = otherDiff.textContent;
      }
      if (continueButton) continueButton.disabled = browsing || previewing || !selected || !message.value.trim();
    }

    function selectionChanged() {
      selectionVersion++;
      if (!draft.selected.size) {
        selectInspection(null);
      } else if (!draft.selected.has(draft.inspected?.path)) {
        const candidate = draft.paths.find(item => draft.selected.has(item.path));
        if (selectInspection(candidate)) invoke(loadInspection);
      }
      updateSelection();
    }

    function selectInspection(candidate) {
      if (candidate && draft.inspected === candidate && (browsing || previewing)) return false;
      if (draft.inspected !== candidate) draft.prepared = null;
      draft.inspected = candidate;
      ticket++;
      renderInspection();
      return true;
    }

    function inspect(candidate) {
      if (!currentScreen() || !selectInspection(candidate)) return;
      updateSelection();
      return loadInspection();
    }

    async function loadInspection() {
      const candidate = draft.inspected;
      if (!currentScreen() || !candidate || browsing || previewing) return;
      const requestTicket = ticket;
      browsing = true;
      updateSelection();
      try {
        const group = candidate.rename_group;
        const paths = draft.paths.filter(item => item.path === candidate.path || (group && item.rename_group === group)).map(item => item.path);
        const prepared = await request("commit-preview", { paths, message: message.value.trim() || "Review saved changes" });
        if (!currentScreen() || requestTicket !== ticket) return;
        draft.prepared = prepared;
        renderInspection();
        session.replaceChildren(...commitMeta(prepared).children);
      } finally {
        browsing = false;
        updateSelection();
        if (currentScreen() && requestTicket !== ticket) return loadInspection();
      }
    }
    for (const candidate of draft.paths) {
      const row = node("div", undefined, "commit-file-row");
      const check = node("input");
      check.type = "checkbox";
      check.value = candidate.path;
      check.setAttribute("aria-label", "Include " + candidate.path);
      check.addEventListener("change", () => {
        const group = candidate.rename_group;
        for (const item of draft.paths) {
          if (item.path !== candidate.path && (!group || item.rename_group !== group)) continue;
          if (check.checked) draft.selected.add(item.path);
          else draft.selected.delete(item.path);
        }
        selectionChanged();
      });
      const name = button(candidate.path.split("/").at(-1), () => invoke(() => inspect(candidate)), "quiet");
      name.title = candidate.path;
      row.append(check, name, node("small", candidateLabel(candidate)));
      rows.append(row);
    }
    const bulk = node("div", undefined, "commit-selection-tools");
    bulk.append(
      button("Select all saved", () => { for (const row of draft.paths) draft.selected.add(row.path); selectionChanged(); }),
      button("Clear selection", () => { draft.selected.clear(); selectionChanged(); }, "quiet")
    );
    session.replaceChildren(...commitMeta(draft.prepared).children);
    const buttons = commitScreen("Review saved changes", "Choose saved changes to include in one local commit.",
      [node("h3", "Saved files"), count, rows, bulk, session],
      [node("h3", "Saved diff"), activePath, activeDiff, messageField, node("p", "Only selected saved revisions enter this commit."), otherDiff],
      [["Cancel", () => { ticket++; setCommitOpen(false); }], ["Preview commit", async () => {
        if (!currentScreen() || continueButton.disabled) return;
        previewing = true;
        updateSelection();
        const version = selectionVersion;
        const previewTicket = ticket;
        draft.message = message.value.trim();
        try {
          const paths = [...draft.selected];
          const text = draft.message;
          const prepared = await request("commit-preview", { paths, message: text });
          const matches = version === selectionVersion && message.value.trim() === text;
          if (currentScreen() && matches) commitPreview(prepared, draft);
        } finally {
          previewing = false;
          if (currentScreen()) {
            updateSelection();
            if (previewTicket !== ticket) invoke(loadInspection);
          }
        }
      }, "primary commit-preview-action"]]);
    continueButton = buttons[1];
    message.addEventListener("input", () => { draft.message = message.value; updateSelection(); });
    renderInspection();
    updateSelection();
    if (draft.inspected) invoke(() => inspect(draft.inspected));
  }

  function commitPreview(prepared, draft) {
    const message = node("input");
    message.value = prepared.message;
    message.readOnly = true;
    const messageField = field("Commit message", message);
    messageField.classList.add("commit-message-field");
    const rows = node("div", undefined, "commit-file-list");
    for (const summary of prepared.paths) {
      const row = node("div", undefined, "commit-file-row commit-preview-row");
      row.append(node("strong", summary.path.split("/").at(-1)));
      const revision = summary.after_sha256 || summary.before_sha256;
      row.append(node("small", candidateLabel(summary) + (revision ? " · rev " + revision.slice(0, 7) : ""), "path"));
      rows.append(row);
    }
    let busy = false;
    const back = () => showChanges(draft);
    const selection = new Set(prepared.paths.map(item => item.path));
    const retained = draft.paths.filter(item => !selection.has(item.path));
    const details = [node("h3", "Exact diff"), node("p", [...selection].join(" · "), "path"), diffView(prepared.diff), messageField];
    if (retained.length === 1) details.push(node("p", retained[0].path + " stays in the working tree."));
    const actions = commitScreen("Confirm local commit", "Confirm the selected paths, message and exact diff.",
      [node("h3", "Selected files"), node("p", prepared.paths.length + " selected · " + retained.length + " left in worktree"), rows, commitMeta(prepared)],
      details,
      [["Back", back], ["Confirm local commit", async () => {
        if (busy) return;
        busy = true;
        actions[0].disabled = actions[1].disabled = true;
        const complete = async () => {
          const { outcome } = await request("commit-status");
          show({
            title: "Local commit created",
            view: "commit-done",
            description: "The selected saved changes were committed to " + getState().session + ".",
            fields: [
              outcomeCard((outcome?.commit_id || outcome?.commit) ? "Commit " + (outcome.commit_id || outcome.commit).slice(0, 7) : "Saved changes committed", prepared.message),
              node("p", "Check remaining saved changes in your session.", "editor-dialog-description")
            ],
            controls: [["Back to writing", close], ["Commit status", commitStatus, "primary"]]
          });
        };
        try {
          const result = await request("commit-confirm", { preview_id: prepared.preview_id });
          setCommitOpen(false);
          const cancel = () => { close(); return back(); };
          await present(result, complete, "commit-decide", cancel);
        } finally {
          busy = false;
          actions[0].disabled = actions[1].disabled = false;
        }
      }, "primary"]]);
  }

  function outcomeCard(label, detail, danger = false) {
    const panel = node("div", undefined, danger ? "commit-outcome danger-outcome" : "commit-outcome");
    panel.append(node("strong", label), node("p", detail));
    return panel;
  }

  async function commitStatus(sessionId = getState().session) {
    const state = getState();
    const outcome = sessionId === state.session ? (await request("commit-status")).outcome :
      await request("workspace-commit-status", { session: sessionId });
    const recovery = Boolean(outcome?.settlement_required);
    const fields = [];
    if (recovery) {
      fields.push(
        outcomeCard("Outcome unknown",
          "Inspect the session branch" + (outcome.preview_id ? " and preview " + outcome.preview_id.slice(0, 7) : "") +
          " before attempting another commit.", true),
        node("p", "Further commits are blocked while recovery is required.", "editor-dialog-description")
      );
    } else {
      const selector = node("select");
      selector.setAttribute("aria-label", "Commit status session");
      for (const session of state.sessions) {
        const choice = node("option", session.name);
        choice.value = session.name;
        selector.append(choice);
      }
      selector.value = sessionId;
      selector.addEventListener("change", () => invoke(() => commitStatus(selector.value)));
      const session = state.sessions.find(item => item.name === sessionId);
      fields.push(wrapSelector(selector), outcomeCard(
        (outcome?.commit_id || outcome?.commit) ? "Commit " + (outcome.commit_id || outcome.commit).slice(0, 7) : "No interrupted commit",
        session?.ready ? "The selected session is ready." : "The selected session needs attention."
      ));
    }
    show({
      title: recovery ? "Commit needs inspection" : "Commit status",
      description: recovery ? sessionId + " · The last attempt did not report a terminal result." :
        "Inspect the last local commit outcome for the selected session.",
      view: recovery ? "commit-recovery" : "commit-status",
      fields, controls: [["Close", close]]
    });
  }

  function help(back = close) {
    const keys = node("dl", undefined, "editor-help-keys");
    for (const [action, key] of [
      ["Documents", "Ctrl+G · F2"], ["Tools", "Ctrl+R · F8"], ["File menu", "Ctrl+X · F10"],
      ["Save", "Ctrl+S · F9"], ["Close editor", "Ctrl+Q"], ["Specialist", "F3"], ["Ask", "F4"],
      ["Review", "F5"], ["References", "F6"], ["Advice", "F7"], ["More Advice options", "Ctrl+O"]
    ]) {
      const pair = node("div");
      pair.append(node("dt", action), node("dd", key));
      keys.append(pair);
    }
    show({
      title: "Writing and editor help",
      view: "editor-help",
      description: "Use Ctrl shortcuts while writing. In an open menu, press the key beside an action to select it.",
      fields: [keys, node("p", "Use the document selector for modes and file selection. The File menu contains manuscript changes and local commit.", "editor-dialog-description")],
      controls: [["Back", () => { close(); back(); }, "", false, "Escape"], ["Go to editor", close, "primary"]],
      cancel: () => { close(); back(); }
    });
  }

  return {
    reset, close, closeWindow, documents, sessions, preview, leave, perform, fileOptions, edit,
    revisionConflict, confirmRevisionReload, commits, commitStatus, help, pause: pauseSession, closeEditor, committing: () => commitView, showingDecision: () => dialog.open && Boolean(cancelAction)
  };
}
