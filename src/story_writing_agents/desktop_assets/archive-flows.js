"use strict";

function createStoryArchive({ request, button, report, chooseWorkspace, openWorkspace }) {
  const view = document.getElementById("archive-view");
  const rail = element("aside", undefined, "archive-rail");
  rail.setAttribute("aria-label", "Archived sessions");
  const pane = element("section", undefined, "archive-pane");
  pane.setAttribute("aria-labelledby", "archive-heading");
  view.append(rail, pane);

  const footer = element("footer", undefined, "archive-footer");
  footer.hidden = true;
  footer.append(
    element("span", "Schema v2 · Read-only source"),
    element("span", "Original event IDs and sequences")
  );
  view.after(footer);

  const dialog = element("dialog");
  dialog.id = "archive-dialog";
  dialog.setAttribute("aria-labelledby", "archive-dialog-title");
  const title = element("h2");
  title.id = "archive-dialog-title";
  const description = element("p", undefined, "archive-dialog-description");
  const content = element("div", undefined, "archive-dialog-content");
  const error = element("p", undefined, "archive-dialog-error error");
  error.setAttribute("role", "alert");
  const actions = element("div", undefined, "archive-dialog-actions");
  dialog.append(title, description, content, error, actions);
  document.body.append(dialog);

  let state;
  let source;
  let sessions = [];
  let activeSession;
  let transcript;
  let filter = "";
  let includeArchived = false;
  let search;
  let matchLimit = 50;
  let loading = false;
  let busy = false;
  let version = 0;
  let cancelDialog;
  let draft;

  function element(tag, label, className) {
    const node = document.createElement(tag);
    if (label !== undefined) node.textContent = label;
    if (className) node.className = className;
    return node;
  }

  function invoke(run) {
    if (busy) return;
    const before = version;
    busy = true;
    showError("");
    return Promise.resolve().then(run).catch(problem => {
      if (version !== before) return;
      if (dialog.open) showError(problem.message);
      else report(problem.message);
    }).finally(() => { busy = false; });
  }

  function control(label, run, style) {
    return button(label, () => invoke(run), style);
  }

  function field(label, value, { type = "text", id, max } = {}) {
    const input = element("input", undefined, "archive-field");
    input.id = id;
    input.type = type;
    input.value = value;
    input.spellcheck = false;
    if (type === "number") {
      input.min = "1";
      if (max) input.max = String(max);
      input.step = "1";
    }
    return labeled(label, input);
  }

  function labeled(label, input) {
    const group = element("div", undefined, "archive-field-group");
    const caption = element("label", label, "eyebrow");
    caption.htmlFor = input.id;
    group.append(caption, input);
    return { group, input };
  }

  function selector(label, run) {
    const choice = control("", run, "selector");
    const text = element("span", label);
    text.title = label;
    const chevron = element("span", "⌄", "chevron");
    chevron.setAttribute("aria-hidden", "true");
    choice.append(text, chevron);
    return choice;
  }

  function showError(message) {
    error.textContent = message;
    error.hidden = !message;
  }

  function dismiss() {
    cancelDialog = undefined;
    if (dialog.open) dialog.close();
  }

  function showDialog({ name, heading, caption, fields, controls, cancel = dismiss, focus }) {
    dialog.dataset.view = name;
    title.textContent = heading;
    description.textContent = caption;
    description.hidden = !caption;
    content.replaceChildren(...fields);
    actions.replaceChildren(...controls.map(({ label, run, style, disabled, shortcut }) => {
      const choice = control(label, run, style);
      choice.disabled = Boolean(disabled);
      if (shortcut || run === cancel) choice.setAttribute("aria-keyshortcuts", shortcut || "Escape");
      return choice;
    }));
    cancelDialog = cancel;
    showError("");
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
    (focus || actions.firstElementChild)?.focus({ preventScroll: true });
  }

  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    if (cancelDialog) invoke(cancelDialog);
  });

  function close() {
    version++;
    source = undefined;
    state = undefined;
    draft = undefined;
    footer.hidden = true;
    dismiss();
  }

  async function loadArchive() {
    const before = version;
    try {
      const info = await request("archive-list");
      if (before !== version) return;
      sessions = info.sessions;
      activeSession = sessions[0]?.id;
    } catch (problem) {
      if (before === version) report(problem.message);
    } finally {
      if (before === version) {
        loading = false;
        render();
      }
    }
  }

  function update(current) {
    state = current;
    if (source === state.workspace.path) return;
    version++;
    source = state.workspace.path;
    footer.hidden = false;
    sessions = [];
    activeSession = undefined;
    transcript = undefined;
    filter = "";
    includeArchived = false;
    search = undefined;
    matchLimit = 50;
    draft = undefined;
    dismiss();
    loading = true;
    render();
    loadArchive();
  }

  function conversation(session, id) {
    return sessions.find(item => item.id === session)?.conversations.find(item => item.id === id);
  }

  function selectSession(id) {
    activeSession = id;
    transcript = undefined;
    search = undefined;
    render();
  }

  function restoreFocus(query) {
    view.querySelector(query)?.focus({ preventScroll: true });
  }

  function renderRail() {
    const path = element("p", source, "path");
    const navigation = element("nav", undefined, "archive-session-list");
    navigation.setAttribute("aria-label", "Sessions");
    for (const item of sessions) {
      const choice = control(item.id, () => {
        selectSession(item.id);
        restoreFocus('[aria-current="true"]');
      });
      if (item.id === activeSession) choice.setAttribute("aria-current", "true");
      navigation.append(choice);
    }
    const back = control("Back to v3 workspace", () => {
      const target = state.workspace.returnPath;
      return target ? openWorkspace(target) : chooseWorkspace();
    }, "archive-back-workspace");
    rail.replaceChildren(
      element("p", "Archived workspace", "eyebrow"),
      path,
      element("p", "Sessions", "eyebrow archive-session-label"),
      navigation,
      back
    );
  }

  function render() {
    renderRail();
    const heading = element("h2", transcript ? "Conversation transcript" : "Archived conversations");
    heading.id = "archive-heading";
    const readOnly = element("span", "Read only", "archive-read-only");
    const header = element("div", undefined, "archive-heading");
    const utilities = element("div", undefined, "archive-utilities");

    const exportButton = control("Export…", () => showExport(), "archive-export");
    const copyButton = control("Copy Markdown…", beginCopy, "quiet archive-copy");
    exportButton.disabled = loading;
    copyButton.disabled = loading;
    utilities.append(exportButton, copyButton);
    header.append(heading, readOnly, utilities);

    const summary = transcript ? element(
      "p", `${transcript.session} / ${transcript.id} · ${transcript.subject}`, "archive-description path"
    ) : element(
      "p", "Browse original v2 records by session, conversation or search term.", "archive-description"
    );
    pane.classList.toggle("archive-transcript", Boolean(transcript));
    pane.replaceChildren(header, summary);
    if (transcript) renderTranscript();
    else renderConversations();
  }

  function renderConversations() {
    const filters = element("div", undefined, "archive-filters");
    const find = control("", () => showFind(false), "archive-find");
    find.append(element("span", search?.query || filter || "Find a conversation…"));
    const toggle = control("Include archived", () => {
      includeArchived = !includeArchived;
      render();
      restoreFocus(".archive-inclusion");
    }, "quiet archive-inclusion");
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", String(includeArchived));
    const track = element("span", undefined, "switch");
    track.setAttribute("aria-hidden", "true");
    toggle.append(track);
    filters.append(find, toggle, control("Search records", () => showFind(true)));
    pane.append(filters);

    const list = element("div", undefined, "archive-conversation-list");
    if (search) {
      const count = search.matches.length;
      const matches = element(
        "p", `${count} ${count === 1 ? "record matches" : "records match"} “${search.query}”`,
        "archive-match-count"
      );
      matches.setAttribute("role", "status");
      list.append(matches);
      for (const hit of search.matches) {
        const subject = conversation(hit.session, hit.conversation)?.subject || hit.conversation;
        list.append(conversationCard(
          `${subject} · Event #${hit.sequence}`,
          `${hit.session} / ${hit.conversation} · Match in saved event`,
          "Read match",
          () => readTranscript(hit.session, hit.conversation, "from", hit.sequence)
        ));
      }
    } else {
      const selected = sessions.find(item => item.id === activeSession);
      const needle = filter.toLowerCase();
      for (const item of selected?.conversations || []) {
        const archived = item.status === "archived";
        if (archived && !includeArchived) continue;
        const identity = `${activeSession} / ${item.id}`;
        if (needle && !`${identity} ${item.subject} ${item.status}`.toLowerCase().includes(needle)
          && !`${activeSession}/${item.id}`.toLowerCase().includes(needle)) continue;
        const duplicate = sessions.some(session => session.id !== activeSession
          && session.conversations.some(other => other.id === item.id));
        const count = item.event_count;
        const detail = archived ? "Archived" : duplicate && selected !== sessions[0]
          ? "Duplicate ID in another session" : `${count} ${count === 1 ? "event" : "events"}`;
        list.append(conversationCard(
          item.subject || item.id,
          `${identity} · ${detail}`,
          "Open transcript",
          () => readTranscript(activeSession, item.id)
        ));
      }
      if (!list.childElementCount) {
        list.append(element("p", loading ? "Loading archived conversations…" : "No archived conversations match."));
      }
    }
    pane.append(list);
    if (includeArchived && !search) {
      pane.append(element("p", "Archived conversations appear in this list.", "archive-list-note"));
    }
  }

  function conversationCard(heading, details, label, run) {
    const card = element("article", undefined, "archive-conversation");
    const description = element("div");
    description.append(element("h3", heading), element("p", details));
    card.append(description, control(label, run));
    return card;
  }

  async function readTranscript(session, id, mode = "all", value = null, range) {
    const before = version;
    const { events } = await request("archive-read", { session, conversation: id, mode, value });
    if (version !== before) return;
    const selected = conversation(session, id);
    activeSession = session;
    transcript = {
      session, id, status: selected?.status, subject: selected?.subject || id, mode, value, events,
      count: range?.count ?? (mode === "last" ? value : 1),
      start: range?.start ?? (mode === "from" ? value : events[0]?.sequence ?? 1)
    };
    dismiss();
    render();
    restoreFocus(".archive-range-control");
  }

  function renderTranscript() {
    const { mode, value, events, status } = transcript;
    const ranges = element("div", undefined, "archive-range-controls");
    const range = selector({
      all: "All records", from: "Start from sequence", last: "Last N events"
    }[mode], showRange);
    range.classList.add("archive-range-control");
    ranges.append(range, control("Back to conversations", backToConversations));
    const list = element("div", undefined, "archive-event-list");
    for (const event of events) list.append(eventCard(event, status));
    if (!events.length) list.append(element("p", "No archived records in this transcript range."));
    pane.append(ranges, list);
    if (mode !== "all") {
      const count = `${events.length} ${events.length === 1 ? "event" : "events"}`;
      let text = `Showing ${count} starting at sequence ${value}.`;
      if (mode === "last") text = events.length === 1
        ? "Showing the last event in the conversation." : `Showing the last ${count} in the conversation.`;
      pane.append(element("p", text, "archive-transcript-note"));
    }
  }

  function eventCard(event, status) {
    const card = element("article", undefined, "archive-event");
    const details = element("div");
    const sender = event.sender.agent || event.sender.kind;
    const kind = event.kind.replaceAll("_", " ");
    const label = event.requires_inspection ? "Requires inspection" : status === "archived" ? "Archived" : "Recorded";
    details.append(
      element("h3", `${sender.charAt(0).toUpperCase()}${sender.slice(1)} · ${kind}`),
      element("p", `Original event ID ${event.event_id} · ${label}`, "archive-event-meta")
    );
    for (const field of event.fields) {
      const line = element("p", field.text, "archive-event-field");
      line.title = field.key;
      details.append(line);
    }
    card.append(element("span", `#${event.sequence}`, "path"), details);
    return card;
  }

  function backToConversations() {
    transcript = undefined;
    dismiss();
    render();
    restoreFocus(".archive-find");
  }

  function positiveInteger(input, label, max = Number.MAX_SAFE_INTEGER) {
    const number = Number(input.value);
    if (!/^[0-9]+$/.test(input.value) || !Number.isSafeInteger(number) || number < 1 || number > max) {
      throw new Error(`${label} must be a whole number between 1 and ${max}.`);
    }
    return number;
  }

  function showFind(records) {
    const keyword = field("Search", search?.query || filter, { id: "archive-keyword" });
    const max = field("Maximum record matches", matchLimit, {
      id: "archive-max-matches", type: "number", max: 200
    });
    const hint = element("span", "·  1–200", "archive-limit-hint");
    hint.id = "archive-limit-hint";
    max.input.setAttribute("aria-describedby", hint.id);
    max.group.append(hint);
    async function submitSearch() {
      const query = keyword.input.value.trim();
      if (!query) throw new Error("Enter a word or phrase to search saved records.");
      const limit = positiveInteger(max.input, "Maximum record matches", 200);
      const before = version;
      const { matches } = await request("archive-search", { query, limit });
      if (version !== before) return;
      matchLimit = limit;
      search = { query, matches };
      dismiss();
      render();
      restoreFocus(".archive-find");
    }
    function submitFind() {
      filter = keyword.input.value.trim();
      search = undefined;
      dismiss();
      render();
      restoreFocus(".archive-find");
    }
    keyword.input.addEventListener("keydown", event => {
      if (event.key !== "Enter" || event.isComposing || event.keyCode === 229 || event.repeat) return;
      event.preventDefault();
      invoke(records ? submitSearch : submitFind);
    });
    showDialog({
      name: "find",
      heading: "Find in v2 archive",
      caption: "Search conversation titles or the original record fields.",
      fields: [keyword.group, max.group],
      controls: [
        { label: "Cancel", run: dismiss },
        { label: "Find conversations", run: submitFind },
        { label: "Search records", run: submitSearch, style: "primary" }
      ],
      focus: keyword.input
    });
  }

  function showRange() {
    const { session, id, count, start } = transcript;
    const chooseConversation = selector(`${session} / ${id}`, backToConversations);
    const last = field("Count", count, { id: "archive-count", type: "number" });
    const from = field("Start at sequence", start, { id: "archive-start", type: "number" });
    const columns = element("div", undefined, "archive-range-fields");
    columns.append(last.group, from.group);
    const retain = (input, previous) => input.validity.valid && Number.isSafeInteger(input.valueAsNumber)
      ? input.valueAsNumber : previous;
    const all = () => readTranscript(session, id, "all", null, {
      count: retain(last.input, count), start: retain(from.input, start)
    });
    const selectLast = () => {
      const n = positiveInteger(last.input, "Count");
      return readTranscript(session, id, "last", n, { count: n, start: retain(from.input, start) });
    };
    const selectFrom = () => {
      const seq = positiveInteger(from.input, "Start sequence");
      return readTranscript(session, id, "from", seq, { count: retain(last.input, count), start: seq });
    };
    showDialog({
      name: "range",
      heading: "Transcript range",
      caption: "Use original v2 event sequence numbers.",
      fields: [chooseConversation, columns],
      controls: [
        { label: "All records", run: all },
        { label: count === 1 ? "Show last 1 event" : `Show last ${count} events`, run: selectLast },
        { label: `Read from sequence ${start}`, run: selectFrom, style: "primary" }
      ]
    });
    last.input.addEventListener("input", () => {
      const value = last.input.value;
      actions.children[1].textContent = value === "1" ? "Show last 1 event" :
        value ? `Show last ${value} events` : "Show last N events";
    });
    from.input.addEventListener("input", () => {
      actions.children[2].textContent = from.input.value ? `Read from sequence ${from.input.value}` : "Read from sequence";
    });
  }

  function showExport(destination) {
    const choose = control(destination || "Choose a new export file…", async () => {
      const before = version;
      const result = await request("choose-export", { path: destination || source + ".jsonl" });
      if (version === before && result?.path) showExport(result.path);
    }, "archive-export-path");
    choose.id = "archive-export-destination";
    const file = labeled("Destination file", choose);
    showDialog({
      name: "export",
      heading: "Export v2 archive",
      caption: "Choose a new file in an existing folder outside the source workspace.",
      fields: [file.group, element("p", "The exported bytes retain the original archive data.", "archive-guidance")],
      controls: [
        { label: "Cancel", run: dismiss },
        { label: "Export archive", disabled: !destination, style: "primary", run: async () => {
          const before = version;
          const receipt = await request("archive-export", { destination });
          if (version === before) exportReceipt(receipt);
        } }
      ]
    });
  }

  function successBox(heading, message) {
    const summary = element("div", undefined, "archive-success");
    summary.append(element("strong", heading), element("p", message));
    return summary;
  }

  function exportReceipt(receipt) {
    showDialog({
      name: "exported",
      heading: "Archive exported",
      caption: receipt.path,
      fields: [
        successBox("Export complete", "The export receipt includes its full SHA-256."),
        element("p", `SHA-256 ${receipt.sha256}`, "path archive-digest")
      ],
      controls: [{ label: "Close", run: dismiss }]
    });
  }

  function documentName(path) {
    return path.replace(/^manuscript\//, "").replace(/\.md$/, "").split("/").map(segment => {
      const text = segment.replaceAll("_", " ").replaceAll("-", " ");
      return text.charAt(0).toUpperCase() + text.slice(1);
    }).join(" / ");
  }

  async function beginCopy() {
    const before = version;
    const { paths } = await request("archive-copy-sources");
    if (version !== before) return;
    const initial = paths.find(path => path.startsWith("manuscript/")) || paths[0];
    draft = { paths, source: initial, destination: initial || "", workspace: undefined, session: undefined };
    copyForm();
    if (state.workspace.returnPath) {
      try {
        await setCopyWorkspace(state.workspace.returnPath);
      } catch (problem) {
        if (version === before) showError(problem.message);
      }
    }
  }

  async function setCopyWorkspace(path) {
    const pending = draft;
    const workspace = await request("archive-copy-sessions", { path });
    if (draft !== pending) return;
    draft.workspace = workspace;
    draft.session = workspace.sessions.find(session => session.ready)?.name;
    copyForm();
  }

  async function cancelCopy() {
    await request("archive-copy-cancel");
    draft = undefined;
    dismiss();
  }

  function copyForm() {
    const path = field("Destination Markdown path", draft.destination, { id: "archive-copy-target" });
    const sourceChoice = selector(draft.source ? documentName(draft.source) : "Choose saved Markdown", pickSource);
    sourceChoice.id = "archive-copy-source";
    const workspaceChoice = selector(draft.workspace?.name || "Choose a v3 workspace", pickWorkspace);
    workspaceChoice.id = "archive-copy-workspace";
    const sessionChoice = selector(draft.session || "Choose a writing session", pickSession);
    sessionChoice.id = "archive-copy-session";
    sessionChoice.disabled = !draft.workspace;
    const columns = element("div", undefined, "archive-copy-fields");
    columns.append(labeled("V3 workspace", workspaceChoice).group, labeled("Destination session", sessionChoice).group);
    const selectable = Boolean(draft.source && draft.workspace && draft.session);
    showDialog({
      name: "copy",
      heading: "Copy saved Markdown to v3",
      caption: "Story copies the selected saved text into the destination you choose.",
      fields: [
        labeled("V2 source document", sourceChoice).group,
        columns,
        path.group,
        element("p", "Use a new manuscript or an empty core document.", "archive-guidance")
      ],
      controls: [
        { label: "Cancel", run: cancelCopy },
        { label: "Review copy", run: reviewCopy, style: "primary", disabled: !selectable || !draft.destination.trim() }
      ],
      cancel: cancelCopy
    });
    path.input.addEventListener("input", () => {
      draft.destination = path.input.value;
      actions.lastElementChild.disabled = !selectable || !draft.destination.trim();
    });
  }

  function copyPicker(heading, choices) {
    const list = element("div", undefined, "archive-picker-list");
    for (const item of choices) {
      const choice = control(item.label, item.run, item.selected ? "archive-selected" : "quiet");
      if (item.selected) choice.setAttribute("aria-current", "true");
      choice.disabled = Boolean(item.disabled);
      if (item.path) choice.title = item.path;
      list.append(choice);
    }
    if (!choices.length) list.append(element("p", "No choices are available."));
    showDialog({
      name: "copy-picker",
      heading,
      caption: "Select a destination or source for this copy.",
      fields: [list],
      controls: [{ label: "Cancel", run: copyForm }],
      cancel: copyForm
    });
  }

  function pickSource() {
    copyPicker("Select saved v2 Markdown", draft.paths.map(path => ({
      label: documentName(path), path, selected: path === draft.source,
      run: () => {
        if (!draft.destination || draft.destination === draft.source) draft.destination = path;
        draft.source = path;
        copyForm();
      }
    })));
  }

  function pickWorkspace() {
    const known = new Map(
      (state.workspace.locations || []).filter(entry => entry.kind === "writing").map(entry => [entry.path, entry])
    );
    if (draft.workspace && !known.has(draft.workspace.path)) known.set(draft.workspace.path, draft.workspace);
    const choices = [...known.values()].map(workspace => ({
      label: workspace.name, path: workspace.path, selected: workspace.path === draft.workspace?.path,
      run: () => setCopyWorkspace(workspace.path)
    }));
    choices.push({
      label: "Choose another folder…",
      run: async () => {
        const result = await request("choose-folder", { path: draft.workspace?.path || state.workspace.returnPath || source });
        if (result?.path) await setCopyWorkspace(result.path);
      }
    });
    copyPicker("Select a v3 workspace", choices);
  }

  function pickSession() {
    copyPicker("Select a v3 writing session", draft.workspace.sessions.map(session => ({
      label: session.name, selected: session.name === draft.session, disabled: !session.ready,
      run: () => { draft.session = session.name; copyForm(); }
    })));
  }

  async function reviewCopy() {
    const pending = draft;
    const preview = await request("archive-copy-preview", {
      source: pending.source, workspace: pending.workspace.path, session: pending.session,
      destination: pending.destination.trim()
    });
    if (draft !== pending) return;
    const paths = element("div", undefined, "archive-copy-paths path");
    paths.append(
      element("p", `V2 · ${preview.source}`),
      element("p", `V3 · ${preview.target}`)
    );
    const back = async () => {
      await request("archive-copy-cancel");
      if (draft === pending) copyForm();
    };
    showDialog({
      name: "copy-check",
      heading: "Confirm Markdown copy",
      caption: preview.destination.startsWith("manuscript/")
        ? "The destination is an absent v3 manuscript and is eligible for Save."
        : "The destination is an empty v3 core document and is eligible for Save.",
      fields: [paths, element("p", `Destination session · ${preview.session}`, "archive-guidance")],
      controls: [
        { label: "Back", run: back },
        { label: "Confirm copy to v3", style: "primary", shortcut: "F9", run: async () => {
          const result = await request("archive-copy-confirm", { token: preview.token });
          if (draft === pending) receiveCopy(result, preview);
        } }
      ],
      cancel: back
    });
  }

  function receiveCopy(result, preview) {
    if (result.status === "completed") {
      draft = undefined;
      copyReceipt(result);
    } else if (result.status === "warning" || result.status === "awaiting_decision") {
      copyWarning(result, preview);
    } else if (result.status === "canceled" || result.status === "cancelled") {
      copyForm();
    } else {
      throw new Error(result.message || "Story could not save the archive copy.");
    }
  }

  function copyWarning(result, preview) {
    const list = element("div", undefined, "archive-copy-warnings");
    for (const warning of result.warnings) {
      const card = element("div", undefined, "archive-copy-warning");
      const reason = warning.code.replaceAll("_", " ");
      const location = warning.line == null ? warning.path : `${warning.path}:${warning.line}`;
      card.append(
        element("strong", [reason, warning.heading].filter(Boolean).join(" · ")),
        element("p", [location, warning.related_path].filter(Boolean).join(" · "), "path")
      );
      list.append(card);
    }
    if (result.advisory_text) list.append(element("p", result.advisory_text));
    const decide = async choice => {
      const pending = draft;
      try {
        const response = await request("archive-copy-decide", { token: result.token, choice });
        if (draft === pending) receiveCopy(response, preview);
      } catch (problem) {
        if (draft !== pending) return;
        await request("archive-copy-cancel");
        if (draft === pending) {
          copyForm();
          showError(problem.message);
        }
      }
    };
    showDialog({
      name: "copy-warning",
      heading: "Review this warning",
      caption: `Ignore once continues this copy to ${preview.target}.`,
      fields: [list],
      controls: [
        { label: "Cancel", run: () => decide("cancel") },
        { label: "Ignore once", style: "primary", run: () => decide("ignore") }
      ],
      cancel: () => decide("cancel")
    });
  }

  function copyReceipt(receipt) {
    showDialog({
      name: "copied",
      heading: "Markdown copied to v3",
      caption: "The archive is still available at its original location.",
      fields: [successBox(`Saved to ${receipt.session}`, receipt.destination)],
      controls: [
        { label: "Return to archive", run: dismiss },
        { label: "Open v3 workspace", style: "primary", run: async () => {
          await openWorkspace(receipt.workspace);
          dismiss();
        } }
      ]
    });
  }

  return { update, close };
}
