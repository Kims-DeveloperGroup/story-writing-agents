import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { checkDiscovery } from './requirements-discovery-check.mjs';

const issue = 'Requirements discovery: delegated\nDiscovery rationale: new behavior\nDiscovery collaboration: COMPLETED\nDiscovery evidence: agreed v1, DC and RC verified\n';
const evidenceRows = (prefix, n) => Array.from({length: n}, (_, index) =>
  '| ' + prefix + '-' + String(index + 1).padStart(2, '0') + ' | SATISFIED — section | SATISFIED — checked |',
).join('\n');

function summary() {
  return `## Conclusion and scope

| Item | Record |
|---|---|
| Discovery | example |
| Participants | root and analyst |
| User authority | delegated |
| Specification | v1 |
| Collaboration state | COMPLETED |
| Reviews | 1 |
| Root discovery verification | COMPLETE — checked topic outcomes |
| Root specification verification | ACCEPTED — v1 |

## Initial discovery lists

| Actor | Entry | Topic |
|---|---|---|
| Root | R-1 | Partial response |
| Analyst | A-1 | Display boundaries |
| Analyst | A-2 | Confirmed scope |

## Topic index

| Topic | Decision | Discussion | Initial entries | Discovery rounds | Proposal and root review | Decision and impact |
|---|---|---|---|---|---|---|
| T-1 Display | AGREED | topic-1.md | R-1, A-1 | 2 | proposed and reviewed | accepted for AC-1 |
| T-2 Scope | REUSED | topic-2.md | A-2 | 0 | existing decision | existing requirement |

## Discovery completion

| DC | Analyst disposition and evidence | Root result |
|---|---|---|
${evidenceRows('DC', 7)}

## Completion assessment and remaining work

| RC | Analyst disposition and evidence | Root result for the same version |
|---|---|---|
${evidenceRows('RC', 10)}

## Exchanged work messages

<details>
<summary>Actual excerpt</summary>

## Topic index
| Topic | Decision | Discussion |
|---|---|---|
| unrelated | not part of report | excerpt |
</details>
`;
}

test('completed record covers both independent lists and all criteria', () => {
  assert.deepEqual(checkDiscovery(issue, summary()), []);
});

test('derived topic and specification-only issue have separate provenance and counts', () => {
  const extra = '| T-3 New boundary | AGREED | local | derived:T-1 | 1 | proposal and review | accepted |\n' +
    '| T-4 Review finding | AGREED | local | review:1 | 0 | reviewed and accepted | incorporated |\n';
  const record = summary().replace('## Discovery completion', extra + '\n## Discovery completion');
  assert.deepEqual(checkDiscovery(issue, record), []);
  assert.match(checkDiscovery(issue, record.replace('derived:T-1', 'derived:T-99')).join(), /Invalid derived topic/);
  assert.match(checkDiscovery(issue, record.replace('review:1', 'review:2')).join(), /invalid specification review/);
});

test('unmatched entries, unresolved states, missing evidence, and excessive rounds are visible', () => {
  const record = summary().replace('R-1, A-1', 'R-1').replace('| AGREED |', '| NEEDS_INPUT |')
    .replace('| 2 | proposed and reviewed |', '| 3 | {{pending}} |');
  const warnings = checkDiscovery(issue, record).join('\n');
  assert.match(warnings, /Unaccounted initial entry: A-1/);
  assert.match(warnings, /unresolved state/);
  assert.match(warnings, /invalid discovery round count/);
  assert.match(warnings, /missing reference or decision evidence/);
});

test('a premature draft, absent independent list, or missing DC/RC assessment cannot look complete', () => {
  const record = summary().replace('| Analyst | A-1 | Display boundaries |\n', '')
    .replace('| Analyst | A-2 | Confirmed scope |\n', '')
    .replace('COMPLETE — checked topic outcomes', 'PENDING — work remains')
    .replace('| DC-07 | SATISFIED — section | SATISFIED — checked |', '')
    .replace('| RC-10 | SATISFIED — section | SATISFIED — checked |', '');
  const warnings = checkDiscovery(issue, record).join('\n');
  for (const finding of [/Missing independent list/, /Root discovery verification/, /DC-07/, /RC-10/]) {
    assert.match(warnings, finding);
  }
  assert.match(checkDiscovery(issue).join(), /local summary unavailable/);
});

test('N/A is permitted with RC evidence, but DC must be satisfied', () => {
  const record = summary().replace('| RC-07 | SATISFIED — section | SATISFIED — checked |',
    '| RC-07 | N/A — irrelevant | N/A — confirmed |');
  assert.deepEqual(checkDiscovery(issue, record), []);
  assert.match(checkDiscovery(issue, record.replace('| DC-07 | SATISFIED — section |', '| DC-07 | N/A — irrelevant |')).join(), /DC-07/);
});

test('skip, reuse, and root substitution require a disclosed basis without invented analyst evidence', () => {
  for (const mode of ['skipped', 'reused', 'root_fallback']) {
    const state = mode === 'root_fallback' ? 'COMPLETED' : 'NOT_APPLICABLE';
    assert.deepEqual(checkDiscovery('Requirements discovery: ' + mode + '\nDiscovery rationale: applicable basis\nDiscovery collaboration: ' + state + '\nDiscovery evidence: actual assessment'), []);
  }
  assert.match(checkDiscovery('Requirements discovery: skipped').join(), /Discovery evidence/);
  assert.match(checkDiscovery('Requirements discovery: unknown\nDiscovery evidence: basis').join(), /valid Requirements discovery/);
});

test('malformed table separators, placeholder evidence, and circular parents are reported', () => {
  const missingSeparator = summary().replace('|---|---|---|---|---|---|---|\n', '');
  assert.match(checkDiscovery(issue, missingSeparator).join(), /Invalid table separator/);
  assert.match(checkDiscovery(issue, summary().replace('| RC-07 | SATISFIED — section |', '| RC-07 | N/A — — |')).join(), /RC-07/);
  const circular = '| T-3 Third | AGREED | local | derived:T-4 | 1 | review | accepted |\n' +
    '| T-4 Fourth | AGREED | local | derived:T-3 | 1 | review | accepted |\n';
  assert.match(checkDiscovery(issue, summary().replace('## Discovery completion', circular + '\n## Discovery completion')).join(), /Circular derived topic/);
  assert.match(checkDiscovery(issue.replace('COMPLETED', 'NEEDS_INPUT'), summary()).join(), /Collaboration/);
  assert.match(checkDiscovery(issue.replace('Discovery rationale: new behavior\n', ''), summary()).join(), /Discovery rationale/);
});

test('CLI exit statuses distinguish complete metadata, omission and file failure', () => {
  const directory = mkdtempSync(join(tmpdir(), 'discovery-check-'));
  try {
    const script = fileURLToPath(new URL('./requirements-discovery-check.mjs', import.meta.url));
    const issueFile = join(directory, 'issue.md');
    const summaryFile = join(directory, 'summary.md');
    writeFileSync(issueFile, issue);
    writeFileSync(summaryFile, summary());
    assert.equal(spawnSync(process.execPath, [script, issueFile, summaryFile]).status, 0);
    assert.equal(spawnSync(process.execPath, [script, issueFile]).status, 1);
    assert.equal(spawnSync(process.execPath, [script, issueFile, join(directory, 'missing.md')]).status, 2);
  } finally {
    rmSync(directory, {recursive: true, force: true});
  }
});
