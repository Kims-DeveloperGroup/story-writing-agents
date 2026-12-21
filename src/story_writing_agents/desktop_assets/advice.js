"use strict";

function createAdvicePanel({ element, button, request, getDocument, openDocument, documentName,
  captureFocus, focusWriter, reveal, visible, updateControls, clearHistoryWarning }) {
  const rail = element("editor-advice");
  const panel = element("advice-panel");
  const fields = element("advice-panel-fields");
  const actions = element("advice-panel-actions");
  const error = element("advice-panel-error");
  const scroll = panel.querySelector(".advice-panel-scroll");
  const panelWarning = element("advice-panel-history-warning");
  const readyWarning = element("advice-ready-history-warning");
  let operationWarnings = [];
  let warningConversationId = null;
  let warningRequestId = null;
  let warningResultCompleted = false;
  let moreReturn;
  let moreRequestKey;
  let attachment = 0;
  let revision = 0;
  let writerFocus;
  let panelFocus;
  let selected;
  let references;
  const composer = element("advice-composer");
  const requests = new Map();
  const decidingIds = new Set();
  const inProgress = item => ["sending", "waiting", "awaiting_decision"].includes(item.state);
  const keyFor = (path, agent, conversation) => conversation ? "conversation:" + conversation : JSON.stringify([path, agent]);
  const keyOf = item => keyFor(item.document_path, item.agent_id, item.conversation_id);
  const laneRequests = key => [...requests.values()].filter(item => keyOf(item) === key);
  const activeRequest = key => laneRequests(key).find(inProgress);
  let laneView;
  let pollTimer;
  let polling = false;
  let hydrated = false;
  let hydration;
  let provisional = 0;
  let readySignature;
  let updateSubmit;

  function node(tag, text, style) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (style) item.className = style;
    return item;
  }

  const eyebrow = text => node("p", text, "advice-caption");
  const note = text => node("p", text, "advice-note");
  const rangeLabel = range => range ? "Lines " + range.start + "–" + range.end : "Whole document";
  const shortRevision = sha => sha?.slice(0, 7) || "Unavailable";
  const nameOf = path => coreDocuments.find(item => item[1] === path)?.[0] || documentName(path);
  function specialistLabel(id, fallback) {
    const labels = { execution_specialist: "Execution Specialist", plot_architect: "Plot Architect", character_custodian: "Character Custodian" };
    return labels[id] || fallback;
  }

  function detail(label, value) {
    const group = node("div", undefined, "advice-detail");
    group.append(node("span", label), node("strong", value));
    return group;
  }

  function control(label, run, key, style = "") {
    const item = button(label, () => {
      if (item.disabled || !item.isConnected) return;
      const owner = attachment;
      const shown = revision;
      Promise.resolve().then(run).catch(problem => {
        if (owner === attachment && shown === revision) message(problem.message);
      });
    }, style);
    if (key) item.setAttribute("aria-keyshortcuts", key);
    return item;
  }

  function option(label, run, key, pressed) {
    const row = control(label, run, key, "advice-option");
    if (pressed !== undefined) row.setAttribute("aria-pressed", String(pressed));
    return row;
  }

  function field(label, input) {
    const wrapper = node("label", undefined, "advice-field");
    wrapper.append(node("span", label), input);
    return wrapper;
  }

  function message(text) {
    error.textContent = text || "";
    error.hidden = !text;
  }

  function renderHistoryWarning(text) {
    readyWarning.textContent = operationWarnings.join(" ");
    readyWarning.hidden = !readyWarning.textContent;
    const resultView = ["advice-warning", "advice-error"].includes(rail.dataset.view);
    const current = text ?? (resultView ? operationWarnings.join(" ") : "");
    panelWarning.textContent = current;
    panelWarning.hidden = !current || rail.dataset.view?.startsWith("history-");
  }

  function showHistoryWarning(text) {
    operationWarnings = text ? [text] : [];
    warningConversationId = null;
    warningRequestId = null;
    warningResultCompleted = false;
    renderHistoryWarning();
  }

  function collectHistoryWarnings(result) {
    const warnings = result.history_warnings || result.historyWarnings || [];
    for (const warning of warnings) {
      const stage = { workflow_advice: "Lead explanation", ask: "Ask", review: "Review" }[warning.activity];
      const text = stage ? stage + ": " + warning.message : warning.message;
      if (text && !operationWarnings.includes(text)) operationWarnings.push(text);
    }
    const fallback = result.history_warning || result.historyWarning;
    if (!warnings.length && fallback && !operationWarnings.includes(fallback)) operationWarnings.push(fallback);
    renderHistoryWarning();
  }

  function ready(restore = true) {
    laneView = undefined;
    composer.hidden = true;
    composer.replaceChildren();
    revision++;
    updateSubmit = undefined;
    panel.hidden = true;
    delete rail.dataset.view;
    renderHistoryWarning();
    fields.replaceChildren();
    actions.replaceChildren();
    panelFocus = undefined;
    if (restore) (writerFocus || focusWriter)();
    writerFocus = undefined;
  }

  function page({ view, title, items = [], back = ready, backLabel = "Back", primary, focus, skipFocus = false }) {
    laneView = undefined;
    composer.hidden = true;
    composer.replaceChildren();
    if (panel.hidden) {
      writerFocus = captureFocus() || writerFocus || focusWriter;
      reveal();
    }
    revision++;
    updateSubmit = undefined;
    rail.dataset.view = view;
    panel.hidden = false;
    element("advice-panel-title").textContent = title;
    fields.replaceChildren(...items);
    message("");
    const goBack = control(backLabel, back, "Escape");
    actions.replaceChildren(goBack);
    if (primary) {
      const [label, run, disabled] = primary;
      const commit = control(label, run, "F9", "primary");
      commit.disabled = Boolean(disabled);
      actions.append(commit);
    }
    scroll.scrollTop = 0;
    renderHistoryWarning();
    panelFocus = focus || fields.querySelector("button:not(:disabled), input, textarea") || goBack;
    if (!skipFocus && visible() && !document.querySelector("dialog:modal")) focusControl(panelFocus);
    return actions.lastElementChild;
  }

  function markField(control) {
    if (control.matches("input, textarea")) control.dataset.fieldFocus = "true";
  }

  function focusControl(control) {
    control.focus({ preventScroll: true });
    if (document.activeElement === control) markField(control);
  }

  panel.addEventListener("focusin", event => {
    panelFocus = event.target;
    markField(panelFocus);
  });
  panel.addEventListener("focusout", event => { delete event.target.dataset.fieldFocus; });

  function suspend() {
    if (panel.hidden) return;
    (writerFocus || focusWriter)();
  }

  function resume(restore) {
    if (panel.hidden) return false;
    if (restore) writerFocus = restore;
    if (panelFocus?.isConnected) focusControl(panelFocus);
    return true;
  }

  async function load(view, title, back, operation, draw) {
    page({ view, title, items: [note("Loading…")], back });
    const shown = revision;
    try {
      const data = await operation();
      if (shown === revision) draw(data);
    } catch (problem) {
      if (shown === revision) message(problem.message);
    }
  }

  function refCount() {
    const n = references.size;
    return n ? n + " saved reference" + (n === 1 ? "" : "s") + " selected." : "No references selected.";
  }

  function updateReady() {
    element("editor-specialist").textContent = selected.label;
    element("editor-references").textContent = references.size ? refCount().replace(/\.$/, "") : "No references selected";
    const list = element("advice-history-results");
    const path = getDocument()?.path;
    const key = keyFor(path, selected.id, null);
    const records = laneRequests(key);
    const signature = JSON.stringify([key, records.map(item => [item.request_id, item.state])]);
    if (signature === readySignature) return;
    readySignature = signature;
    if (!records.length) {
      list.replaceChildren(note("No advice in this editor yet."),
        note("Questions use saved references. Reviews use the selected saved document or line range."));
      return;
    }
    const pending = activeRequest(key);
    list.replaceChildren(option(pending ? "Return to request · " + pendingLabel(pending) : "Open conversation",
      () => showLane({ key, path, expert: selected })));
  }

  function reset() {
    attachment++;
    clearTimeout(pollTimer);
    requests.clear();
    decidingIds.clear();
    polling = false;
    readySignature = undefined;
    selected = { id: "execution_specialist", label: "Execution Specialist" };
    references = new Set();
    moreReturn = moreRequestKey = undefined;
    showHistoryWarning("");
    ready(false);
    updateReady();
  }

  function hydrateRequests() {
    if (hydrated) return Promise.resolve();
    if (hydration) return hydration;
    const owner = attachment;
    hydration = request("editor-advice-list").then(result => {
      if (owner !== attachment) return;
      for (const item of result.requests || []) {
        if (!requests.has(item.request_id)) requests.set(item.request_id, item);
      }
      hydrated = true;
      updateReady();
      schedulePoll();
    }).finally(() => {
      if (owner === attachment) hydration = undefined;
    });
    return hydration;
  }

  function withRequests(run) {
    return (...args) => {
      if (hydrated) return run(...args);
      const owner = attachment;
      const path = getDocument()?.path;
      const shown = revision;
      return hydrateRequests().then(() => {
        if (owner === attachment && shown === revision && path === getDocument()?.path) return run(...args);
      }).catch(problem => {
        if (owner === attachment && shown === revision) message(problem.message);
      });
    };
  }

  function pickSpecialist(back = ready, current = selected, choose = expert => {
    selected = expert;
    updateReady();
    const path = getDocument()?.path;
    const key = keyFor(path, selected.id, null);
    if (laneRequests(key).length) showLane({ key, path, expert: selected });
    else back();
  }) {
    const title = back === ready ? "Select a specialist" : "Choose a specialist";
    return load("specialist", title, back, () => request("editor-references"), inventory => {
      const specialists = inventory.specialists.map(expert => ({ ...expert, label: specialistLabel(expert.id, expert.label) })).sort((a, b) =>
        Number(b.id === "execution_specialist") - Number(a.id === "execution_specialist"));
      const items = specialists.map(expert => option(expert.label, () => choose(expert), undefined, current.id === expert.id));
      if (back === ready) items.unshift(note("One specialist receives each question or review."));
      page({ view: "specialist", title, items, back });
    });
  }

  function pickReferences(back = ready) {
    return load("references", "Choose references", back, () => request("editor-references"), inventory => {
      const chosen = new Set([...references].filter(path => inventory.paths.includes(path)));
      const summary = note("");
      const rows = inventory.paths.map(path => {
        const row = option(nameOf(path), () => {
          if (chosen.has(path)) chosen.delete(path);
          else chosen.add(path);
          row.setAttribute("aria-checked", String(chosen.has(path)));
          refresh();
        });
        row.setAttribute("role", "checkbox");
        row.setAttribute("aria-checked", String(chosen.has(path)));
        row.title = path;
        return row;
      });
      const apply = page({ view: "references", title: "Choose references",
        items: [eyebrow("Saved documents"), ...rows, summary], back, primary: ["Use references", () => {
          references = chosen;
          updateReady();
          back();
        }] });
      function refresh() {
        const n = chosen.size;
        summary.textContent = n ? n + " saved file" + (n === 1 ? "" : "s") + " selected." : "No additional files will be sent.";
        apply.textContent = n ? "Use " + n + " reference" + (n === 1 ? "" : "s") : "Use no references";
      }
      refresh();
    });
  }

  function ask(thread, retry, initialText = "") {
    const target = thread?.conversation;
    const expert = target ? { id: target.agent_id, label: specialistLabel(target.agent_id, target.specialist) } : selected;
    const path = getDocument()?.path;
    const key = keyFor(path, expert.id, target?.id);
    if (activeRequest(key) || (!thread && !retry && !initialText && laneRequests(key).length)) {
      return showLane({ key, path, expert, thread });
    }
    const back = retry ? () => pendingPage(thread) : target ? () => threadPage(thread) : ready;
    const input = node("textarea");
    input.rows = 3;
    input.placeholder = "What would you like to ask?";
    input.value = retry?.question || initialText;
    const title = retry ? "Retry follow-up" : target ? "Send follow-up" : "Ask a specialist";
    const label = retry ? "Send again" : target ? "Continue" : "Send question";
    function send(backTo) {
      if (!input.value.trim()) return;
      const data = { agent_id: expert.id, question: input.value, sources: [...references],
        mode: retry ? retry.mode : getDocument()?.mode ?? null };
      if (target) Object.assign(data, { conversation_id: target.id,
        retry_of_request_id: retry ? thread.pending?.request_id ?? null : null });
      return submit(target ? "editor-conversation-ask" : "editor-ask", data, {
        expert, path, key, thread, back: backTo
      });
    }
    function confirm() {
      const submitButton = page({ view: "conversation-confirm", title: "Send follow-up",
        items: [eyebrow(expert.label), detail("Question", input.value),
          option("Choose references", () => pickReferences(confirm), "F6"), note(refCount())],
        back: display, backLabel: "Cancel", primary: ["Send", () => send(confirm), Boolean(activeRequest(key))] });
      updateSubmit = () => { submitButton.disabled = Boolean(activeRequest(key)); };
    }
    function display() {
      const items = [eyebrow(expert.label), field(target && !retry ? "Follow-up" : "Question", input)];
      if (retry) items.push(note("Check the original question before sending again."));
      else items.push(option("Choose references", () => pickReferences(display), "F6"), note(refCount()));
      const next = page({ view: "ask", title, items, back, focus: input,
        primary: [label, target && !retry ? confirm : () => send(display), !input.value.trim() || Boolean(activeRequest(key))] });
      input.oninput = updateSubmit = () => { next.disabled = !input.value.trim() || Boolean(activeRequest(key)); };
    }
    display();
  }

  function rangeFields(saved, range) {
    const start = node("input");
    const end = node("input");
    for (const input of [start, end]) {
      input.type = "number";
      input.min = "1";
      input.max = String(saved.lines);
      input.step = "1";
    }
    start.value = String(range?.start ?? 1);
    end.value = String(range?.end ?? saved.lines);
    const read = () => {
      const a = start.valueAsNumber, b = end.valueAsNumber;
      if (!Number.isInteger(a) || !Number.isInteger(b) || a < 1 || b < 1 || a > saved.lines || b > saved.lines) {
        return { error: "Choose whole line numbers between 1 and " + saved.lines + "." };
      }
      if (b < a) return { error: "The end line must be at or after the start line." };
      return { start: a, end: b };
    };
    return { start, end, fields: [field("From line", start), field("To line", end)], read };
  }

  function review(thread, prior, retry) {
    const active = getDocument();
    const target = thread?.conversation;
    const path = prior?.request.target_path || retry?.target_path || active?.path;
    const expert = target ? { id: target.agent_id, label: specialistLabel(target.agent_id, target.specialist) } : selected;
    const key = keyFor(path, expert.id, target?.id);
    if (activeRequest(key)) return showLane({ key, path, expert, thread });
    const back = target ? () => threadPage(thread) : ready;
    if (!path || !target && !active.sha256) {
      return page({ view: "review", title: "Review saved", back, items: [
        detail("Document", path ? nameOf(path) : "No saved document"), note("Save this manuscript before requesting a review.")
      ], primary: ["Request review", () => {}, true] });
    }
    if (target) return load("review", "Review saved revision", back,
      () => request("editor-conversation-revision", { path }), saved => showReview(saved));
    const lines = active.text ? active.text.replace(/(?:\r\n|\r|\n)$/, "").split(/\r\n|\r|\n/u).length : 0;
    return showReview({ sha256: active.sha256, lines });

    function showReview(saved) {
      if (!saved.sha256) return page({ view: "review", title: "Saved document unavailable", items: [note(path)], back });
      const old = prior?.request || retry;

      const range = retry ? retry.target_range : old?.target_range;
      let selectedRange = range && range.end <= saved.lines ? range : null;
      const controls = rangeFields(saved, selectedRange);
      function send(span) {
        const data = { agent_id: target?.agent_id || selected.id, path, expected_sha256: saved.sha256,
          sources: [...references], line_range: span };
        if (target) Object.assign(data, { conversation_id: target.id, prior_review_id: prior?.request_id ?? null,
          retry_of_request_id: retry ? thread.pending?.request_id ?? null : null });
        return submit(target ? "editor-conversation-review" : "editor-review", data, {
          expert, path, key, thread, back: display
        });
      }
      function scope(backTo = display) {
        page({ view: "review-scope", title: "Review scope", back: backTo, items: [
          option("Entire saved document", () => { selectedRange = null; display(); }, undefined, !selectedRange),
          option("Saved line range", linePage, undefined, Boolean(selectedRange))
        ] });
        if (!saved.lines) fields.lastElementChild.disabled = true;
      }
      function linePage() {
        const hint = note(target ? "Lines are inclusive." : "Lines 1–" + saved.lines + " available.");
        const items = [detail(target ? "Current" : "Document", nameOf(path) + " · " + shortRevision(saved.sha256))];
        if (!target) items.push(option("Saved line range", () => scope(linePage), "F8"));
        items.push(...controls.fields, hint);
        const approve = page({ view: "range", title: target ? "Review scope" : "Review saved lines", items,
          back: scope, focus: controls.start, primary: [target ? "Use these lines" : "Review lines", () => {
            const result = controls.read();
            if (result.error) return;
            selectedRange = result;
            return target ? display() : send(result);
          }] });
        function validate() {
          const result = controls.read();
          approve.disabled = Boolean(result.error) || Boolean(activeRequest(key));
          if (!target) approve.textContent = result.error ? "Review lines" : "Review lines " + result.start + "–" + result.end;
          hint.hidden = Boolean(result.error);
          message(result.error);
        }
        controls.start.oninput = controls.end.oninput = updateSubmit = validate;
        validate();
      }
      function display() {
        if (!target && selectedRange) return linePage();
        const items = [detail("Document", nameOf(path))];
        if (old) items.push(detail("Previous", shortRevision(old.expected_sha256) + " · " + rangeLabel(old.target_range)));
        items.push(detail(target ? "Current" : "Saved revision",
          shortRevision(saved.sha256) + (target ? " · " + rangeLabel(selectedRange) : "")));
        items.push(option(target ? "Change scope" : "Entire saved document", scope, "F8"));
        if (target) items.push(option("Choose references", () => pickReferences(display), "F6"), note(refCount()));
        else items.push(note("Unsaved edits stay in the manuscript."));
        const approve = page({ view: "review", title: prior ? "Review revised passage" : target ? "Review saved revision" : "Review saved",
          items, back, primary: ["Request review", () => send(selectedRange), Boolean(activeRequest(key))] });
        updateSubmit = () => { approve.disabled = Boolean(activeRequest(key)); };
      }
      display();
    }
  }

  function openMore() {
    if (laneView) {
      const context = laneView.context;
      const draft = laneView.input.value;
      moreRequestKey = context.key;
      moreReturn = () => {
        showLane(context);
        if (draft && !activeRequest(context.key)) {
          laneView.input.value = draft;
          laneView.submitButton.disabled = !draft.trim();
        }
      };
      more();
      return;
    }
    moreRequestKey = undefined;
    if (panel.hidden) {
      moreReturn = ready;
    } else {
      // A tucked-away panel can still hold an unsent form. Return its live
      // controls, values and selection instead of rebuilding the form.
      const saved = { view: rail.dataset.view, title: element("advice-panel-title").textContent,
        items: [...fields.childNodes], controls: [...actions.childNodes], focus: panelFocus,
        top: scroll.scrollTop, error: error.textContent, submit: updateSubmit };
      if (!visible()) writerFocus = captureFocus() || writerFocus;
      moreReturn = () => {
        revision++;
        rail.dataset.view = saved.view;
        element("advice-panel-title").textContent = saved.title;
        fields.replaceChildren(...saved.items);
        actions.replaceChildren(...saved.controls);
        message(saved.error);
        updateSubmit = saved.submit;
        panelFocus = saved.focus;
        scroll.scrollTop = saved.top;
        if (visible() && panelFocus?.isConnected) focusControl(panelFocus);
        renderHistoryWarning();
      };
      if (!visible()) reveal();
    }
    more();
  }

  function more() {
    const leave = () => {
      const restore = moreReturn || ready;
      moreReturn = moreRequestKey = undefined;
      restore();
    };
    const items = [option("Conversations", conversations), option("History", sessionHistory),
      option("Sign-in status", signIn)];
    const item = moreRequestKey ? activeRequest(moreRequestKey) : undefined;
    if (item && !item.local) items.push(option("Interrupt current request", async () => {
      const owner = attachment;
      try {
        const result = await request("editor-advice-cancel", { request_id: item.request_id });
        if (owner !== attachment) return;
        requests.set(item.request_id, result);
        schedulePoll();
        leave();
      } catch (problem) { if (owner === attachment) message(problem.message); }
    }));
    page({ view: "advice-more", title: "More Advice options", back: leave, items });
  }

  function conversations() {
    return load("conversations", "Conversations", more, () => request("editor-conversations"), data => {
      const rows = data.conversations.map(item => option(item.title, () => openThread(item.id)));
      page({ view: "conversations", title: "Conversations", back: more, items: [
        option("New conversation", newThread, "F8"), eyebrow("This writing session"),
        ...(rows.length ? rows : [note("No conversations yet.")])
      ] });
    });
  }

  function newThread() {
    const title = node("input");
    title.maxLength = 120;
    let expert = selected;
    function display() {
      const create = page({ view: "conversation-new", title: "New conversation", focus: title, back: conversations,
        items: [field("Conversation title", title), option(expert.label,
          () => pickSpecialist(display, expert, next => { expert = next; display(); }), "F3"),
          note("The selected specialist stays with this conversation.")],
        primary: ["Create conversation", async () => {
          const name = title.value.trim();
          if (!name || create.disabled) return;
          create.disabled = true;
          const shown = revision;
          try {
            const result = await request("editor-conversation-new", { title: name, agent_id: expert.id });
            if (shown === revision) return openThread(result.conversation.id);
          } finally { create.disabled = !title.value.trim(); }
        }, !title.value.trim()] });
      title.oninput = () => { create.disabled = !title.value.trim(); };
    }
    display();
  }

  function openThread(id) {
    return load("conversation", "Conversations", conversations,
      () => request("editor-conversation-read", { conversation_id: id }), threadPage);
  }

  const isReview = turn => turn.request.purpose === "specialist_review";

  function threadPage(thread) {
    const conversation = thread.conversation;
    const path = getDocument()?.path;
    const expert = { id: conversation.agent_id, label: specialistLabel(conversation.agent_id, conversation.specialist) };
    return showLane({ key: keyFor(path, expert.id, conversation.id), path, expert, thread });
  }

  function pendingTitle(pending) {
    const titles = { reserved: "Preparing request", submitted: "Request in progress", unsent: "Unsent request",
      interrupted: "Interrupted request", failed: "Failed request" };
    return titles[pending.state] || "Request status";
  }

  function pendingPage(thread) {
    const { pending } = thread;
    const data = pending.request;
    const reviewRequest = isReview(pending);
    const retry = ["unsent", "interrupted", "failed"].includes(pending.state);
    const items = [eyebrow(reviewRequest ? "Review" : "Follow-up"),
      note(retry ? "The specialist did not finish this request." : "Waiting for the specialist’s response."),
      detail(reviewRequest ? "Document" : "Question", reviewRequest ? nameOf(data.target_path) : data.question)];
    if (retry) items.push(option("Retry", () => {
      if (!reviewRequest) return ask(thread, data);
      const prior = thread.turns.find(turn => turn.request_id === data.prior_review_id);
      if (data.prior_review_id && !prior) return message("The earlier review is unavailable.");
      return review(thread, prior, data);
    }, "F8"));
    else items.push(option("Refresh status", () => openThread(thread.conversation.id), "F8"));
    page({ view: "conversation-pending", title: pendingTitle(pending), items, back: () => threadPage(thread) });
    renderHistoryWarning(warningConversationId === thread.conversation.id && !warningResultCompleted && warningRequestId === pending.request_id
      ? operationWarnings.join(" ") : "");
  }

  function pendingLabel(item) {
    if (item.state === "awaiting_decision") return "Review workflow warning";
    if (item.state === "sending") return "Sending request";
    return item.review ? "Reviewing saved manuscript" : "Preparing response";
  }

  function timeLabel(seconds) {
    const time = Math.max(0, Number(seconds) || 0);
    return Math.floor(time / 60) + ":" + String(Math.floor(time % 60)).padStart(2, "0");
  }

  function messageCard(who, text, state, style) {
    const card = node("article", undefined, "advice-message " + style);
    const header = node("div", undefined, "advice-message-header");
    header.append(node("strong", who), node("span", state || "", state === "✓ Sent" ? "sent-status" : ""));
    card.append(header, node("p", text || "", "advice-copy"));
    return card;
  }

  function requestText(item) {
    const target = item.review_target;
    return item.review ? "Review · " + nameOf(target?.path || item.document_path) + " · " +
      rangeLabel(target?.line_range) + " · " + shortRevision(target?.expected_sha256) : item.question;
  }

  function addResponse(transcript, item, expert, back, compare) {
    const response = item.outcome?.advice || item.outcome?.recorded_advice || item.response;
    if (!response) return;
    const card = messageCard(expert.label, response.response_text, response.previous_revision ? "Earlier saved revision" : "", "agent");
    card.append(option("View evidence", () => answer({ ...response, review: item.review, expert: expert.label,
      historyWarning: item.outcome?.history_warning || "", compare }, back)));
    transcript.append(card);
  }

  function showLane(context, skipFocus = false) {
    const transcript = node("div", undefined, "advice-transcript");
    transcript.setAttribute("aria-label", "Conversation messages");
    const input = node("textarea");
    input.rows = 2;
    input.placeholder = "Write a message";
    input.setAttribute("aria-label", "Write a message");
    input.maxLength = 32768;
    const pending = node("div", undefined, "advice-composer-pending");
    const status = node("strong", "");
    status.setAttribute("role", "status");
    const elapsed = node("span", "", "advice-pending-time");
    const head = node("div", undefined, "advice-composer-head");
    head.append(status, elapsed);
    const track = node("div", undefined, "waiting-track");
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", "Request progress");
    const reason = note("");
    const summary = node("div", undefined, "waiting-summary");
    summary.hidden = true;
    pending.append(head, track, reason, summary);
    const back = context.thread ? conversations : ready;
    const submitButton = page({ view: "advice-conversation", title: context.thread?.conversation.title || context.expert.label,
      items: [transcript], back, skipFocus, primary: ["Send question", send, true] });
    // Keep the composer outside the scrolling transcript and footer controls.
    composer.hidden = false;
    composer.replaceChildren(pending, field("Your message", input));
    laneView = { context, transcript, input, pending, status, elapsed, track, reason, summary, submitButton, signature: "" };
    input.addEventListener("input", () => { submitButton.disabled = Boolean(activeRequest(context.key)) || !input.value.trim(); });
    function send() {
      if (activeRequest(context.key) || !input.value.trim()) return;
      if (context.thread) return ask(context.thread, null, input.value);
      return submit("editor-ask", { agent_id: context.expert.id, question: input.value, sources: [...references],
        mode: getDocument()?.mode ?? null }, context);
    }
    drawLane(true);
  }

  function drawLane(initial = false) {
    const view = laneView;
    if (!view) return;
    const { context, transcript, input, pending, status, elapsed, track, reason, summary, submitButton } = view;
    const records = laneRequests(context.key);
    const active = activeRequest(context.key);
    const signature = JSON.stringify([records.map(item => [item.request_id, item.state, item.accepted, item.outcome, item.error]),
      context.thread?.turns, context.thread?.pending, [...decidingIds]]);

    if (signature !== view.signature || initial) {
      const atBottom = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 30;
      const top = scroll.scrollTop;
      transcript.replaceChildren();
      const savedTurns = context.thread?.turns || [];
      const recorded = new Set(records.map(item => item.outcome?.recorded_advice?.request_id).filter(Boolean));
      const back = () => showLane(context);
      for (const turn of savedTurns) {
        if (recorded.has(turn.request_id)) continue;
        const isReviewTurn = isReview(turn);
        transcript.append(messageCard("You", isReviewTurn ? "Review · " + nameOf(turn.request.target_path) +
          " · " + rangeLabel(turn.request.target_range) : turn.request.question, "✓ Sent", "author"));
        addResponse(transcript, { review: isReviewTurn, response: turn }, context.expert, back,
          isReviewTurn && !active ? () => review(context.thread, turn) : undefined);
      }
      for (const item of records) {
        const label = item.accepted ? "✓ Sent" : item.state === "sending" ? "Sending…" :
          item.state === "awaiting_decision" ? "Awaiting decision" :
          item.state === "cancelled" ? "Cancelled" : item.state === "failed" ? "Not confirmed" : "Completed";
        const card = messageCard("You", requestText(item), label, "author");
        card.dataset.requestId = item.request_id;
        card.dataset.state = item.state;
        if (!context.thread && !active && ["failed", "cancelled"].includes(item.state)) {
          card.append(option(item.review ? "Review again" : "Edit and send again", () => {
            if (item.review) return review();
            // A retry creates a new message. The original transcript entry
            // stays read-only, including when transmission was not confirmed.
            input.value = item.question || "";
            submitButton.disabled = !input.value.trim();
            input.focus();
          }));
        }
        transcript.append(card);
        if (item.error) transcript.append(node("p", item.error, "error"));
        if (item.outcome?.history_warning) transcript.append(node("p", item.outcome.history_warning, "history-recording-warning"));
        if (item.state === "awaiting_decision") {
          const result = item.outcome;
          const warning = node("section", undefined, "advice-message");
          warning.append(eyebrow("Workflow warning"));
          for (const w of result.warnings || []) {
            warning.append(note(w.heading || w.code.replaceAll("_", " ")));
            if (w.path) warning.append(detail("Reference", w.path + (w.line ? ":" + w.line : "")));
            if (w.related_path) warning.append(note(w.related_path));
          }
          warning.append(note(result.advisory_text || result.message || "Review the warning before sending this request."));
          const ignore = control("Ignore once", () => decideRequest(item, "ignore"), undefined, "primary");
          const cancel = control("Cancel", () => decideRequest(item, "cancel"));
          ignore.disabled = cancel.disabled = decidingIds.has(item.request_id);
          warning.append(ignore, cancel);
          transcript.append(warning);
        } else if (item.state === "completed") {
          const previous = item.outcome?.recorded_advice;
          addResponse(transcript, item, context.expert, back,
            previous && item.review && context.thread && !active ? () => review(context.thread, previous) : undefined);
        }
      }
      const pendingLegacy = context.thread?.pending;
      if (pendingLegacy && !active && !records.some(item => item.outcome?.recorded_advice?.request_id === pendingLegacy.request_id)) {
        transcript.append(option(pendingTitle(pendingLegacy), () => pendingPage(context.thread)));
      }
      if (!transcript.childElementCount) transcript.append(note("No messages yet."));
      if (context.thread && !active) {
        const previous = [...savedTurns, ...records.map(item => item.outcome?.recorded_advice).filter(Boolean)].filter(isReview).at(-1);
        transcript.append(option(previous ? "Review revised passage" : "Review saved", () => review(context.thread, previous), "F5"));
      }
      view.signature = signature;
      scroll.scrollTop = initial || atBottom ? scroll.scrollHeight : top;
    }
    const legacyBusy = !active && ["reserved", "submitted"].includes(context.thread?.pending?.state);
    const busy = Boolean(active || legacyBusy);
    pending.hidden = !busy;
    input.disabled = busy;
    input.parentElement.hidden = busy;
    submitButton.disabled = busy || !input.value.trim();
    submitButton.textContent = busy ? "Waiting for reply" : context.thread ? "Continue" : "Send question";
    if (busy) {
      pending.dataset.state = active?.state || "waiting";
      status.textContent = context.expert.label + " · " + (active ? pendingLabel(active) : "Waiting for response");
      elapsed.textContent = active ? timeLabel(active.elapsed_seconds) : "";
      track.hidden = active?.state === "awaiting_decision";
      reason.textContent = active?.state === "awaiting_decision" ? "Choose Ignore once or Cancel before sending another request." :
        "Another message can be sent when this request finishes.";
      if (active?.state === "waiting") {
        const activity = active.activity || (active.reasoning_observed ? "Reasoning activity observed" : "");
        if (activity) reason.textContent += " " + activity + ".";
      }
    }
    renderWaitingSummary(summary, active?.state === "waiting" ? active.reasoning_summary : "");
  }

  async function decideRequest(item, choice) {
    if (decidingIds.has(item.request_id)) return;
    decidingIds.add(item.request_id);
    drawLane();
    const owner = attachment;
    try {
      const result = await request("editor-advice-decide", { request_id: item.request_id,
        pending_id: item.outcome.pending_id, choice });
      if (owner === attachment) {
        requests.set(result.request_id, result);
        if (!inProgress(result)) await refreshNamedThread(result, owner);
      }
    } catch (problem) {
      if (owner === attachment) message(problem.message);
    } finally {
      decidingIds.delete(item.request_id);
      if (owner === attachment) { drawLane(); schedulePoll(); updateReady(); }
    }
  }

  async function refreshNamedThread(item, owner) {
    if (!item.conversation_id || laneView?.context.thread?.conversation.id !== item.conversation_id) return;
    const currentView = laneView;
    try {
      const thread = await request("editor-conversation-read", { conversation_id: item.conversation_id });
      if (owner === attachment && laneView === currentView) currentView.context.thread = thread;
    } catch (problem) {
      if (owner === attachment && laneView === currentView) message(problem.message);
    }
  }

  function schedulePoll() {
    clearTimeout(pollTimer);
    if (!polling && [...requests.values()].some(item => inProgress(item) && !item.local && item.state !== "awaiting_decision")) {
      pollTimer = setTimeout(pollRequests, 250);
    }
  }

  async function pollRequests() {
    if (polling) return;
    const owner = attachment;
    polling = true;
    try {
      const active = [...requests.values()].filter(item => inProgress(item) && !item.local && item.state !== "awaiting_decision");
      for (const item of active) {
        try {
          const result = await request("editor-advice-poll", { request_id: item.request_id });
          if (owner !== attachment) return;
          requests.set(result.request_id, result);
          if (!inProgress(result)) await refreshNamedThread(result, owner);
        } catch (problem) {
          if (owner === attachment && laneView?.context.key === keyOf(item)) message(problem.message);
        }
      }
      if (owner === attachment) { drawLane(); updateReady(); }
    } finally {
      if (owner === attachment) { polling = false; schedulePoll(); }
    }
  }

  async function submit(action, data, context) {
    const path = data.path || context.path || getDocument()?.path;
    const key = keyFor(path, data.agent_id, data.conversation_id);
    if (activeRequest(key)) return;
    const owner = attachment;
    const localId = "local-" + (++provisional);
    const local = { request_id: localId, document_path: path, agent_id: data.agent_id,
      conversation_id: data.conversation_id || null, question: data.question || null, review: action.endsWith("review"),
      review_target: data.path ? { path: data.path, line_range: data.line_range, expected_sha256: data.expected_sha256 } : null,
      state: "sending", elapsed_seconds: 0, accepted: false, outcome: null, local: true };
    requests.set(localId, local);
    const lane = { ...context, path, key };
    showHistoryWarning("");
    clearHistoryWarning?.();
    showLane(lane);
    const shown = revision;
    try {
      const result = await request("editor-advice-start", { action, arguments: data, document_path: path });
      if (owner !== attachment) return;
      requests.delete(localId);
      requests.set(result.request_id, result);
      if (!inProgress(result)) await refreshNamedThread(result, owner);
    } catch (problem) {
      if (owner !== attachment) return;
      requests.set(localId, { ...local, state: "failed", error: problem.message });
      if (shown === revision) message(problem.message);
    } finally {
      if (owner === attachment) { drawLane(); updateReady(); schedulePoll(); }
    }
  }

  function latestAdvice() {
    const item = [...requests.values()].reverse().find(item => item.outcome?.advice || item.outcome?.recorded_advice);
    if (!item) return undefined;
    return { ...(item.outcome.advice || item.outcome.recorded_advice), review: item.review,
      expert: specialistLabel(item.agent_id, item.agent_id), historyWarning: item.outcome.history_warning || "" };
  }

  function sessionHistory() {
    const filters = { conversation_id: null, agent_id: null, activity: null };
    const labels = { conversation_id: "All conversations", agent_id: "All agents", activity: "All activities" };
    let cursors = [null];
    const limit = 20;
    const selection = () => ({ ...filters, limit, before: cursors.at(-1) });

    function position(draw, focus) {
      const top = scroll.scrollTop;
      return () => {
        draw(focus);
        scroll.scrollTop = top;
      };
    }

    function drawPage(view, title, items, back, focusKey) {
      const focus = items.find(item => focusKey && item.dataset.historyKey === focusKey);
      page({ view: "history-" + view, title, items, back, focus });
    }

    function query(view, title, back, run, draw) {
      drawPage(view + "-loading", title, [note("Loading…")], back);
      const shown = revision;
      return run().then(data => {
        if (shown === revision) draw(data);
      }).catch(problem => {
        if (shown !== revision) return;
        const retry = () => query(view, title, back, run, draw);
        const items = [node("p", "History could not be read.", "history-recording-warning"),
          note(problem.message), option("Try again", retry, "F8")];
        currentAdvice(items, () => drawPage(view + "-error", title, items, back));
        drawPage(view + "-error", title, items, back);
      });
    }

    function keyed(label, run, key, pressed) {
      const row = option(label, run, undefined, pressed);
      row.dataset.historyKey = key;
      return row;
    }

    function historyRow(title, metadata, run, key) {
      const row = keyed("", run, key);
      row.classList.add("history-record-row");
      row.append(node("strong", title), node("span", metadata, "history-row-meta"));
      return row;
    }

    function recordRow(entry, run) {
      const metadata = [entry.activity_label, entry.agent_label, entry.group_id ? entry.group_label : "",
        entry.status_label, entry.started_label].filter(Boolean).join(" · ");
      const row = historyRow(entry.display_title || entry.title || entry.agent_label, metadata, run, entry.record_id);
      row.title = entry.group_label;
      return row;
    }

    function readIssues(items, issues, unavailable = false) {
      if (unavailable) items.push(node("p", "History recording is unavailable for some activity.", "history-recording-warning"));
      if (issues.length) {
        items.push(node("p", "Some history records or details could not be read.", "history-recording-warning"));
        for (const issue of issues) {
          items.push(note([issue.message, issue.section, issue.record_id].filter(Boolean).join(" · ")));
        }
      }
    }

    function currentAdvice(items, back) {
      const latest = latestAdvice();
      if (latest) items.push(keyed("Current advice (editor)", () => answer(latest, back, true), "current-advice"));
    }

    function choose(filter, label, value) {
      filters[filter] = value;
      labels[filter] = label;
      cursors = [null];
      return loadList(filter);
    }

    function pickFilter(filter, title, choices, all, back) {
      const items = [keyed(all, () => choose(filter, all, null), "all", filters[filter] === null)];
      for (const [id, label] of Object.entries(choices)) {
        items.push(keyed(label, () => choose(filter, label, id), id, filters[filter] === id));
      }
      drawPage("filter", title, items, back, filters[filter] ?? "all");
    }

    function pickConversation(back) {
      const groups = new Map();
      let cursor = null;
      let issues = [];
      let unavailable = false;
      function next() {
        return query("groups", "Conversation", back, () => request("editor-history-list", {
          conversation_id: null, agent_id: null, activity: null, limit, before: cursor
        }), data => {
          for (const entry of data.entries) {
            if (entry.group_id) groups.set(entry.group_id, entry.group_label);
          }
          cursor = data.next_cursor;
          issues = data.read_issues;
          unavailable ||= data.recording_unavailable;
          draw();
        });
      }
      function draw(focusKey) {
        const items = [keyed("All conversations", () => choose("conversation_id", "All conversations", null),
          "all", filters.conversation_id === null)];
        readIssues(items, issues, unavailable);
        for (const [id, label] of groups) {
          const row = keyed("", () => choose("conversation_id", label + " · " + id, id), id, filters.conversation_id === id);
          row.classList.add("history-record-row");
          row.append(node("strong", label), node("span", id, "history-row-meta"));
          items.push(row);
        }
        if (!groups.size && !cursor) items.push(note("No recorded conversations."));
        if (cursor) items.push(keyed("More conversations", next, "more"));
        drawPage("groups", "Conversation", items, back, focusKey || filters.conversation_id || "all");
      }
      next();
    }

    function loadList(focusKey) {
      return query("list", "History", more, () => request("editor-history-list", selection()),
        data => drawList(data, focusKey));
    }

    function drawList(data, focusKey) {
      const items = [
        keyed("Conversation · " + labels.conversation_id, () => pickConversation(position(draw, "conversation_id")), "conversation_id"),
        keyed("Agent · " + labels.agent_id, () => pickFilter("agent_id", "Agent", data.agent_options, "All agents",
          position(draw, "agent_id")), "agent_id"),
        keyed("Activity · " + labels.activity, () => pickFilter("activity", "Activity", data.activity_options, "All activities",
          position(draw, "activity")), "activity")
      ];
      function draw(key) { drawList(data, key); }
      if (Object.values(filters).some(value => value !== null)) items.push(keyed("Clear filters", () => {
        Object.assign(filters, { conversation_id: null, agent_id: null, activity: null });
        Object.assign(labels, { conversation_id: "All conversations", agent_id: "All agents", activity: "All activities" });
        cursors = [null];
        loadList();
      }, "clear"));
      readIssues(items, data.read_issues, data.recording_unavailable);
      items.push(eyebrow("Recorded activity"));
      if (!data.entries.length) {
        const filtered = Object.values(filters).some(value => value !== null);
        const text = data.read_issues.length
          ? (filtered ? "No matching readable records." : "No verified records are available on this page.")
          : data.has_records ? "No matching records."
          : data.recording_unavailable ? "No recorded history in this session." : "No history in this session yet.";
        items.push(note(text));
      } else {
        items.push(...data.entries.map(entry => recordRow(entry,
          () => openRecord(entry.record_id, position(draw, entry.record_id)))));
      }
      if (data.recording_unavailable || data.read_issues.length || !data.has_records || operationWarnings.length) {
        const latest = latestAdvice();
        if (latest) items.push(keyed("Current advice (editor)",
          () => answer(latest, position(draw, "current-advice"), true), "current-advice"));
      }
      if (cursors.length > 1) items.push(keyed("Newer activity", () => { cursors.pop(); loadList(); }, "newer"));
      if (data.next_cursor) items.push(keyed("Older activity", () => { cursors.push(data.next_cursor); loadList(); }, "older"));
      drawPage("list", "History", items, more, focusKey);
    }

    function openRecord(recordId, back) {
      return query("transcript", "Transcript", back, () => request("editor-history-read", { record_id: recordId }),
        data => transcript(data, back));
    }

    function transcript(data, back, focusKey) {
      const entry = data.entry;
      function draw(key) { transcript(data, back, key); }
      const items = [eyebrow(entry.agent_label + " · " + entry.activity_label),
        keyed("References and evidence", () => referencesPage(data, position(draw, "references")), "references"),
        keyed("Exchanges", () => exchanges(data, position(draw, "exchanges")), "exchanges"),
        keyed("Execution details", () => executionDetails(data, position(draw, "execution")), "execution"),
        detail("Activity", entry.title || entry.activity_label),
        detail("Conversation", entry.group_label), detail("Submitted", entry.started_label),
        detail("Transmission", entry.transmission_label), detail("Acceptance", entry.acceptance_label),
        detail("Result", entry.status_label), detail("History recording", entry.recording_label)];
      for (const row of data.execution_metadata) items.push(detail(row.label, row.value));
      if (data.authoritative_state) items.push(detail("Saved conversation state", data.authoritative_state.replaceAll("_", " ")));
      if (data.disposition) items.push(detail("Decision", data.disposition.choice),
        detail("Decision outcome", data.disposition.outcome.replaceAll("_", " ")),
        detail("Command result", data.disposition.command_status.replaceAll("_", " ")));
      readIssues(items, data.read_issues);
      if (data.related_entries.length) {
        items.push(eyebrow("Related activity"), ...data.related_entries.map(related => recordRow(related,
          () => openRecord(related.record_id, position(draw, related.record_id)))));
      }
      for (const section of data.transcript) {
        items.push(eyebrow(section.label), node("p", section.text, "advice-copy"));
      }
      drawPage("transcript", "Transcript", items, back, focusKey);
    }

    function exchanges(data, back, focusKey) {
      const { entry, model_exchanges: events } = data;
      function draw(key) { exchanges(data, back, key); }
      const items = [eyebrow(entry.activity_label + " · " + entry.agent_label)];
      if (!events.length) {
        const noDetails = entry.sequence === null ? "Legacy model input/output details are unavailable."
          : entry.status === "in_progress" ? "Model input/output details are not yet available."
          : (!entry.recording_complete || data.read_issues.length)
            ? "Recorded model input/output details are unavailable or incomplete." : "No model input or output was observed.";
        items.push(note(noDetails));
      } else {
        if (data.read_issues.length) items.push(node("p", "Some recorded details could not be read.", "history-recording-warning"));
        if (!entry.recording_complete && entry.status !== "in_progress") items.push(note("History recording incomplete."));
      }
      items.push(...historyEventRows(entry, events, draw));
      drawPage("exchanges", "Exchanges", items, back, focusKey);
    }

    function executionDetails(data, back, focusKey) {
      const { entry, execution_events: events } = data;
      function draw(key) { executionDetails(data, back, key); }
      const items = [eyebrow(entry.activity_label + " · " + entry.agent_label),
        detail("Transmission", entry.transmission_label), detail("Acceptance", entry.acceptance_label),
        detail("Result", entry.status_label), detail("History recording", entry.recording_label)];
      for (const row of data.execution_metadata) items.push(detail(row.label, row.value));
      readIssues(items, data.read_issues);
      if (!events.length) {
        const noDetails = entry.sequence === null ? "Legacy execution details are unavailable."
          : entry.status === "in_progress" ? "Execution details are not yet available."
          : (!entry.recording_complete || data.read_issues.length)
            ? "Recorded execution details are unavailable or incomplete." : "No recorded execution events.";
        items.push(note(noDetails));
      }
      items.push(...historyEventRows(entry, events, draw));
      drawPage("execution-details", "Execution details", items, back, focusKey);
    }

    function historyEventRows(entry, events, draw) {
      return events.map(event => {
        const key = String(event.ordinal);
        const direction = event.direction === "input" ? "Input" : event.direction === "output" ? "Output" : "";
        const metadata = [event.ordinal + 1, direction, event.label].filter(Boolean).join(" · ");
        return historyRow(event.title || event.label, metadata,
          () => openEvent(entry.record_id, event.ordinal, position(draw, key)), key);
      });
    }

    function referencesPage(data, back, focusKey) {
      const items = [];
      function draw(key) { referencesPage(data, back, key); }
      for (const [index, reference] of data.reference_evidence.entries()) {
        items.push(eyebrow(reference.label), detail("Path", reference.path),
          detail("Range", reference.range_label),
          detail("Revision", reference.sha256 || "Unavailable"));
        if (reference.ordinal !== null) items.push(keyed("View observed event",
          () => openEvent(data.entry.record_id, reference.ordinal, position(draw, String(index))), String(index)));
      }
      if (!items.length) items.push(note("No verified reference details are available."));
      readIssues(items, data.read_issues);
      drawPage("references", "References and evidence", items, back, focusKey);
    }

    function exchangeBody(text, isJson) {
      if (!isJson) return node("p", text, "advice-copy");
      const body = node("pre", undefined, "advice-copy path history-json");
      // Highlight only bounded content. Large documents still show the complete
      // literal text without creating a DOM node for every lexical token.
      if (text.length > 512 * 1024) {
        body.textContent = text;
        return body;
      }
      const fragment = document.createDocumentFragment();
      const tokens = /"(?:[^"\\]|\\[\s\S])*(?:"|\\?$)|[{}\[\],:]|[^"{}\[\],: \t\r\n]+/g;
      let cursor = 0;
      let highlighted = 0;
      for (const match of text.matchAll(tokens)) {
        const start = match.index;
        const token = match[0];
        const end = start + token.length;
        let type;
        if (token.startsWith('"')) {
          let next = end;
          while (next < text.length && " \t\r\n".includes(text[next])) next++;
          type = text[next] === ":" ? "key" : "string";
        } else if (token === "-" || /^-?(?:0|[1-9][0-9]*)(?:\.[0-9]*)?(?:[eE][+-]?[0-9]*)?$/.test(token)) {
          type = "number";
        } else if ("true".startsWith(token) || "false".startsWith(token)) {
          type = "boolean";
        } else if ("null".startsWith(token)) {
          type = "null";
        }
        if (!type) continue;
        if (++highlighted > 9999) {
          body.textContent = text;
          return body;
        }
        fragment.append(text.slice(cursor, start), node("span", token, "history-json-" + type));
        cursor = end;
      }
      fragment.append(text.slice(cursor));
      body.append(fragment);
      return body;
    }

    function eventDetail(event, back, focusKey) {
      function draw(key) { eventDetail(event, back, key); }
      const displayed = event.message || event;
      const items = [node("h3", event.title || displayed.label), eyebrow((event.ordinal + 1) + " · " + displayed.label)];
      if (displayed.original_text != null) {
        const title = event.message
          ? (event.kind === "agent_message_delta" ? "Original partial response" : "Original response") : "Original event";
        items.push(keyed(title, () => drawPage("original-event", title,
          [exchangeBody(displayed.original_text, displayed.original_is_json)], position(draw, "original")), "original"));
      }
      items.push(exchangeBody(displayed.text, displayed.is_json));
      drawPage("event", "Exchange detail", items, back, focusKey);
    }

    function openEvent(recordId, ordinal, back) {
      return query("event", "Exchange detail", back, () => request("editor-history-event", {
        record_id: recordId, event_index: ordinal
      }), event => eventDetail(event, back));
    }

    return loadList();
  }

  function receiptView(receipt) {
    const sha = shortRevision(receipt.source_sha256 || receipt.selected_sha256);
    return detail(nameOf(receipt.path), receipt.line_range ? rangeLabel(receipt.line_range) + " · " + sha : "Saved revision " + sha);
  }

  function answer(item, back, historyOnly = false) {
    const receipts = item.cited_sources || [];
    let chosen = receipts[0];
    function read(backTo = display) {
      const items = item.review ? [eyebrow("Saved sources")] : [];
      items.push(...(item.read_sources?.length ? item.read_sources.map(receiptView) : [note("No source records.")]));
      if (item.review) items.push(option("Cited evidence", cited));
      page({ view: "advice-read", title: "Read sources", items, back: backTo });
    }
    function cited() {
      const items = [];
      if (chosen) {
        items.push(detail("Document", nameOf(chosen.path)),
          detail("Saved revision", shortRevision(chosen.source_sha256 || chosen.selected_sha256)),
          detail("Selected span", rangeLabel(chosen.line_range)), note("The cited range belongs to this saved revision."));
      } else items.push(note("No source records."));
      if (receipts.length > 1) items.push(...receipts.map(receipt => option(
        nameOf(receipt.path) + " · " + rangeLabel(receipt.line_range),
        () => { chosen = receipt; cited(); }, undefined, chosen === receipt)));
      items.push(option("Read sources", () => read(cited), "2"));
      page({ view: "advice-citations", title: "Cited evidence", items, back: display,
        primary: chosen && !historyOnly ? ["Open cited file", () => open(cited)] : undefined });
    }
    function open(backTo = display) {
      if (!chosen) return;
      const { path, source_sha256: sha } = chosen;
      const shown = revision;
      const mode = coreDocuments.some(item => item[1] === path) ? path : "manuscript";
      return openDocument(mode, path, { citedRevision: sha, originCurrent: () => shown === revision, onOpened(saved) {
        page({ view: "cited-file", title: "Cited file opened", items: [
          detail("Manuscript", nameOf(path)), detail("Saved revision", shortRevision(saved.sha256)),
          detail("Cited range", rangeLabel(chosen.line_range))
        ], back: backTo });
      } });
    }
    function display() {
      const items = [eyebrow((item.review ? "Review · " : "") + item.expert), node("p", item.response_text, "advice-copy")];
      if (item.review) {
        items.push(option("Cited evidence", cited), option("Read sources", read));
        if (chosen) items.push(receiptView(chosen));
        if (item.compare && !historyOnly) items.push(option("Review revised passage", item.compare, "F5"));
      } else {
        items.push(eyebrow("Cited evidence"), ...(receipts.length ? receipts.map(receiptView) : [note("No source records.")]),
          option("Cited evidence", cited), option("Read sources", read, "F8"));
      }
      page({ view: item.review ? "advice-evidence" : "advice-answer", title: item.review ? "Advice and evidence" : "Advice response",
        items, back, primary: item.review && chosen && !historyOnly ? ["Open cited file", open] : undefined });
      renderHistoryWarning(item.historyWarning ?? "");
    }
    display();
  }

  function signIn() {
    function check(operation = "auth-refresh", data) {
      return load("auth-checking", "Checking status", more, () => {
        const shown = revision;
        return readCodexStatus(request, operation, data, () => shown === revision);
      }, status => { if (status) display(status); });
    }
    function display(status) {
      const refresh = option("Refresh status", () => check(), "F8");
      const unavailable = () => page({ view: "auth-unavailable", title: "Codex unavailable",
        items: [detail("Provider", "Codex"), note("Install Codex CLI to use Ask or Review."), refresh], back: () => display(status) });
      if (status.status === "signing_in") {
        return page({ view: "auth-pending", title: "Continue in Codex", items: [
          detail("Sign-in", "Waiting for Codex"), note("Complete sign-in in Codex, then return to Story and refresh."), refresh
        ], backLabel: "Cancel", back: () => check("auth-cancel", { token: status.pending }) });
      }
      if (status.status === "authenticated") {
        return page({ view: "auth-connected", title: "Codex connected",
          items: [detail("Provider", "Codex"), note("Signed in. Advice is available."), refresh], back: more });
      }
      const signedOut = status.status === "unauthenticated";
      const missing = status.status === "unavailable";
      const items = [eyebrow("Provider"), detail("Codex", signedOut ? "Sign-in required" : missing ? "Codex is unavailable" : "Status unknown"),
        note(signedOut ? "Sign in to send a question or request a review." :
          missing ? "Install Codex CLI to use Ask or Review." : "Refresh status to check Codex again."), refresh];
      if (signedOut || missing) items.push(option("Codex unavailable", unavailable));
      page({ view: "auth", title: "Codex sign-in status", items, back: more,
        primary: signedOut ? ["Sign in to Codex", () => check("auth-start")] : undefined });
    }
    return check();
  }

  function documentChanged() {
    ready(false);
    updateReady();
    const path = getDocument()?.path;
    const key = keyFor(path, selected.id, null);
    if (laneRequests(key).length && visible()) showLane({ key, path, expert: selected }, true);
  }

  function askSelected() { return ask(laneView?.context.thread); }
  function reviewSelected() {
    const thread = laneView?.context.thread;
    return review(thread, thread?.turns.filter(isReview).at(-1));
  }

  return { reset, ready, documentChanged, ask: withRequests(askSelected), review: withRequests(reviewSelected), pickSpecialist, pickReferences, more: withRequests(openMore), suspend, resume,
    showHistoryWarning,
    deciding: () => false, active: () => !panel.hidden, conversing: () => Boolean(laneView) };
}
