"use strict";

function createEditorFlows({
  request, button, element, getState, getDocument, isDirty, openDocument, applyDocument, pause, report
}) {
  const dialog = element("editor-dialog");
  const content = element("editor-dialog-content");
  const actions = element("editor-dialog-actions");
  let cancelAction;
  let specialist;
  let sources;
  let advice;
  let adviceSession;
  let version = 0;
  let commitView = false;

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

  function invoke(run) {
    const rendered = version;
    return Promise.resolve().then(run).catch(error => {
      if (dialog.open && version === rendered) showError(error.message);
      else report(error.message);
    });
  }

  function close() {
    cancelAction = undefined;
    if (dialog.open) dialog.close();
  }

  function show({ title, view, description = "", fields = [], controls, cancel, focus }) {
    version++;
    dialog.dataset.view = view || "";
    element("editor-dialog-title").textContent = title;
    const caption = element("editor-dialog-description");
    caption.textContent = description;
    caption.hidden = !description;
    content.replaceChildren(...fields);
    cancelAction = cancel;
    const definitions = controls || [["Done", close]];
    const buttons = definitions.map(([label, handler, style, disabled]) => {
      const control = button(label, () => invoke(handler), style);
      control.disabled = Boolean(disabled);
      return control;
    });
    actions.replaceChildren(...buttons);
    showError("");
    if (!dialog.open) dialog.showModal();
    (focus || buttons[0])?.focus();
    return buttons;
  }

  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    if (cancelAction) invoke(cancelAction);
    else close();
  });

  function field(label, input) {
    const wrapper = node("label", undefined, "editor-field");
    wrapper.append(node("span", label, "eyebrow"), input);
    return wrapper;
  }

  function choices(items) {
    const list = node("div", undefined, "editor-choice-list");
    for (const [label, handler] of items) list.append(button(label, () => invoke(handler)));
    return list;
  }

  function output(contents) {
    return node("pre", contents, "editor-output path");
  }

  function reset() {
    close();
    setCommitOpen(false);
    specialist = { id: "execution_specialist", label: "Execution Specialist" };
    sources = new Set();
    advice = [];
    adviceSession = getState().session;
    element("editor-specialist").firstElementChild.textContent = specialist.label;
    element("editor-references").textContent = "Choose references";
    renderAdvice();
  }

  function documents(selector = false) {
    const state = getState();
    const manuscriptItems = state.manuscripts.map(path => [path, () => openDocument("manuscript", path)]);
    show({
      title: selector ? "Documents" : "Open a document",
      view: selector ? "document-selector" : "documents",
      description: state.session + " · Select what you want to work on.",
      fields: [
        choices([...coreDocuments.map(([label, path]) => [label, () => openDocument(path, path)]), ...manuscriptItems])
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
        if (isDirty()) return leave("Switch sessions?", change);
        return change();
      }]))],
      controls: [["Back to lobby", pauseSession], ["Done", close, "primary"]]
    });
  }

  function preview(container, markdown) {
    const fragment = document.createDocumentFragment();
    for (const block of markdown.trim().split(/\r?\n[ \t]*\r?\n/u)) {
      const heading = /^(#{1,6})[ \t]+([^\r\n]+)(?:\r?\n|$)/u.exec(block);
      if (heading) {
        fragment.append(node("h" + heading[1].length, heading[2]));
        const rest = block.slice(heading[0].length);
        if (rest) fragment.append(node("p", rest));
      } else if (block.startsWith("```")) {
        fragment.append(node("pre", block.replace(/^```[^\r\n]*(?:\r?\n)?|\r?\n?```$/gu, "")));
      } else if (block) {
        fragment.append(node("p", block));
      }
    }
    container.replaceChildren(fragment);
  }

  function leave(title, run) {
    show({
      title,
      view: "leave",
      description: "This document has unsaved changes.",
      controls: [["Keep writing", close], ["Discard changes", run, "primary"]]
    });
  }

  function closeWindow({ save, discard, cancel }) {
    const stay = async () => { await cancel(); close(); };
    show({
      title: "Leave the editor?",
      view: "leave",
      description: "This document has unsaved changes.",
      controls: [["Keep writing", stay], ["Discard changes", discard], ["Save and close", save, "primary"]],
      cancel: stay
    });
  }

  function pauseSession() {
    if (isDirty()) return leave("Leave the editor?", pause);
    return pause();
  }

  function present(result, onComplete, decision = "editor-decide", onCancel = close) {
    if (result.status === "completed") return onComplete(result);
    if (result.status === "awaiting_decision") return warning(result, onComplete, decision, onCancel);
    if (result.status === "stale") {
      show({
        title: "Saved revision changed",
        view: "conflict",
        description: result.message || "This action refers to a revision that is no longer current.",
        controls: [["Keep writing", close], ["Open documents", documents, "primary"]]
      });
      return;
    }
    if (result.status === "cancelled") return onCancel();
    show({
      title: result.status === "recovery_required" ? "Commit needs inspection" : "Story could not complete the action",
      view: result.status === "recovery_required" ? "commit-recovery" : "",
      description: result.message || result.status,
      controls: [["Back to editor", close]]
    });
  }

  async function perform(action, data, onComplete, decision, onCancel) {
    return present(await request(action, data), onComplete, decision, onCancel);
  }

  function warning(result, onComplete, decision, onCancel) {
    let busy = false;
    const decide = async choice => {
      if (busy) return;
      busy = true;
      try {
        await perform(decision, { pending_id: result.pending_id, choice }, onComplete, decision, onCancel);
      } finally {
        busy = false;
      }
    };
    const back = () => decide("cancel");
    function display() {
      const fields = result.warnings.map(warning => {
        const item = node("div", undefined, "editor-warning");
        item.append(node("strong", warning.heading || warning.code));
        const location = [warning.path, warning.related_path].filter(Boolean).join(" · ");
        if (location) item.append(node("p", location, "path"));
        return item;
      });
      const controls = [["Cancel", back]];
      const explanation = result.advice?.response_text || result.advisory_text;
      if (explanation && decision !== "commit-decide") controls.push(["Explain warning", () => show({
        title: "Lead explanation",
        view: "warning-explanation",
        fields: [output(explanation)],
        controls: [["Back", display]],
        cancel: display
      })]);
      controls.push([decision === "commit-decide" ? "Ignore once & commit" : "Ignore once", () => decide("ignore"), "primary"]);
      show({
        title: decision === "commit-decide" ? "Commit warning" : "Review this warning",
        view: decision === "commit-decide" ? "warning" : "warning-open",
        description: decision === "commit-decide" ?
          "Your commit confirmation applies to the preview you just reviewed." :
          result.message || "Ignore once continues only this exact request.",
        fields: decision === "commit-decide" ?
          [...fields, node("p", "Ignore once continues the confirmed commit. Cancel returns to the saved changes.", "editor-dialog-description")] : fields,
        controls, cancel: back
      });
    }
    display();
  }

  function newDocument() {
    if (isDirty()) return leave("Leave the editor?", choosePart);
    choosePart();
  }

  function choosePart() {
    const parts = [...new Set(getState().manuscripts.map(path => path.split("/").slice(0, -1).join("/")))];
    const select = node("select");
    select.append(...(parts.length ? parts : ["manuscript/part-01"]).map(part => {
      const option = node("option", part);
      option.value = part;
      return option;
    }));
    const name = node("input");
    name.value = "chapter-01.md";
    name.maxLength = 240;
    show({
      title: "New manuscript",
      view: "new",
      fields: [field("Part", select), field("Filename", name)],
      controls: [
        ["Cancel", close],
        ["Create draft", () => perform("editor-new", { path: select.value + "/" + name.value.trim() }, result => {
          close();
          applyDocument(result.document, true);
        }), "primary"]
      ],
      focus: name
    });
  }

  function file() {
    const document = getDocument();
    const manuscript = document?.mode === "manuscript";
    const options = [["Open a document", documents], ["New manuscript", newDocument]];
    if (manuscript && document.sha256 && !isDirty()) {
      options.push(["Rename manuscript", () => rename(document)], ["Delete manuscript", () => remove(document)]);
    }
    options.push(["Commit status", commitStatus], ["Close editor", pauseSession]);
    show({ title: "Manuscript actions", view: "file", description: document?.path, fields: [choices(options)] });
  }

  function rename(document) {
    const input = node("input");
    const split = document.path.lastIndexOf("/");
    input.value = document.path.slice(split + 1);
    input.maxLength = 240;
    show({
      title: "Rename manuscript",
      view: "rename",
      description: document.path,
      fields: [field("New filename", input)],
      controls: [["Cancel", close], ["Rename", () => perform("editor-rename", {
        path: document.path, new_path: document.path.slice(0, split + 1) + input.value.trim(),
        expected_sha256: document.sha256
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
      }, () => { applyDocument(null); documents(); }), "primary"]]
    });
  }

  function edit(input) {
    const start = input.selectionStart;
    const end = input.selectionEnd;
    const use = handler => {
      close();
      input.focus();
      handler();
    };
    show({
      title: "Edit manuscript",
      view: "edit",
      fields: [choices([
        ["Select all", () => use(() => input.select())],
        ["Indent selection", () => use(() => {
          const offset = input.value.lastIndexOf("\n", Math.max(0, start - 1)) + 1;
          const selected = input.value.slice(offset, end);
          input.setRangeText("  " + selected.replaceAll("\n", "\n  "), offset, end, "select");
          input.dispatchEvent(new Event("input"));
        })],
        ["Clear selection", () => use(() => input.setSelectionRange(end, end))]
      ])]
    });
  }

  async function specialists() {
    const inventory = await request("editor-references");
    show({
      title: "Select a specialist",
      view: "specialist",
      fields: [choices(inventory.specialists.map(agent => [agent.label, () => {
        specialist = agent;
        element("editor-specialist").firstElementChild.textContent = agent.label;
        close();
      }]))]
    });
  }

  async function references() {
    const inventory = await request("editor-references");
    const fields = inventory.paths.map(path => {
      const line = node("label", undefined, "editor-check");
      const check = node("input");
      check.type = "checkbox";
      check.value = path;
      check.checked = sources.has(path);
      line.append(check, node("span", coreDocuments.find(item => item[1] === path)?.[0] || path));
      return line;
    });
    show({
      title: "Choose saved references",
      view: "references",
      fields,
      controls: [["Cancel", close], ["Clear all", () => {
        for (const line of fields) line.firstElementChild.checked = false;
      }], ["Apply references", () => {
        sources = new Set(fields.map(line => line.firstElementChild).filter(input => input.checked).map(input => input.value));
        element("editor-references").textContent = sources.size ? sources.size + " references selected" : "Choose references";
        close();
      }, "primary"]]
    });
  }

  async function ask() {
    const input = node("textarea");
    input.rows = 4;
    show({
      title: "Ask a specialist",
      view: "ask",
      description: specialist.label,
      fields: [field("Question", input)],
      controls: [["Cancel", close], ["Ask", () => {
        if (!input.value.trim()) return showError("Enter a question.");
        return requestAdvice("editor-ask", {
          agent_id: specialist.id, question: input.value, sources: [...sources], mode: getDocument()?.mode || null
        }, "Question in progress");
      }, "primary"]],
      focus: input
    });
  }

  function review() {
    const document = getDocument();
    if (!document?.sha256) return;
    const run = lineRange => requestAdvice("editor-review", {
      agent_id: specialist.id, path: document.path, expected_sha256: document.sha256, sources: [...sources], line_range: lineRange
    }, "Review in progress");
    show({
      title: "Review saved manuscript",
      view: "review",
      description: document.path,
      controls: [
        ["Cancel", close], ["Choose line range", () => range(run)],
        ["Review saved manuscript", () => run(null), "primary"]
      ]
    });
  }

  function range(run) {
    const start = node("input");
    const end = node("input");
    for (const input of [start, end]) { input.type = "number"; input.min = "1"; input.step = "1"; }
    start.value = end.value = "1";
    show({
      title: "Review saved lines",
      view: "range",
      fields: [field("From line", start), field("To line", end)],
      controls: [["Back", review], ["Review selected lines", () => {
        if (!start.valueAsNumber || !end.valueAsNumber || start.valueAsNumber > end.valueAsNumber) {
          return showError("Enter an increasing range of line numbers.");
        }
        return run({ start: start.valueAsNumber, end: end.valueAsNumber });
      }, "primary"]],
      focus: start
    });
  }

  async function requestAdvice(action, data, title) {
    const session = getState().session;
    show({ title, view: "progress", fields: [node("p", "Story is waiting for advice from " + specialist.label + ".")], controls: [["Back to editor", close]] });
    await perform(action, data, result => {
      if (session !== adviceSession) return;
      if (result.advice) advice.unshift(result.advice);
      close();
      renderAdvice();
    });
  }

  function renderAdvice() {
    const history = element("advice-history-results");
    if (!advice.length) {
      history.replaceChildren(node("p", "No advice in this editor yet."), node("p", "Questions use saved references. Reviews use the selected saved document or line range."));
      return;
    }
    history.replaceChildren(...advice.map(item => {
      const panel = node("article", undefined, "advice-response");
      panel.append(node("strong", item.purpose === "review" ? "Review and cited evidence" : "Advice response"), node("p", item.response_text));
      panel.append(
        button("Cited evidence", () => receipts("Advice and evidence", item.cited_sources)),
        button("Read sources", () => receipts("Sources read by the specialist", item.read_sources))
      );
      return panel;
    }));
  }

  function receipts(title, records) {
    show({ title, fields: records?.length ? records.map(item => output(
      item.path + (item.line_range ? " · " + item.line_range.start + "–" + item.line_range.end : "") +
      "\n" + (item.selected_sha256 || item.source_sha256 || "")
    )) : [node("p", "No source records.") ] });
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
    const count = node("p");
    const activePath = node("p", draft.inspected?.path || "", "path");
    const activeDiff = node("div");
    activeDiff.append(diffView(draft.prepared?.diff));
    const session = node("div", undefined, "commit-meta");
    const message = node("input");
    message.value = draft.message;
    message.placeholder = "Describe the saved changes";
    const messageField = field("Commit message", message);
    messageField.classList.add("commit-message-field");
    let browsing = false;
    let ticket = 0;
    let continueButton;
    function updateSelection() {
      count.textContent = draft.selected.size + " selected";
      for (const check of rows.querySelectorAll("input")) check.checked = draft.selected.has(check.value);
      if (continueButton) continueButton.disabled = browsing || !draft.selected.size || !message.value.trim();
    }
    async function inspect(candidate) {
      draft.inspected = candidate;
      const requestTicket = ++ticket;
      activePath.textContent = candidate.path;
      for (const name of rows.querySelectorAll("button")) name.setAttribute("aria-current", String(name.title === candidate.path));
      if (browsing) return;
      browsing = true;
      updateSelection();
      try {
        const group = candidate.rename_group;
        const paths = draft.paths.filter(item => item.path === candidate.path || (group && item.rename_group === group)).map(item => item.path);
        const prepared = await request("commit-preview", { paths, message: message.value.trim() || "Review saved changes" });
        if (!commitView || requestTicket !== ticket) return;
        draft.prepared = prepared;
        activeDiff.replaceChildren(diffView(prepared.diff));
        session.replaceChildren(...commitMeta(prepared).children);
      } finally {
        browsing = false;
        updateSelection();
        if (commitView && requestTicket !== ticket) return inspect(draft.inspected);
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
        updateSelection();
      });
      const name = button(candidate.path.split("/").at(-1), () => invoke(() => inspect(candidate)), "quiet");
      name.title = candidate.path;
      row.append(check, name, node("small", candidateLabel(candidate)));
      rows.append(row);
    }
    const bulk = node("div", undefined, "commit-selection-tools");
    bulk.append(
      button("Select all saved", () => { for (const row of draft.paths) draft.selected.add(row.path); updateSelection(); }),
      button("Clear selection", () => { draft.selected.clear(); updateSelection(); }, "quiet")
    );
    session.replaceChildren(...commitMeta(draft.prepared).children);
    const buttons = commitScreen("Review saved changes", "Choose saved changes to include in one local commit.",
      [node("h3", "Saved files"), count, rows, bulk, session],
      [node("h3", "Saved diff"), activePath, activeDiff, messageField, node("p", "Only selected saved revisions enter this commit.")],
      [["Cancel", () => { ticket++; setCommitOpen(false); }], ["Preview commit", async () => {
        if (browsing || continueButton.disabled) return;
        continueButton.disabled = true;
        draft.message = message.value.trim();
        try {
          const paths = [...draft.selected];
          const text = draft.message;
          const prepared = await request("commit-preview", { paths, message: text });
          const matches = message.value.trim() === text && paths.length === draft.selected.size && paths.every(path => draft.selected.has(path));
          if (commitView && continueButton.isConnected && matches) commitPreview(prepared, draft);
        } finally {
          if (continueButton.isConnected) updateSelection();
        }
      }, "primary"]]);
    continueButton = buttons[1];
    message.addEventListener("input", () => { draft.message = message.value; updateSelection(); });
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
    const remaining = draft.paths.length - prepared.paths.length;
    const actions = commitScreen("Confirm local commit", "Confirm the selected paths, message and exact diff.",
      [node("h3", "Selected files"), node("p", prepared.paths.length + " selected · " + remaining + " left in worktree"), rows, commitMeta(prepared)],
      [node("h3", "Exact diff"), node("p", prepared.paths.map(item => item.path).join(" · "), "path"), diffView(prepared.diff), messageField],
      [["Back", back], ["Confirm local commit", async () => {
        if (busy) return;
        busy = true;
        actions[0].disabled = actions[1].disabled = true;
        const complete = result => show({
          title: "Local commit created",
          view: "commit-done",
          description: result.message,
          controls: [["Commit status", commitStatus], ["Done", close, "primary"]]
        });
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

  async function commitStatus() {
    const { outcome } = await request("commit-status");
    show({
      title: outcome?.settlement_required ? "Commit needs inspection" : "Commit status",
      view: outcome?.settlement_required ? "commit-recovery" : "commit-status",
      fields: outcome ? [output([outcome.state, outcome.commit_id, outcome.preview_id].filter(Boolean).join("\n"))] : [],
      controls: [["Back to editor", close]]
    });
  }

  function help() {
    show({
      title: "Writing and editor help",
      view: "editor-help",
      fields: [node("p", "Choose a document, write in the editor, or open Source and Preview. Save uses the current document revision. Review saved changes opens the local Git commit flow.")],
      controls: [["Back to editor", close]]
    });
  }

  return {
    reset, close, closeWindow, documents, documentSelector: () => documents(true), sessions, preview, leave, perform, newDocument, file, edit,
    specialists, references, ask, review, commits, help, pause: pauseSession, committing: () => commitView, showingDecision: () => dialog.open && Boolean(cancelAction)
  };
}
