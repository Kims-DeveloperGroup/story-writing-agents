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
  let attachment = 0;
  let revision = 0;
  let writerFocus;
  let panelFocus;
  let selected;
  let references;
  let history;
  let sending;
  let decision;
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
      if (item.disabled || !item.isConnected || (decision && !actions.contains(item))) return;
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

  function page({ view, title, items = [], back = ready, backLabel = "Back", primary, focus }) {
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
    if (visible() && !document.querySelector("dialog:modal")) focusControl(panelFocus);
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
    const visibleHistory = history.filter(item => item.documentPath === getDocument()?.path);
    if (!visibleHistory.length) {
      list.replaceChildren(note("No advice in this editor yet."),
        note("Questions use saved references. Reviews use the selected saved document or line range."));
      return;
    }
    list.replaceChildren(...visibleHistory.map(item =>
      option((item.review ? "Review · " : "Question · ") + item.title, () => answer(item, ready))));
  }

  function reset() {
    attachment++;
    sending = decision = undefined;
    selected = { id: "execution_specialist", label: "Execution Specialist" };
    references = new Set();
    history = [];
    moreReturn = undefined;
    showHistoryWarning("");
    ready(false);
    updateReady();
  }

  function pickSpecialist(back = ready, current = selected, choose = expert => {
    selected = expert;
    updateReady();
    back();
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

  function ask(thread, retry) {
    const target = thread?.conversation;
    const expert = target ? { id: target.agent_id, label: specialistLabel(target.agent_id, target.specialist) } : selected;
    const back = retry ? () => pendingPage(thread) : target ? () => threadPage(thread) : ready;
    const input = node("textarea");
    input.rows = 3;
    input.placeholder = "What would you like to ask?";
    input.value = retry?.question || "";
    const title = retry ? "Retry follow-up" : target ? "Send follow-up" : "Ask a specialist";
    const label = retry ? "Send again" : target ? "Continue" : "Send question";
    function send(backTo) {
      if (!input.value.trim()) return;
      const data = { agent_id: expert.id, question: input.value, sources: [...references],
        mode: retry ? retry.mode : getDocument()?.mode ?? null };
      if (target) Object.assign(data, { conversation_id: target.id,
        retry_of_request_id: retry ? thread.pending?.request_id ?? null : null });
      return submit(target ? "editor-conversation-ask" : "editor-ask", data, {
        expert: expert.label,
        back: backTo, done: target ? () => openThread(target.id) : ready
      });
    }
    function confirm() {
      const submitButton = page({ view: "conversation-confirm", title: "Send follow-up",
        items: [eyebrow(expert.label), detail("Question", input.value),
          option("Choose references", () => pickReferences(confirm), "F6"), note(refCount())],
        back: display, backLabel: "Cancel", primary: ["Send", () => send(confirm), Boolean(sending)] });
      updateSubmit = () => { submitButton.disabled = Boolean(sending); };
    }
    function display() {
      const items = [eyebrow(expert.label), field(target && !retry ? "Follow-up" : "Question", input)];
      if (retry) items.push(note("Check the original question before sending again."));
      else items.push(option("Choose references", () => pickReferences(display), "F6"), note(refCount()));
      const next = page({ view: "ask", title, items, back, focus: input,
        primary: [label, target && !retry ? confirm : () => send(display), !input.value.trim() || Boolean(sending)] });
      input.oninput = updateSubmit = () => { next.disabled = !input.value.trim() || Boolean(sending); };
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
      const expert = target ? specialistLabel(target.agent_id, target.specialist) : selected.label;
      const range = retry ? retry.target_range : old?.target_range;
      let selectedRange = range && range.end <= saved.lines ? range : null;
      const controls = rangeFields(saved, selectedRange);
      function send(span) {
        const data = { agent_id: target?.agent_id || selected.id, path, expected_sha256: saved.sha256,
          sources: [...references], line_range: span };
        if (target) Object.assign(data, { conversation_id: target.id, prior_review_id: prior?.request_id ?? null,
          retry_of_request_id: retry ? thread.pending?.request_id ?? null : null });
        return submit(target ? "editor-conversation-review" : "editor-review", data, {
          expert, back: display,
          done: target ? () => openThread(target.id) : ready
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
          approve.disabled = Boolean(result.error) || Boolean(sending);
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
          items, back, primary: ["Request review", () => send(selectedRange), Boolean(sending)] });
        updateSubmit = () => { approve.disabled = Boolean(sending); };
      }
      display();
    }
  }

  function openMore() {
    if (sending || decision) return;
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
      moreReturn = undefined;
      restore();
    };
    page({ view: "advice-more", title: "More Advice options", back: leave, items: [
      option("Conversations", conversations), option("History", sessionHistory), option("Sign-in status", signIn)
    ] });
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
    const { conversation, turns, pending } = thread;
    const busy = pending?.state === "reserved" || pending?.state === "submitted";
    const latest = turns.at(-1);
    const previous = turns.filter(isReview).at(-1);
    const expert = specialistLabel(conversation.agent_id, conversation.specialist);
    const items = [eyebrow(expert)];
    function turnTitle(turn) {
      return isReview(turn) ? nameOf(turn.request.target_path) + " · " + rangeLabel(turn.request.target_range) : turn.request.question;
    }
    function earlier() {
      const rows = [...turns].reverse().map(turn => option(turnTitle(turn), () => answer({
        ...turn, review: isReview(turn), expert,
        compare: !busy && isReview(turn) ? () => review(thread, turn) : undefined
      }, earlier)));
      page({ view: "conversation-history", title: "Earlier turns", items: rows, back: () => threadPage(thread) });
    }
    if (latest) items.push(detail(isReview(latest) ? "Latest review" : "Latest follow-up", turnTitle(latest)),
      node("p", latest.response_text, "advice-excerpt"), option("Earlier turns", earlier));
    else items.push(note("No saved turns yet."));
    if (!busy) items.push(option("Follow-up", () => ask(thread), "F4"),
      option(previous ? "Review revised passage" : "Review saved", () => review(thread, previous), "F5"));
    if (pending) items.push(option(pendingTitle(pending), () => pendingPage(thread)));
    page({ view: "conversation", title: conversation.title, items, back: conversations });
    renderHistoryWarning(warningConversationId === conversation.id && warningResultCompleted && warningRequestId === latest?.request_id
      ? operationWarnings.join(" ") : "");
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

  async function submit(action, data, context) {
    if (sending) return;
    const owner = attachment;
    const ticket = Symbol();
    sending = ticket;
    showHistoryWarning("");
    clearHistoryWarning?.();
    warningConversationId = data.conversation_id ?? null;
    const documentPath = getDocument()?.path;
    const waiting = {
      title: "Waiting for advice",
      progress: true,
      detail: action.endsWith("review") ? "Review saved draft" : context.expert
    };
    const submitted = revision;
    async function resolve(result, shown) {
      if (owner !== attachment || sending !== ticket) return;
      collectHistoryWarnings(result);
      if (result.status === "awaiting_decision") {
        if (shown !== revision) {
          const cancelled = await request("editor-decide", { pending_id: result.pending_id, choice: "cancel" });
          if (owner !== attachment || sending !== ticket) return;
          collectHistoryWarnings(cancelled);
          sending = undefined;
          updateSubmit?.();
          return;
        }
        const warnings = [eyebrow("Workflow warning")];
        for (const warning of result.warnings) {
          warnings.push(note(warning.heading || warning.code.replaceAll("_", " ")));
          if (warning.path) warnings.push(detail("Reference", warning.path + (warning.line ? ":" + warning.line : "")));
          if (warning.related_path) warnings.push(note(warning.related_path));
        }
        if (result.advisory_text) warnings.push(note(result.advisory_text));
        warnings.push(note(result.message || "Review the warning before sending this request."));
        const choose = async choice => {
          if (!decision || decision.busy) return;
          decision.busy = true;
          const shown = revision;
          try {
            const pending = { pending_id: result.pending_id, choice };
            await resolve(await request("editor-decide", pending, choice === "ignore" ? waiting : undefined), shown);
          } catch (problem) {
            if (owner !== attachment || sending !== ticket) return;
            collectHistoryWarnings(problem);
            decision.busy = false;
            if (shown === revision) showWarning(problem.message);
          }
        };
        function showWarning(problem) {
          page({ view: "advice-warning", title: "Confirm request", items: warnings, backLabel: "Cancel",
            back: () => choose("cancel"), primary: ["Ignore once", () => choose("ignore")] });
          if (problem) message(problem);
        }
        decision = { busy: false };
        updateControls();
        showWarning();
        return;
      }
      if (warningConversationId && operationWarnings.length) {
        warningRequestId = result.recorded_advice?.request_id ?? result.request_id ?? null;
        warningResultCompleted = result.status === "completed";
      }
      decision = sending = undefined;
      updateControls();
      updateSubmit?.();
      const current = shown === revision;
      if (result.status === "cancelled") {
        if (current) {
          context.back();
          renderHistoryWarning(operationWarnings.join(" "));
        }
        return;
      }
      if (result.status !== "completed") {
        if (current) {
          page({ view: "advice-error", title: result.status === "stale" ? "Saved revision changed" : "Request could not finish",
            items: [note(result.message || result.status)], back: context.back });
        }
        return;
      }
      if (result.advice) {
        const review = action.endsWith("review");
        const item = { ...result.advice, documentPath, review, expert: context.expert, title: review ? nameOf(data.path) : data.question,
          historyWarning: operationWarnings.join(" ") };
        history.unshift(item);
        updateReady();
        if (current && !data.conversation_id) return answer(item, context.done);
      }
      if (current) return context.done();
    }
    try {
      await resolve(await request(action, data, waiting), submitted);
    } catch (problem) {
      if (owner === attachment && sending === ticket) {
        collectHistoryWarnings(problem);
        decision = sending = undefined;
        updateControls();
        updateSubmit?.();
        if (revision === submitted) page({ view: "advice-error", title: "Request could not finish",
          items: [note(problem.message)], back: context.back });
      }
    }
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

    function recordRow(entry, run) {
      const row = keyed("", run, entry.record_id);
      row.classList.add("history-record-row");
      const title = entry.activity_label + " · " + (entry.title || entry.agent_label);
      row.append(node("strong", title), node("span",
        [entry.agent_label, entry.group_id ? entry.group_label : "", entry.status_label, entry.started_label]
          .filter(Boolean).join(" · "), "history-row-meta"));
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
      const latest = history[0];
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
        const latest = history[0];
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
        detail("Activity", entry.title || entry.activity_label),
        detail("Conversation", entry.group_label), detail("Submitted", entry.started_label),
        detail("Transmission", entry.transmission_label), detail("Acceptance", entry.acceptance_label),
        detail("Result", entry.status_label), detail("History recording", entry.recording_label)];
      if (entry.provider || entry.model || entry.effort || entry.language) items.push(
        detail("Execution", [entry.provider, entry.model, entry.effort, entry.language].filter(Boolean).join(" · ")));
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
      const { entry, events } = data;
      function draw(key) { exchanges(data, back, key); }
      const items = [eyebrow(entry.activity_label + " · " + entry.agent_label),
        keyed("References and evidence", () => referencesPage(data, position(draw, "references")), "references"),
        detail("Transmission", entry.transmission_label), detail("Acceptance", entry.acceptance_label),
        detail("History recording", entry.recording_label)];
      readIssues(items, data.read_issues);
      if (!events.length) {
        const noDetails = entry.sequence === null ? "Legacy communication details are unavailable."
          : entry.status === "in_progress" ? "Exchange details are not yet available."
          : (!entry.recording_complete || data.read_issues.length || entry.has_exchange)
            ? "Recorded exchange details are unavailable." : "No exchange was observed.";
        items.push(note(noDetails));
      }
      for (const event of events) items.push(keyed((event.ordinal + 1) + " · " + event.label,
        () => openEvent(entry.record_id, event.ordinal, position(draw, String(event.ordinal))), String(event.ordinal)));
      drawPage("exchanges", "Exchanges", items, back, focusKey);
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

    function openEvent(recordId, ordinal, back) {
      return query("event", "Exchange detail", back, () => request("editor-history-event", {
        record_id: recordId, event_index: ordinal
      }), event => drawPage("event", "Exchange detail", [eyebrow(event.label),
        node("p", event.text, "advice-copy")], back));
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
  }

  return { reset, ready, documentChanged, ask, review, pickSpecialist, pickReferences, more: openMore, suspend, resume,
    showHistoryWarning,
    deciding: () => Boolean(decision), active: () => !panel.hidden };
}
