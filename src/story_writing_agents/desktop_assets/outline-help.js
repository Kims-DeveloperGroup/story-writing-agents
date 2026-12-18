"use strict";

function createOutlineHelp({ element, button, request, editorBuffer, replaceEditorBuffer, report, reportHistoryWarning }) {
  const dialog = element("outline-help");
  const draft = element("outline-draft");
  const original = element("outline-original");
  const originalSource = element("outline-original-source");
  const reply = element("outline-reply");
  const status = element("outline-status");
  const chooser = element("outline-preset");
  const presetFields = element("outline-preset-fields");
  const answers = element("outline-answers");
  const controls = Object.fromEntries(
    [...dialog.querySelectorAll("[data-outline-action]")].map(control => [control.dataset.outlineAction, control])
  );
  const views = [...dialog.querySelectorAll("[data-outline-view]")];
  const presetLabels = { novel: "Novel", essay: "Essay", commentary: "Commentary" };
  const sectionLabels = {
    intent: "주제 및 기획 의도", characters: "주요 인물", plot: "줄거리 전개", ending: "결말",
    world: "세계관 개요", experience: "경험 또는 관찰", reflection: "성찰", issue: "쟁점",
    claim: "주장", evidence: "근거", background: "배경", analysis: "분석", implications: "시사점"
  };
  let current;

  const call = (operation, args = {}) => request("editor-outline", { operation, arguments: args });
  const pendingWrite = s => s.loadingDraft || s.view?.writing || ["add", "transform"].includes(s.pending || s.action);
  const live = s => current === s;
  const put = (id, text) => {
    const item = element(id);
    if (item.textContent !== (text || "")) item.textContent = text || "";
    item.hidden = !text;
  };

  function render(s) {
    const view = s.view;
    const writing = pendingWrite(s);
    const blocked = Boolean(!view || s.action || writing);
    const reviewing = Boolean(blocked || s.pending);
    const hasDraft = Boolean(view?.preview_open);
    const currentDraft = s.loadedRevision === view?.revision;
    const proposal = !s.dirty && view?.proposed_edit;
    const change = !s.dirty && view?.switch_suggestion;
    const firstPreset = Boolean(view?.blank && !hasDraft && view.can_preview);
    const choicePanel = firstPreset ? element("outline-draft-prompt") : element("outline-conversion");
    if (presetFields.parentElement !== choicePanel) choicePanel.insertBefore(presetFields, choicePanel.lastElementChild);
    dialog.dataset.pane = s.pane;
    dialog.toggleAttribute("data-intro", Boolean(view?.blank && !hasDraft && s.pane === "guide" && s.reader === "draft"));
    for (const control of views) {
      control.disabled = control.dataset.outlineView === "draft" && !view?.can_preview && !writing;
    }
    draft.hidden = s.reader !== "draft" || !s.draftLoaded;
    draft.readOnly = !hasDraft || !currentDraft || writing || ["apply", "apply-edit", "defer"].includes(s.action);
    original.hidden = s.reader !== "original";
    originalSource.hidden = s.reader !== "original" || !view?.has_conversion_original;
    element("outline-draft-prompt").hidden = s.reader !== "draft" || s.draftLoaded;
    controls.preview.hidden = !view || hasDraft || !view.can_preview || s.reader !== "draft" || s.draftLoaded;
    controls.preview.disabled = blocked;
    for (const control of views) {
      control.setAttribute("aria-pressed", String(control.dataset.outlineView === s.pane));
    }

    reply.disabled = !view;
    reply.placeholder = view?.blank && !view.answers.length ? "Write a line about your idea" : "Reply to Plot";
    controls.guide.disabled = reviewing || (Boolean(view?.blank && !view.answers.length) && !reply.value.trim());
    controls.propose.hidden = !hasDraft;
    controls.propose.disabled = reviewing || !reply.value.trim();
    controls.add.hidden = !hasDraft || !view.answers.length;
    controls.add.disabled = reviewing || !s.selected.size;
    for (const check of answers.querySelectorAll("input")) check.disabled = reviewing;
    presetFields.hidden = !view || (view.blank && !firstPreset);
    chooser.disabled = blocked;
    controls.transform.hidden = !view || view.blank;
    controls.transform.disabled = reviewing || chooser.value === view?.preset;
    controls.keep.hidden = !change;
    controls.keep.disabled = blocked;
    controls.switch.hidden = !change;
    controls.switch.disabled = reviewing;
    controls.switch.textContent = change ? "Change to " + presetLabels[change.preset] : "Change preset";
    controls["apply-edit"].hidden = !proposal;
    controls["apply-edit"].disabled = blocked;
    controls.apply.disabled = blocked || !hasDraft || !currentDraft;
    controls.discard.disabled = !view || writing || Boolean(s.action);
    const focus = !s.dirty && view?.guidance?.focus;
    controls.defer.hidden = !hasDraft || !focus || view.deferred?.includes(focus.section);
    controls.defer.disabled = blocked;
    element("outline-deferred").querySelectorAll("button").forEach(control => { control.disabled = blocked; });

    const focusName = s.guidance?.focus && [
      sectionLabels[s.guidance.focus.section], s.guidance.focus.detail
    ].filter(Boolean).join(" › ");
    put("outline-focus", focusName);
    put("outline-message", s.guidance?.message);
    put("outline-question", s.guidance?.question);
    put("outline-preset-reason", view?.preset_suggestion?.reason);
    put("outline-switch-reason", change?.reason);
    put("outline-edit-label", proposal ? "Suggested edit" : "Previous suggestion");
    put("outline-edit-before", s.editAdvice?.original);
    put("outline-edit-after", s.editAdvice?.replacement);
    element("outline-edit-review").hidden = !s.editAdvice;
    const info = writing ? "Plot is updating the outline. You can continue editing when it finishes." :
      s.error || (s.pending ? "Plot is preparing guidance…" : view?.notice);
    if (status.textContent !== (info || "")) status.textContent = info || "";
    status.classList.toggle("error", Boolean(s.error && !writing));
    status.hidden = !info;
    put("outline-history-warning", s.historyWarning);
    if (writing) draft.setAttribute("aria-describedby", status.id);
    else draft.removeAttribute("aria-describedby");
  }

  function retainWarning(s, result) {
    const text = result.history_warning || result.historyWarning;
    if (text && !s.historyWarning?.includes(text)) {
      s.historyWarning = s.historyWarning ? s.historyWarning + " " + text : text;
    }
  }

  function snapshot(s, result) {
    retainWarning(s, result);
    const old = s.view;
    const view = result.outline;
    if (old && view.revision < old.revision) return;
    s.view = view;
    s.pending = result.pending;
    if (result.error) s.error = result.error;
    if (view.guidance) s.guidance = view.guidance;
    if (view.proposed_edit) s.editAdvice = view.proposed_edit;
    if (!old || old.preset !== view.preset || old.preset_suggestion?.preset !== view.preset_suggestion?.preset) {
      chooser.value = view.preset_suggestion?.preset || view.preset || "novel";
    }
    if (!old || old.default_answer_id !== view.default_answer_id) {
      s.selected = new Set(view.default_answer_id ? [view.default_answer_id] : []);
    }
    if (!old || old.answers.length !== view.answers.length ||
        old.answers.some((answer, index) => answer.applied !== view.answers[index].applied)) {
      const fields = view.answers.map(answer => {
        const label = document.createElement("label");
        label.className = "editor-check";
        const check = document.createElement("input");
        check.type = "checkbox";
        check.checked = s.selected.has(answer.id);
        check.addEventListener("change", () => {
          if (check.checked) s.selected.add(answer.id);
          else s.selected.delete(answer.id);
          render(s);
        });
        label.append(check, answer.text + (answer.applied ? " · Added" : ""));
        return label;
      });
      answers.replaceChildren(...fields);
      answers.hidden = !fields.length;
    }
    if (!old || old.deferred?.join() !== view.deferred?.join()) {
      element("outline-deferred").replaceChildren(...(view.deferred || []).map(section =>
        button("Resume " + sectionLabels[section], () => perform("defer", { section, deferred: false }), "quiet")
      ));
    }
    render(s);
  }

  async function loadDocument(s, source) {
    const result = await call("document", { source });
    if (!live(s)) return;
    if (source === "draft") {
      if (s.dirty || (s.view && result.revision < s.view.revision)) return;
      s.raw = result.buffer;
      s.draftLoaded = true;
      s.loadedRevision = result.revision;
      if (draft.value !== normalizeLineEndings(result.buffer)) draft.value = result.buffer;
    } else if (s.reader === "original" && originalSource.value === source) {
      original.value = result.buffer;
    }
    render(s);
  }

  async function flushDraft(s) {
    clearTimeout(s.editTimer);
    if (s.edit) await s.edit;
    if (!live(s) || !s.dirty) return;
    const raw = s.raw;
    s.dirty = false;
    s.edit = call("edit", { revision: s.view.revision, buffer: raw }).then(result => {
      if (live(s)) {
        s.loadedRevision = result.outline.revision;
        snapshot(s, result);
      }
    }).catch(error => {
      s.dirty = true;
      throw error;
    }).finally(() => { s.edit = undefined; });
    await s.edit;
    if (s.dirty && s.raw !== raw) await flushDraft(s);
  }

  async function observe(s) {
    if (!live(s) || !s.pending) return;
    try {
      if (s.edit || s.action) {
        s.poll = setTimeout(() => observe(s), 250);
        return;
      }
      const prior = s.pending;
      const result = await call("view");
      if (!live(s)) return;
      const changed = !result.pending && result.outline.preview_open &&
        result.outline.revision !== s.loadedRevision && ["add", "transform"].includes(prior);
      s.loadingDraft = changed;
      snapshot(s, result);
      if (!s.pending && s.sent) {
        const { text, answerCount } = s.sent;
        if (reply.value === text && (!result.error || s.view.answers.length > answerCount)) {
          reply.value = "";
          render(s);
        }
        s.sent = undefined;
      }
      if (changed) {
        try {
          await loadDocument(s, "draft");
        } catch (error) {
          s.draftLoaded = false;
          throw error;
        } finally {
          s.loadingDraft = false;
          if (live(s)) render(s);
        }
        if (prior === "transform" && live(s) && s.pane === "guide") select("draft");
      }
    } catch (error) {
      if (live(s)) {
        retainWarning(s, error);
        s.error = error.message;
        render(s);
      }
    }
    if (live(s) && s.pending) s.poll = setTimeout(() => observe(s), 250);
  }

  async function perform(action, args = {}) {
    const s = current;
    if (!s?.view || s.action || pendingWrite(s)) return;
    s.action = action;
    s.error = "";
    if (["guide", "add", "propose", "transform"].includes(action)) {
      s.historyWarning = "";
      reportHistoryWarning?.("");
    }
    render(s);
    try {
      if (action !== "discard") await flushDraft(s);
      if (!live(s)) return;
      const answerCount = s.view.answers.length;
      if (action === "guide" && args.answer === null) args = { ...args, focus: draftFocus(s) };
      const result = await call(action, { revision: s.view.revision, ...args });
      if (!live(s)) return;
      retainWarning(s, result);
      if (action === "discard") {
        close(s, true);
        if (s.historyWarning) reportHistoryWarning?.(s.historyWarning);
      } else if (action === "apply") {
        close(s, false);
        replaceEditorBuffer(s.entry, result.buffer);
        if (s.historyWarning) reportHistoryWarning?.(s.historyWarning);
      } else {
        snapshot(s, result);
        if (["preview", "apply-edit", "defer"].includes(action)) {
          await loadDocument(s, "draft");
          if (action === "preview") {
            s.pane = s.reader = "draft";
            render(s);
            draft.focus();
          }
        }
        if (s.pending) {
          const text = args.answer ?? args.request;
          if (text !== undefined && text !== null) s.sent = { text, answerCount };
          clearTimeout(s.poll);
          s.poll = setTimeout(() => observe(s), 250);
        }
      }
    } catch (error) {
      if (live(s)) {
        retainWarning(s, error);
        s.error = error.message;
      } else report(error.message);
    } finally {
      s.action = undefined;
      if (live(s)) render(s);
    }
  }

  function draftFocus(s) {
    if (!s.draftLoaded || s.loadedRevision !== s.view.revision) return null;
    const offset = rawOffset(s.raw, draft.selectionStart);
    const cursor = [...s.raw.slice(0, offset)].length;
    const section = (s.view.sections || []).find(item => item.start <= cursor &&
      (cursor < item.end || (cursor === item.end && offset === s.raw.length)));
    return section && !s.view.deferred.includes(section.key) ? section.key : null;
  }

  function select(pane) {
    const s = current;
    if (!s?.view) return;
    s.pane = pane;
    if (pane !== "guide") s.reader = pane;
    render(s);
    if (pane === "guide") reply.focus();
    if (pane === "draft" && s.view.can_preview && !s.view.preview_open && !pendingWrite(s)) {
      if (s.view.blank) chooser.focus();
      else perform("preview", { preset: null });
    } else if (pane === "draft" && (s.view.preview_open || pendingWrite(s))) {
      if (s.draftLoaded && (pendingWrite(s) || s.loadedRevision === s.view.revision)) draft.focus();
      else read(s, "draft", draft);
    }
    if (pane === "original") read(s, originalSource.value, original);
  }

  async function read(s, source, target) {
    try {
      await loadDocument(s, source);
      if (live(s) && !target.hidden) target.focus();
    } catch (error) {
      if (live(s)) {
        s.error = error.message;
        render(s);
      }
    }
  }

  function close(s, restore) {
    current = undefined;
    clearTimeout(s.editTimer);
    clearTimeout(s.poll);
    dialog.close();
    if (restore) s.restore?.();
  }

  async function open(entry, restore) {
    if (current) return;
    const s = current = { entry, restore, pane: "guide", reader: "draft", selected: new Set() };
    reply.value = draft.value = original.value = "";
    originalSource.value = "original";
    answers.replaceChildren();
    dialog.showModal();
    render(s);
    try {
      const result = await call("start", { path: entry.path, buffer: entry.buffer });
      if (!live(s)) return;
      snapshot(s, result);
      reply.focus();
      if (!s.view.blank) await perform("guide", { answer: null, focus: null });
    } catch (error) {
      if (live(s)) {
        close(s, true);
        report(error.message);
      }
    }
  }

  views.forEach(control => control.addEventListener("click", () => select(control.dataset.outlineView)));
  chooser.addEventListener("change", () => { if (current) render(current); });
  originalSource.addEventListener("change", () => { if (current) read(current, originalSource.value, original); });
  reply.addEventListener("input", () => { if (current) render(current); });
  draft.addEventListener("input", event => {
    const s = current;
    if (!s || draft.readOnly) return;
    s.raw = preserveLineEndings(s.raw, draft.value);
    s.dirty = true;
    clearTimeout(s.editTimer);
    if (!event.isComposing) scheduleEdit(s);
    render(s);
  });
  draft.addEventListener("compositionend", () => { if (current?.dirty) scheduleEdit(current); });

  function scheduleEdit(s) {
    clearTimeout(s.editTimer);
    s.editTimer = setTimeout(() => flushDraft(s).catch(error => {
      if (live(s)) {
        s.error = error.message;
        render(s);
      }
    }), 160);
  }

  controls.guide.addEventListener("click", () => perform("guide", { answer: reply.value || null, focus: null }));
  controls.propose.addEventListener("click", () => perform("propose", { request: reply.value }));
  controls.preview.addEventListener("click", () => perform("preview", {
    preset: current.view.blank ? chooser.value : null
  }));
  controls.add.addEventListener("click", () => perform("add", {
    answer_ids: current.view.answers.filter(answer => current.selected.has(answer.id)).map(answer => answer.id)
  }));
  controls["apply-edit"].addEventListener("click", () => perform("apply-edit", {
    proposal_id: current.view.proposed_edit.id
  }));
  controls.defer.addEventListener("click", () => perform("defer", {
    section: current.view.guidance.focus.section, deferred: true
  }));
  controls.transform.addEventListener("click", () => perform("transform", { preset: chooser.value, proposal_id: null }));
  controls.switch.addEventListener("click", () => {
    const suggestion = current.view.switch_suggestion;
    perform("transform", { preset: suggestion.preset, proposal_id: suggestion.id });
  });
  controls.keep.addEventListener("click", () => perform("decline", { proposal_id: current.view.switch_suggestion.id }));
  controls.apply.addEventListener("click", () => {
    const { path, buffer } = editorBuffer();
    perform("apply", { path, buffer });
  });
  controls.discard.addEventListener("click", () => perform("discard"));
  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    perform("discard");
  });

  return { open, showing: () => Boolean(current), reset: () => { if (current) close(current, false); } };
}
