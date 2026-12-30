import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { checkVisualEvidence } from './visual-acceptance.mjs';
import { buildVisualPlan } from './visual-contracts.mjs';

const root = 'repos/owner/repo';
const number = 50;
const base = 'a'.repeat(40);
const head = 'b'.repeat(40);
const checkout = 'c'.repeat(40);
const tree = 'd'.repeat(40);
const repository = { id: 12, full_name: 'owner/repo' };
const workflow = { id: 98, path: '.github/workflows/visual-validation.yml', state: 'active' };
const asset = 'src/story_writing_agents/desktop_assets/shared.css';
const contractPath = 'docs/design/visual-contracts.json';
const baseline = readFileSync(new URL('../../docs/design/visual-contracts.json', import.meta.url));
const approvalUrl = 'https://github.com/owner/repo/pull/50#issuecomment-123';
const mainRef = `${root}/git/ref/heads/main`;
const mergeRef = `${root}/git/ref/pull/${number}/merge`;
const mergeCommit = `${root}/git/commits/${checkout}`;
const filesEndpoint = `${root}/pulls/${number}/files?per_page=100`;
const approvalEndpoint = `${root}/issues/comments/123`;
const contents = ref => `${root}/contents/${contractPath}?ref=${ref}`;
const runs = event => `${root}/actions/workflows/${workflow.id}/runs?event=${event}&head_sha=${event === 'pull_request' ? head : base}&per_page=100`;
const runEndpoint = id => `${root}/actions/runs/${id}`;

function pages(key, ...rows) {
  const count = rows.flat().length;
  return rows.map(page => ({ total_count: count, [key]: page }));
}

function fixture({ files = [{ filename: asset, status: 'modified' }], event = 'pull_request',
  contractBytes = baseline } = {}) {
  const pr = {
    number, state: 'open', draft: false, mergeable: true, merge_commit_sha: checkout, changed_files: files.length,
    body: '', base: { ref: 'main', sha: base, repo: repository },
    head: { ref: 'issue-49-example', sha: head, repo: repository },
  };
  const source = event === 'pull_request' ? pr.head : pr.base;
  const run = {
    id: 601, workflow_id: workflow.id, path: workflow.path, event, head_branch: source.ref, head_sha: source.sha,
    display_title: 'WebKit visual validation · PR 50', status: 'completed', conclusion: 'success',
    repository, head_repository: source.repo, run_attempt: 2,
    pull_requests: event === 'pull_request' ? [{ number }] : [],
  };
  const jobs = [
    ['Plan WebKit visual validation', 'ubuntu-24.04'],
    ['Measure WebKit visual contracts', 'macos-15'],
  ].map(([name, label]) => ({
    name, labels: [label], status: 'completed', conclusion: 'success',
    run_id: run.id, run_attempt: run.run_attempt, head_sha: run.head_sha,
  }));
  const artifacts = ['plan', 'measurements'].map((kind, index) => ({
    id: 701 + index, name: `webkit-visual-${kind}-a${run.run_attempt}`, expired: false, size_in_bytes: 1200,
    workflow_run: { id: run.id, repository_id: repository.id, head_repository_id: source.repo.id, head_sha: run.head_sha },
  }));
  const jobsEndpoint = `${runEndpoint(run.id)}/attempts/${run.run_attempt}/jobs?per_page=100`;
  const artifactsEndpoint = `${runEndpoint(run.id)}/artifacts?per_page=100`;
  const responses = new Map([
    [filesEndpoint, files],
    [mainRef, { object: { sha: base } }],
    [mergeRef, { object: { sha: checkout } }],
    [mergeCommit, { sha: checkout, tree: { sha: tree }, parents: [{ sha: base }, { sha: head }] }],
    [contents(checkout), { type: 'file', encoding: 'base64', content: contractBytes.toString('base64') }],
    [contents(base), { type: 'file', encoding: 'base64', content: baseline.toString('base64') }],
    [`${root}/actions/workflows/visual-validation.yml`, workflow],
    [runs('pull_request'), pages('workflow_runs', event === 'pull_request' ? [run] : [])],
    [runs('workflow_dispatch'), pages('workflow_runs', event === 'workflow_dispatch' ? [run] : [])],
    [runEndpoint(run.id), { ...run }],
    [jobsEndpoint, pages('jobs', jobs)],
    [artifactsEndpoint, pages('artifacts', artifacts)],
  ]);
  const paths = files.flatMap(file => [file.filename, file.previous_filename].filter(Boolean));
  const plan = buildVisualPlan({ base, head, checkout, tree, paths, contractBytes });
  const report = {
    schemaVersion: 1,
    host: { system: 'macOS', version: '15.6', architecture: 'arm64' },
    cases: plan.cases.map(({ id, expected }) => ({ id, actual: { ...expected } })),
  };
  const calls = [];
  const artifactReads = [];
  const api = (path, options) => {
    calls.push(path);
    assert.ok(responses.has(path), `Unexpected API request ${path}`);
    assert.equal(options?.pages === true, path.endsWith('per_page=100'), path);
    return structuredClone(responses.get(path));
  };
  const readArtifact = (id, name) => {
    artifactReads.push([id, name]);
    if (id === 701 && name === 'plan.json') return structuredClone(plan);
    if (id === 702 && name === 'measurements.json') return structuredClone(report);
    assert.fail(`Unexpected artifact ${id}/${name}`);
  };
  return {
    pr, run, jobs, artifacts, jobsEndpoint, artifactsEndpoint, responses, plan, report, calls, artifactReads,
    check: (reader = readArtifact) => checkVisualEvidence(pr, { root, api, readArtifact: reader }),
    readArtifact,
  };
}

test('backend-only changes return after the complete PR files listing', () => {
  const candidate = fixture({ files: [{ filename: 'src/story_writing_agents/providers/codex.py' }] });
  assert.equal(candidate.check(), undefined);
  assert.deepEqual(candidate.calls, [filesEndpoint]);
  assert.deepEqual(candidate.artifactReads, []);
  candidate.pr.changed_files++;
  assert.throws(() => candidate.check(), /Incomplete changed paths/);
});

test('current automatic evidence passes and a rename out of desktop scope still requires evidence', () => {
  const candidate = fixture({ files: [{ filename: 'docs/moved.css', previous_filename: asset, status: 'renamed' }] });
  assert.equal(candidate.check(), undefined);
  assert.deepEqual(candidate.artifactReads, [[701, 'plan.json'], [702, 'measurements.json']]);
  assert.ok(candidate.calls.includes(candidate.jobsEndpoint));
  assert.ok(candidate.calls.includes(candidate.artifactsEndpoint));
});

test('an open PR without REST merge_commit_sha uses its canonical merge ref', () => {
  const candidate = fixture();
  candidate.pr.merge_commit_sha = null;
  assert.equal(candidate.check(), undefined);
  assert.throws(() => candidate.check((id, name) => {
    if (name === 'measurements.json') candidate.responses.get(mergeRef).object.sha = head;
    return candidate.readArtifact(id, name);
  }), /merge checkout changed during evaluation/);
});

test('missing, superseding, cancelled and stale run attempts cannot authorize delivery', () => {
  const endpoint = runs('pull_request');
  const missing = fixture();
  missing.responses.set(endpoint, pages('workflow_runs', []));
  assert.throws(() => missing.check(), /visual validation is missing/i);

  for (const conclusion of ['cancelled', 'failure', null]) {
    const candidate = fixture();
    const newer = { ...candidate.run, id: 602, conclusion, status: conclusion ? 'completed' : 'in_progress' };
    const otherPR = { ...candidate.run, id: 603, display_title: 'WebKit visual validation · PR 51' };
    candidate.responses.set(endpoint, pages('workflow_runs', [otherPR, candidate.run], [newer]));
    candidate.responses.set(runEndpoint(newer.id), newer);
    assert.throws(() => candidate.check(), /602.*successful current attempt/);
    assert.deepEqual(candidate.artifactReads, []);
  }

  const stale = fixture();
  stale.responses.get(runEndpoint(stale.run.id)).run_attempt++;
  assert.throws(() => stale.check(), /successful current attempt/);
});

test('a newer run appearing during artifact review invalidates the result', () => {
  const candidate = fixture();
  const newer = { ...candidate.run, id: 602 };
  const readArtifact = (id, name) => {
    const value = candidate.readArtifact(id, name);
    if (name === 'measurements.json') {
      candidate.responses.set(runs('pull_request'), pages('workflow_runs', [newer, candidate.run]));
      candidate.responses.set(runEndpoint(newer.id), newer);
    }
    return value;
  };
  assert.throws(() => candidate.check(readArtifact), /changed during evaluation/i);
});

test('missing jobs and wrong attempt, commit or runner for a required job fail', () => {
  for (const change of [{ run_attempt: 1 }, { head_sha: base }, { labels: ['ubuntu-24.04'] },
    { conclusion: 'cancelled' }, null]) {
    const candidate = fixture();
    const [planner, measurement] = candidate.jobs;
    const jobs = change ? [planner, { ...measurement, ...change }] : [planner];
    candidate.responses.set(candidate.jobsEndpoint, pages('jobs', jobs));
    assert.throws(() => candidate.check(), /current visual job: Measure WebKit visual contracts/, JSON.stringify(change));
  }
});

test('missing, duplicate, expired and misattributed artifacts fail the current attempt', () => {
  const { artifacts } = fixture();
  const [plan, report] = artifacts;
  for (const available of [
    [plan],
    [plan, { ...report, name: 'webkit-visual-measurements-a1' }],
    [plan, report, { ...report, id: 703 }],
    [plan, { ...report, expired: true }],
    [plan, { ...report, workflow_run: { ...report.workflow_run, head_sha: base } }],
  ]) {
    const candidate = fixture();
    candidate.responses.set(candidate.artifactsEndpoint, pages('artifacts', available));
    assert.throws(() => candidate.check(), /unique current visual artifact: webkit-visual-measurements-a2/);
  }
});

test('current main, ordered parents, merge tree, contract hash and measurements must agree', () => {
  const moved = fixture();
  moved.responses.get(mainRef).object.sha = head;
  assert.throws(() => moved.check(), /main moved/);

  const wrongRef = fixture();
  wrongRef.responses.get(mergeRef).object.sha = head;
  assert.throws(() => wrongRef.check(), /merge checkout is unavailable/);

  const swapped = fixture();
  swapped.responses.get(mergeCommit).parents.reverse();
  assert.throws(() => swapped.check(), /different parents/);

  for (const change of [{ tree: base }, { contractSha256: '0'.repeat(64) }, { cases: [] }]) {
    const candidate = fixture();
    Object.assign(candidate.plan, change);
    assert.throws(() => candidate.check(), /plan does not match the current merge tree, contract or cases/);
  }

  const mismatch = fixture();
  mismatch.report.cases.find(item => item.id === 'webkit.rail.light').actual['menu.documentsHeight'] = 34;
  assert.throws(() => mismatch.check(), /webkit\.rail\.light "menu\.documentsHeight": expected 31, got 34/);

  const incomplete = fixture();
  incomplete.report.cases.pop();
  assert.throws(() => incomplete.check(), /missing measurement case/);
});

test('producer changes only accept trusted manual evidence from current main', () => {
  for (const filename of [workflow.path, 'tools/check_webkit_document_rail.swift',
    '.github/scripts/visual-contracts.mjs', '.github/scripts/visual-contracts.test.mjs']) {
    const files = [{ filename, status: 'modified' }];
    assert.throws(() => fixture({ files }).check(), /Run WebKit visual validation on main/);
    const trusted = fixture({ files, event: 'workflow_dispatch' });
    assert.equal(trusted.check(), undefined);
    trusted.responses.get(runEndpoint(trusted.run.id)).head_branch = 'topic';
    assert.throws(() => trusted.check(), /successful current attempt/);
  }
});

function contractChange(change) {
  const contract = JSON.parse(baseline);
  change(contract);
  return fixture({ files: [{ filename: contractPath, status: 'modified' }], contractBytes: Buffer.from(JSON.stringify(contract)) });
}

function approve(candidate) {
  candidate.pr.body = `## Verification\nVisual contract approval: ${approvalUrl}`;
  candidate.responses.set(approvalEndpoint, {
    html_url: approvalUrl, issue_url: `https://api.github.com/${root}/issues/${number}`, author_association: 'COLLABORATOR',
    body: `Visual contract approved: ${head} ${candidate.plan.contractSha256}`,
  });
}

test('baseline edits require a single current approval on the same PR by a collaborator', () => {
  const candidate = contractChange(contract => { contract.cases[0].expected['rail.width']++; });
  assert.throws(() => candidate.check(), /Record a current Visual contract approval/);
  approve(candidate);
  assert.equal(candidate.check(), undefined);

  const comment = structuredClone(candidate.responses.get(approvalEndpoint));
  for (const change of [
    { body: comment.body.replace(head, base) },
    { body: `Visual contract approved: ${head} ${'0'.repeat(64)}` },
    { issue_url: `https://api.github.com/${root}/issues/51` },
    { author_association: 'CONTRIBUTOR' },
  ]) {
    candidate.responses.set(approvalEndpoint, { ...comment, ...change });
    assert.throws(() => candidate.check(), /approval does not match/);
  }
  candidate.responses.set(approvalEndpoint, comment);
  candidate.pr.body += `\nVisual contract approval: ${approvalUrl}`;
  assert.throws(() => candidate.check(), /Record a current Visual contract approval/);
});

test('baseline approval cannot remove a registered case or observation', () => {
  for (const change of [
    contract => { contract.cases.pop(); },
    contract => { delete contract.cases[0].expected['rail.width']; },
  ]) {
    const candidate = contractChange(change);
    approve(candidate);
    assert.throws(() => candidate.check(), /Do not remove registered visual coverage/);
  }
});


const localId = 124;
const localEndpoint = `${root}/issues/comments/${localId}`;
const localUrl = `https://github.com/owner/repo/pull/50#issuecomment-${localId}`;
const adminEndpoint = `${root}/collaborators/reviewer/permission`;

function localFixture() {
  const candidate = fixture({ event: 'workflow_dispatch' });
  candidate.run.conclusion = 'failure';
  candidate.responses.set(runEndpoint(candidate.run.id), { ...candidate.run });
  Object.assign(candidate.jobs[1], { conclusion: 'cancelled', runner_id: 0, runner_name: '', steps: [] });
  candidate.artifacts.pop();
  candidate.responses.set(candidate.artifactsEndpoint, pages('artifacts', candidate.artifacts));
  candidate.pr.body = `## Verification\nLocal WebKit visual evidence: ${localUrl}`;
  const user = { login: 'reviewer', id: 321, type: 'User' };
  const created = '2026-12-30T04:00:00Z';
  const comment = {
    id: localId, html_url: localUrl, issue_url: `https://api.github.com/${root}/issues/${number}`,
    user, created_at: created, updated_at: created,
  };
  const receipt = { runId: candidate.run.id, attempt: candidate.run.run_attempt, plan: candidate.plan, measurements: candidate.report };
  function updateReceipt() {
    comment.body = 'Reviewed local measurements.\n\n```webkit-visual-evidence\n' +
      JSON.stringify(receipt) + '\n```';
    candidate.responses.set(localEndpoint, comment);
  }
  candidate.responses.set(adminEndpoint, { permission: 'admin', user });
  updateReceipt();
  return { ...candidate, receipt, comment, updateReceipt };
}

test('administrator-approved local measurements use the current successful plan when no runner was assigned', () => {
  const candidate = localFixture();
  assert.equal(candidate.check(), undefined);
  assert.deepEqual(candidate.artifactReads, [[701, 'plan.json']]);
});

test('local evidence cannot replace running, failed or assigned measurement jobs', () => {
  for (const change of [
    { conclusion: 'failure' },
    { runner_id: 92 },
    { runner_name: 'macOS runner' },
    { steps: [{ name: 'Set up job' }] },
    { run_attempt: 1 },
  ]) {
    const candidate = localFixture();
    Object.assign(candidate.jobs[1], change);
    assert.throws(() => candidate.check(), /before a macOS runner was assigned|current visual job/);
  }
  const pending = localFixture();
  pending.responses.get(runEndpoint(pending.run.id)).status = 'in_progress';
  assert.throws(() => pending.check(), /no successful current attempt/);

  const external = localFixture();
  external.pr.head.repo = { ...repository, id: 777 };
  assert.throws(() => external.check(), /no successful current attempt/);
});

test('local proof requires matching attempts, plans and complete passing measurements', () => {
  for (const [change, expected] of [
    [candidate => candidate.receipt.runId++, /current run attempt and plan/],
    [candidate => candidate.receipt.attempt++, /current run attempt and plan/],
    [candidate => { candidate.receipt.plan = { ...candidate.plan, tree: head }; }, /current run attempt and plan/],
    [candidate => candidate.receipt.measurements.cases.pop(), /missing measurement case/],
    [candidate => { candidate.receipt.measurements.cases[0].actual['menu.documentsHeight'] = 0; }, /expected 31, got 0/],
  ]) {
    const candidate = localFixture();
    change(candidate);
    candidate.updateReceipt();
    assert.throws(() => candidate.check(), expected);
  }

  const lostPlan = localFixture();
  lostPlan.artifacts[0].expired = true;
  assert.throws(() => lostPlan.check(), /Missing unique current visual artifact/);
});

test('invalid or changed local approvals cannot authorize a PR', () => {
  for (const change of [
    { id: localId + 1 },
    { issue_url: `https://api.github.com/${root}/issues/51` },
    { updated_at: '2026-12-30T04:01:00Z' },
    { user: { login: 'reviewer', id: 321, type: 'Bot' } },
  ]) {
    const candidate = localFixture();
    Object.assign(candidate.comment, change);
    assert.throws(() => candidate.check(), /unedited individual approval/);
  }
  const demoted = localFixture();
  demoted.responses.get(adminEndpoint).permission = 'write';
  assert.throws(() => demoted.check(), /current repository administrator/);

  const deleted = localFixture();
  deleted.responses.set(localEndpoint, {});
  assert.throws(() => deleted.check(), /unedited individual approval/);

  const duplicated = localFixture();
  duplicated.pr.body += `\nLocal WebKit visual evidence: ${localUrl}`;
  assert.throws(() => duplicated.check(), /no successful current attempt/);

  const changed = localFixture();
  let calls = 0;
  const api = path => {
    if (path === localEndpoint && ++calls === 2) {
      changed.comment.body += '\nCorrection';
    }
    return structuredClone(changed.responses.get(path));
  };
  assert.throws(() => checkVisualEvidence(changed.pr, { root, api, readArtifact: changed.readArtifact }),
    /approval changed during evaluation/);
});

test('a successful current hosted run takes precedence over local evidence', () => {
  const candidate = fixture({ event: 'workflow_dispatch' });
  candidate.pr.body = `## Verification\nLocal WebKit visual evidence: ${localUrl}`;
  assert.equal(candidate.check(), undefined);
  assert.deepEqual(candidate.artifactReads, [[701, 'plan.json'], [702, 'measurements.json']]);
  assert.ok(!candidate.calls.includes(localEndpoint));
});
