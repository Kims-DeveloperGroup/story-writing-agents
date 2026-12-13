"use strict";

function createAdvicePanel({ element, button, request, waitIndicator, getDocument, openDocument, documentName,
  captureFocus, focusWriter, reveal, visible, updateControls }) {
  const rail = element("editor-advice");
  const panel = element("advice-panel");
  const fields = element("advice-panel-fields");
  const actions = element("advice-panel-actions");
  const error = element("advice-panel-error");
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

  function ready(restore = true) {
    revision++;
    updateSubmit = undefined;
    panel.hidden = true;
    delete rail.dataset.view;
    fields.replaceChildren();
    actions.replaceChildren();
    panelFocus = undefined;
    if (restore) (writerFocus || focusWriter)();
    writerFocus = undefined;
  }

  function page({ view, title, items = [], back = ready, backLabel = "Back", backDisabled, primary, focus }) {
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
    goBack.disabled = Boolean(backDisabled);
    actions.replaceChildren(goBack);
    if (primary) {
      const [label, run, disabled] = primary;
      const commit = control(label, run, "F9", "primary");
      commit.disabled = Boolean(disabled);
      actions.append(commit);
    }
    panel.querySelector(".advice-panel-scroll").scrollTop = 0;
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
      if (target) data.conversation_id = target.id;
      return submit(target ? "editor-conversation-ask" : "editor-ask", data, {
        title: target ? "Sending follow-up" : "Question in progress", expert: expert.label,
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
        if (target) Object.assign(data, { conversation_id: target.id, prior_review_id: prior?.request_id ?? null });
        return submit(target ? "editor-conversation-review" : "editor-review", data, {
          title: target && prior ? "Re-review in progress" : "Review in progress", expert, back: display,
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

  function more() {
    page({ view: "advice-more", title: "More Advice options", items: [
      option("Conversations", conversations), option("Advice history", adviceHistory), option("Sign-in status", signIn)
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
  }

  async function submit(action, data, context) {
    if (sending) return;
    const owner = attachment;
    const ticket = Symbol();
    sending = ticket;
    const documentPath = getDocument()?.path;
    const path = data.path || documentPath;
    function showProgress(resuming = false) {
      const status = note("Waiting for the specialist’s response.");
      status.setAttribute("role", "status");
      const items = [eyebrow(context.expert), status, waitIndicator()];
      if (path) items.push(detail("Document", nameOf(path)));
      if (resuming) status.tabIndex = -1;
      page({ view: "progress", title: context.title, items, back: context.done,
        backDisabled: resuming, focus: resuming ? status : undefined });
      return revision;
    }
    const progress = showProgress();
    async function resolve(result, shown) {
      if (owner !== attachment || sending !== ticket) return;
      if (result.status === "awaiting_decision") {
        if (shown !== revision) {
          await request("editor-decide", { pending_id: result.pending_id, choice: "cancel" });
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
        warnings.push(note("Review the warning before sending this request."));
        const choose = async choice => {
          if (!decision || decision.busy) return;
          decision.busy = true;
          const shown = choice === "ignore" ? showProgress(true) : revision;
          try {
            await resolve(await request("editor-decide", { pending_id: result.pending_id, choice }), shown);
          } catch (problem) {
            if (owner !== attachment || sending !== ticket) return;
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
      decision = sending = undefined;
      updateControls();
      updateSubmit?.();
      const current = shown === revision;
      if (result.status === "cancelled") { if (current) context.back(); return; }
      if (result.status !== "completed") {
        if (current) {
          page({ view: "advice-error", title: result.status === "stale" ? "Saved revision changed" : "Request could not finish",
            items: [note(result.message || result.status)], back: context.back });
        }
        return;
      }
      if (result.advice) {
        const review = action.endsWith("review");
        const item = { ...result.advice, documentPath, review, expert: context.expert, title: review ? nameOf(data.path) : data.question };
        history.unshift(item);
        updateReady();
        if (current && !data.conversation_id) return answer(item, context.done);
      }
      if (current) return context.done();
    }
    try {
      await resolve(await request(action, data), progress);
    } catch (problem) {
      if (owner === attachment && sending === ticket) {
        decision = sending = undefined;
        updateControls();
        updateSubmit?.();
        if (revision === progress) page({ view: "advice-error", title: "Request could not finish",
          items: [note(problem.message)], back: context.back });
      }
    }
  }

  function adviceHistory() {
    const items = history.map(item => option((item.review ? "Review · " : "Question · ") + item.title,
      () => answer(item, adviceHistory)));
    if (!items.length) items.push(note("No advice in this editor yet."));
    page({ view: "advice-history", title: "Advice history", items, back: more });
  }

  function receiptView(receipt) {
    const sha = shortRevision(receipt.source_sha256 || receipt.selected_sha256);
    return detail(nameOf(receipt.path), receipt.line_range ? rangeLabel(receipt.line_range) + " · " + sha : "Saved revision " + sha);
  }

  function answer(item, back) {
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
        primary: chosen ? ["Open cited file", () => open(cited)] : undefined });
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
        if (item.compare) items.push(option("Review revised passage", item.compare, "F5"));
      } else {
        items.push(eyebrow("Cited evidence"), ...(receipts.length ? receipts.map(receiptView) : [note("No source records.")]),
          option("Cited evidence", cited), option("Read sources", read, "F8"));
      }
      page({ view: item.review ? "advice-evidence" : "advice-answer", title: item.review ? "Advice and evidence" : "Advice response",
        items, back, primary: item.review && chosen ? ["Open cited file", open] : undefined });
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

  return { reset, ready, documentChanged, ask, review, pickSpecialist, pickReferences, more, suspend, resume,
    deciding: () => Boolean(decision), active: () => !panel.hidden };
}
