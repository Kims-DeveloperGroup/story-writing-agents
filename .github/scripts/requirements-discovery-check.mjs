// Advisory checks of the documented local Markdown records. Root verifies the
// actual discovery and agreement; this tool reports recording inconsistencies.
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';

const finalStates = new Set(['AGREED', 'REUSED', 'EXCLUDED', 'DEFERRED']);
const allStates = new Set([...finalStates, 'UNEXPLORED', 'IN_DISCUSSION', 'NEEDS_INPUT']);

function table(text, heading, columns, problems) {
  const lines = text.split(/\r?\n/);
  const start = lines.indexOf('## ' + heading);
  const end = lines.findIndex((line, index) => index > start && line.startsWith('## '));
  const rows = start < 0 ? [] : lines.slice(start + 1, end < 0 ? undefined : end)
    .filter(line => line.startsWith('|') && line.endsWith('|'))
    .map(line => line.slice(1, -1).split(/(?<!\\)\|/).map(cell => cell.trim()));
  // Select the requested table even when the section contains other tables.
  const header = rows.findIndex(row => columns.every((name, i) => row[i] === name));
  if (header < 0) {
    problems.push('Missing table: ' + heading + ' (' + columns.join(', ') + ')');
    return [];
  }
  const separator = rows[header + 1];
  if (!separator || separator.length !== columns.length ||
      !separator.every(cell => /^:?-{3,}:?$/.test(cell))) {
    problems.push('Invalid table separator: ' + heading);
    return [];
  }
  const result = [];
  for (const row of rows.slice(header + 2)) {
    if (row.length !== columns.length) {
      problems.push('Invalid row width: ' + heading);
      continue;
    }
    result.push(row);
  }
  return result;
}

function present(value) {
  return Boolean(value?.trim()) && !value.includes('{{') && !/^[-–—]+$/.test(value);
}

function assessment(rows, prefix, count, allowNA, problems) {
  for (let i = 1; i <= count; i++) {
    const id = prefix + '-' + String(i).padStart(2, '0');
    const matching = rows.filter(row => row[0] === id);
    const valid = value => {
      const match = value.match(allowNA ? /^(SATISFIED|N\/A)\s*[—–:]\s*(.+)$/ : /^(SATISFIED)\s*[—–:]\s*(.+)$/);
      return Boolean(match && present(match[2]));
    };
    if (matching.length !== 1 || !matching[0].slice(1).every(valid)) {
      problems.push(id + ': missing or unresolved analyst/root assessment with evidence');
    }
  }
  if (rows.length !== count) problems.push(prefix + ': unexpected assessment row count');
}

export function checkDiscovery(issue, summary) {
  const problems = [];
  const modeLines = [...issue.matchAll(/^Requirements discovery:\s*(\S+)\s*$/gm)];
  const evidenceLines = [...issue.matchAll(/^Discovery evidence:[ \t]*(.*)$/gm)];
  const rationaleLines = [...issue.matchAll(/^Discovery rationale:[ \t]*(.*)$/gm)];
  const stateLines = [...issue.matchAll(/^Discovery collaboration:[ \t]*(\S+)\s*$/gm)];
  const mode = modeLines[0]?.[1];
  if (modeLines.length !== 1 || !['delegated', 'reused', 'skipped', 'root_fallback'].includes(mode)) {
    problems.push('Issue: record one valid Requirements discovery disposition');
  }
  if (evidenceLines.length !== 1 || !present(evidenceLines[0]?.[1])) {
    problems.push('Issue: record Discovery evidence');
  }
  if (rationaleLines.length !== 1 || !present(rationaleLines[0]?.[1])) {
    problems.push('Issue: record Discovery rationale');
  }
  const state = stateLines[0]?.[1];
  const expectedState = ['reused', 'skipped'].includes(mode) ? 'NOT_APPLICABLE' : 'COMPLETED';
  if (stateLines.length !== 1 || state !== expectedState) {
    problems.push('Issue: Discovery collaboration is not recorded as ' + expectedState);
  }
  if (mode !== 'delegated') return problems;
  if (!summary) return [...problems, 'Delegated discovery: local summary unavailable'];

  // The actual-message section can contain arbitrary copied Markdown, including
  // headings/tables which must not be interpreted as current summary records.
  const record = summary.split(/^## Exchanged work messages\s*$/m)[0];
  const metadataRows = table(record, 'Conclusion and scope', ['Item', 'Record'], problems);
  const metadata = new Map(metadataRows);
  for (const name of ['Discovery', 'Participants', 'User authority', 'Specification']) {
    if (!present(metadata.get(name))) problems.push('Summary: missing ' + name);
  }
  if (metadataRows.length !== metadata.size) problems.push('Summary: duplicate metadata item');
  if (metadata.get('Collaboration state') !== 'COMPLETED' || metadata.get('Collaboration state') !== state) {
    problems.push('Collaboration is not recorded as COMPLETED');
  }
  if (!/^[1-3]$/.test(metadata.get('Reviews') ?? '')) problems.push('Specification review count must be 1–3');
  for (const [name, state] of [['Root discovery verification', 'COMPLETE'], ['Root specification verification', 'ACCEPTED']]) {
    const value = metadata.get(name);
    if (!present(value) || (!value.startsWith(state + ' — ') || !present(value.slice(state.length + 3)))) problems.push('Missing verified ' + name);
  }

  const initial = table(record, 'Initial discovery lists', ['Actor', 'Entry', 'Topic'], problems);
  const entries = new Set();
  for (const [actor, ref, topic] of initial) {
    const format = actor === 'Root' ? /^R-[1-9]\d*$/ : actor === 'Analyst' ? /^A-[1-9]\d*$/ : null;
    if (!format?.test(ref) || entries.has(ref) || !present(topic)) problems.push('Invalid initial entry: ' + ref);
    entries.add(ref);
  }
  for (const prefix of ['R-', 'A-']) {
    if (![...entries].some(entry => entry.startsWith(prefix))) problems.push('Missing independent list: ' + prefix);
  }

  const topics = table(record, 'Topic index',
    ['Topic', 'Decision', 'Discussion', 'Initial entries', 'Discovery rounds', 'Proposal and root review', 'Decision and impact'],
    problems);
  if (!topics.length) problems.push('Missing integrated topics');
  const ids = new Set();
  const referenced = new Set();
  const parentRefs = [];
  for (const [label, state, discussion, refs, rounds, review, impact] of topics) {
    const id = label.match(/^T-[1-9]\d*\b/)?.[0];
    if (!id || ids.has(id)) problems.push('Invalid or duplicate topic: ' + label);
    ids.add(id);
    if (!allStates.has(state)) problems.push(label + ': invalid state');
    else if (!finalStates.has(state)) problems.push(label + ': unresolved state ' + state);
    const sourceRefs = refs.split(',').map(value => value.trim());
    const reviewOnly = sourceRefs.length === 1 && /^review:[1-3]$/.test(sourceRefs[0]);
    if (!/^[0-2]$/.test(rounds) ||
        (reviewOnly ? rounds !== '0' : state === 'AGREED' && rounds === '0')) {
      problems.push(label + ': invalid discovery round count');
    }
    for (const value of [discussion, refs, review, impact]) {
      if (!present(value)) problems.push(label + ': missing reference or decision evidence');
    }
    for (const ref of sourceRefs) {
      if (reviewOnly) {
        if (Number(ref.slice(7)) > Number(metadata.get('Reviews'))) {
          problems.push(label + ': invalid specification review reference');
        }
      } else if (ref.startsWith('derived:')) parentRefs.push([id, ref.slice(8)]);
      else if (entries.has(ref)) referenced.add(ref);
      else problems.push(label + ': unmatched initial entry ' + ref);
    }
  }
  for (const entry of entries) {
    if (!referenced.has(entry)) problems.push('Unaccounted initial entry: ' + entry);
  }
  const parents = new Map();
  for (const [id, parent] of parentRefs) {
    if (!parents.has(id)) parents.set(id, []);
    parents.get(id).push(parent);
  }
  for (const [id, parent] of parentRefs) {
    if (!ids.has(parent)) {
      problems.push('Invalid derived topic reference: ' + id + ' -> ' + parent);
      continue;
    }
    const pending = [parent];
    const seen = new Set();
    while (pending.length) {
      const ancestor = pending.pop();
      if (ancestor === id) {
        problems.push('Circular derived topic reference: ' + id + ' -> ' + parent);
        break;
      }
      if (seen.has(ancestor)) continue;
      seen.add(ancestor);
      pending.push(...(parents.get(ancestor) ?? []));
    }
  }

  assessment(table(record, 'Discovery completion', ['DC', 'Analyst disposition and evidence', 'Root result'], problems),
    'DC', 7, false, problems);
  assessment(table(record, 'Completion assessment and remaining work',
    ['RC', 'Analyst disposition and evidence', 'Root result for the same version'], problems),
    'RC', 10, true, problems);
  return problems;
}

async function main(args) {
  if (args.length < 1 || args.length > 2) {
    console.error('Usage: requirements-discovery-check.mjs ISSUE_FILE [SUMMARY_FILE]');
    return 2;
  }
  try {
    const issue = await readFile(args[0], 'utf8');
    const summary = args[1] ? await readFile(args[1], 'utf8') : undefined;
    const problems = checkDiscovery(issue, summary);
    for (const problem of problems) console.warn('Discovery evidence: ' + problem);
    if (!problems.length) console.log('Discovery evidence structure checked.');
    return problems.length ? 1 : 0;
  } catch (error) {
    console.warn('Discovery evidence unavailable: ' + error.message);
    return 2;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exitCode = await main(process.argv.slice(2));
}
