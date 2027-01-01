"use strict";

// Keep visibility evidence local to the open view. Only confirmed read state
// and a content-relative position cross the desktop persistence boundary.
function outlineReadingState() {
  return {
    groups: [], unread: new Set(), restoredUnread: new Set(), arrived: new Set(),
    proposals: new Map(), pending: [], stable: new Map(),
    checked: new Map(), loaded: false, touched: false, intent: null, directWait: false
  };
}

const outlineReadingTolerance = 1;

function outlineReadingVisible(group, view) {
  return group.parts.some(part => {
    const { top, bottom } = part.getBoundingClientRect();
    return bottom > view.edge && top < view.edge + view.height;
  });
}

function outlineReadingStartsInView(group, view) {
  const top = group.parts[0].getBoundingClientRect().top;
  return top >= view.edge - outlineReadingTolerance && top < view.edge + view.height - outlineReadingTolerance;
}

function outlineReadingCurrent(groups, view) {
  if (!view) return null;
  return groups.find(group => group.parts.at(-1).getBoundingClientRect().bottom > view.edge + outlineReadingTolerance)
    ?? groups.at(-1) ?? null;
}

function outlineReadingContent(group) {
  const selector = "p, summary, ul, ol, pre, blockquote, .outline-prior-before, .outline-prior-after, " +
    ".outline-proposal-text";
  const blocks = group.parts.flatMap(part => [
    ...(part.matches(selector) ? [part] : []), ...part.querySelectorAll(selector)
  ]).filter(block => !block.closest(".response-metadata, .outline-read-actions"));
  return blocks.length ? blocks : group.parts;
}

function outlineReadingAnchor(parts, view, key, bounds) {
  if (!parts.length || !view) return null;
  const section = parts.findIndex(part => {
    const rect = bounds(part);
    return rect.height > 0 && rect.bottom > view.edge && rect.top < view.edge + view.height;
  });
  if (section < 0) return null;
  const rect = bounds(parts[section]);
  const offset = rect.top - view.edge;
  return { key, offset, section, ratio: offset < 0 ? Math.max(0, Math.min(1, -offset / Math.max(1, rect.height))) : 0 };
}

function outlineReadingLines(group, visit) {
  for (const [partIndex, part] of group.parts.entries()) {
    const walker = document.createTreeWalker(part, NodeFilter.SHOW_TEXT);
    let index = 0;
    for (let text = walker.nextNode(); text; text = walker.nextNode()) {
      const textIndex = index++;
      const parent = text.parentElement;
      if (!parent || !text.data.trim() ||
          parent.closest("[hidden], button, .response-metadata, .outline-read-actions")) continue;
      const collapsed = parent.closest("details:not([open])");
      if (collapsed && !collapsed.querySelector("summary")?.contains(parent)) continue;
      const range = document.createRange();
      range.selectNodeContents(text);
      const boxes = [...range.getClientRects()].filter(rect => rect.height > 0 && rect.width > 0);
      if (!boxes.length) continue;
      const key = JSON.stringify([partIndex, textIndex, text.data, boxes.length]);
      for (const [line, rect] of boxes.entries()) visit(key, line, rect);
    }
  }
}

function outlineReadingSample(state, view, now) {
  let active = false;
  const confirmed = [];
  for (const group of state.groups) {
    if (!state.unread.has(group.key) || !outlineReadingVisible(group, view)) {
      state.stable.delete(group.key);
      continue;
    }
    active = true;
    const first = group.parts[0].getBoundingClientRect();
    const last = group.parts.at(-1).getBoundingClientRect();
    const full = first.top >= view.edge - outlineReadingTolerance &&
      last.bottom <= view.edge + view.height + outlineReadingTolerance;
    const short = last.bottom - first.top <= view.height + outlineReadingTolerance;
    if (short && !full) {
      state.stable.delete(group.key);
      continue;
    }
    const stamp = [first.top, last.bottom, view.edge, view.width, view.height, view.content];
    const stable = state.stable.get(group.key);
    if (!stable || stamp.some((value, index) => value !== stable.stamp[index])) {
      state.stable.set(group.key, { stamp, since: now, counted: false });
      continue;
    }
    if (short) {
      if (now - stable.since >= 2000) confirmed.push(group.key);
      continue;
    }
    // A fast pass contributes nothing. A pause credits the visible lines,
    // and a later visit can fill missing lines without losing previous pauses.
    if (stable.counted || now - stable.since < 650) continue;
    stable.counted = true;
    const checked = state.checked.get(group.key) ?? new Map();
    state.checked.set(group.key, checked);
    let all = true, lines = 0;
    outlineReadingLines(group, (key, line, rect) => {
      lines += 1;
      const visited = checked.get(key) ?? new Set();
      checked.set(key, visited);
      if (rect.top >= view.edge - outlineReadingTolerance &&
          rect.bottom <= view.edge + view.height + outlineReadingTolerance) visited.add(line);
      if (!visited.has(line)) all = false;
    });
    if (all && lines) confirmed.push(group.key);
  }
  return { active, confirmed };
}
