import { strict as assert } from 'node:assert';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { checkCompletion, checkPullRequest, completionReference } from './acceptance-gate.mjs';

const repository = 'owner/repo';
const head = 'a'.repeat(40);
const evidence = 'https://github.com/owner/repo/pull/50#issuecomment-70';
const results = '- [x] **A1** ' + evidence + '\n- [x] **A2** ' + evidence;

function records({ design = false, mode = 'complete', verification = results, issueTask = '[x]' } = {}) {
  return {
    pr: {
      number: 50,
      html_url: 'https://github.com/owner/repo/pull/50',
      changed_files: 0,
      state: 'open',
      draft: false,
      base: { ref: 'main', sha: 'b'.repeat(40) },
      head: { sha: head, ref: 'issue-49-thing', repo: { full_name: repository } },
      commits: 1,
      body: '## Verification\nCandidate head: ' + head + '\n' + verification +
        '\n## Related Issue\nRefs #49\n\nDelivery: ' + mode,
    },
    issue: {
      number: 49,
      state: 'open',
      body: '## Implementation summary\nDesign impact: ' + (design ? 'required' : 'not_required') +
        '\n## Acceptance criteria\n- [x] **A1** Render\n- ' + issueTask + ' **A2** Save' +
        '\n## Related work and verification plan\nCompletion evidence: ' + evidence,
    },
  };
}

test('complete delivery requires every matching Issue and PR criterion, evidence and current head', () => {
  const { issue, pr } = records();
  assert.deepEqual(checkPullRequest(pr, issue), []);
  assert.match(checkPullRequest(pr, records({ issueTask: '[ ]' }).issue).join('\n'), /A2: Issue acceptance checkbox is open/);
  const missing = records({ verification: results.replaceAll(evidence, 'missing') });
  assert.match(checkPullRequest(missing.pr, missing.issue).join('\n'), /A1: verification evidence link is missing/);
  const stale = { ...pr, head: { ...pr.head, sha: 'c'.repeat(40) } };
  assert.match(checkPullRequest(stale, issue).join('\n'), /current candidate head/);
});

test('partial delivery requires an owner and next step and rejects automatic closure', () => {
  const partial = records({ mode: 'partial', issueTask: '[ ]',
    verification: '- [x] **A1** ' + evidence + '\n- [ ] **A2** Owner: @owner Next: validate both apps' });
  assert.deepEqual(checkPullRequest(partial.pr, partial.issue), []);
  assert.match(checkPullRequest(partial.pr, partial.issue, ['Fixes #49']).join('\n'), /automatic Issue closing/);
  partial.pr.body = partial.pr.body.replace('Owner: @owner Next: validate both apps', 'pending');
  assert.match(checkPullRequest(partial.pr, partial.issue).join('\n'), /A2: remaining work/);
});

test('design QA is required and hidden or duplicate rows do not pass', () => {
  const { issue, pr } = records({ design: true });
  assert.match(checkPullRequest(pr, issue).join('\n'), /independent design QA evidence is missing/);
  pr.body = pr.body.replace('## Verification', '## Verification\nIndependent design QA: ' + evidence);
  assert.match(checkPullRequest(pr, issue).join('\n'), /UI-BIND-01: check the design asset binding criterion/);
  pr.state = 'closed';
  assert.deepEqual(checkPullRequest(pr, issue), []);
  const copied = { ...pr, body: pr.body.replace(results, '<!-- ' + results + ' -->') };
  assert.match(checkPullRequest(copied, issue).join('\n'), /no acceptance criteria/);
  pr.body = pr.body.replace(results, results + '\n' + results);
  assert.match(checkPullRequest(pr, issue).join('\n'), /duplicate criterion A1/);
});

function bindingRecords() {
  const { issue, pr } = records({ design: true,
    verification: 'Independent design QA: ' + evidence + '\n' + results + '\n- [x] **UI-BIND-01** ' + evidence });
  issue.body = issue.body.replace('## Acceptance criteria', '## Acceptance criteria\n- [x] **UI-BIND-01** Bind shared styles');
  const review = {
    html_url: evidence,
    author_association: 'MEMBER',
    body: 'Design asset bindings verified: ' + head + '\n' +
      'Figma binding scope: https://www.figma.com/design/fileKey?node-id=42-7',
  };
  return { issue, pr, review };
}

test('design bindings require a current collaborator review for the same PR and a Figma node', () => {
  const { issue, pr, review } = bindingRecords();
  assert.deepEqual(checkPullRequest(pr, issue, [], review), []);
  for (const badReview of [undefined, { ...review, author_association: 'NONE' },
    { ...review, html_url: review.html_url.replace('/pull/50', '/pull/51') }]) {
    assert.match(checkPullRequest(pr, issue, [], badReview).join('\n'), /UI-BIND-01: link an independent design QA comment/);
  }
  for (const body of [review.body.replace(head, 'b'.repeat(40)),
    review.body.replace('?node-id=42-7', ''), review.body.replace('www.figma.com', 'www.figma.com.example'),
    '<!-- ' + review.body + ' -->', review.body + '\n' + review.body]) {
    assert.match(checkPullRequest(pr, issue, [], { ...review, body }).join('\n'), /UI-BIND-01: .*current candidate head/);
  }
  const wrongPR = { ...pr, body: pr.body.replace('Independent design QA: ' + evidence,
    'Independent design QA: ' + evidence.replace('/pull/50', '/pull/51')) };
  assert.match(checkPullRequest(wrongPR, issue, [], review).join('\n'), /UI-BIND-01: link an independent design QA comment/);
});

test('partial delivery cannot leave shared design bindings unverified', () => {
  const { issue, pr, review } = bindingRecords();
  issue.body = issue.body.replace('[x] **UI-BIND-01**', '[ ] **UI-BIND-01**');
  pr.body = pr.body.replace('Delivery: complete', 'Delivery: partial')
    .replace('- [x] **UI-BIND-01** ' + evidence, '- [ ] **UI-BIND-01** Owner: @owner Next: verify new bindings');
  assert.match(checkPullRequest(pr, issue, [], review).join('\n'), /UI-BIND-01: check the design asset binding criterion/);
});

function specifiedRecords() {
  const { issue, pr } = records();
  const baseline = 'https://github.com/' + repository + '/issues/49#issuecomment-10';
  const mapping = 'Specification mapping: SPEC-1 A1\nSpecification mapping: SPEC-2 A2';
  const fields = 'Specification baseline: ' + baseline + '\n' + mapping + '\n';
  issue.html_url = 'https://github.com/' + repository + '/issues/49';
  issue.body = '## Use cases and expected results\n### Design and specifications\n' + fields + issue.body;
  pr.body = '## What changed\n### Design conformance\n' + fields + pr.body;
  return { issue, pr, baseline };
}

test('specification records accept matching Issue snapshots and commit-pinned documents', () => {
  const { issue, pr, baseline } = specifiedRecords();
  assert.deepEqual(checkPullRequest(pr, issue), []);
  const document = 'https://github.com/' + repository + '/blob/' + head + '/docs/design/editor.md#focus';
  issue.body = issue.body.replace(baseline, document);
  pr.body = pr.body.replace(baseline, document);
  assert.deepEqual(checkPullRequest(pr, issue), []);
});

test('specifications reject missing, hidden, mutable or unrelated baseline references', () => {
  const { issue, pr, baseline } = specifiedRecords();
  const badBodies = [
    pr.body.replace(/^Specification baseline: .+\n/m, ''),
    pr.body.replace(/^Specification baseline: .+/m, '<!-- $& -->'),
    pr.body.replace(baseline, 'https://github.com/' + repository + '/blob/main/docs/design/editor.md'),
    pr.body.replace(baseline, baseline.replace('/issues/49', '/issues/48')),
    pr.body.replace(/^Specification baseline: .+$/m, '$&\n$&'),
    records().pr.body,
  ];
  for (const body of badBodies) {
    assert.match(checkPullRequest({ ...pr, body }, issue).join('\n'), /PR design: record one specification baseline permalink/);
  }
  assert.match(checkPullRequest(pr, records().issue).join('\n'), /Issue design: record one specification baseline permalink/);
  assert.match(checkPullRequest({ ...pr, body: pr.body.replace('comment-10', 'comment-11') }, issue).join('\n'),
    /specification baseline differs/);
});

test('specifications reject missing, unknown, duplicate and differing mappings', () => {
  const { issue, pr } = specifiedRecords();
  const original = 'Specification mapping: SPEC-2 A2';
  const problems = replacement => checkPullRequest({ ...pr, body: pr.body.replace(original, replacement) }, issue).join('\n');
  assert.match(problems(''), /missing specification mapping for A2/);
  assert.match(problems('Specification mapping: SPEC-2 A3'), /unknown mapped criterion A3/);
  assert.match(problems(original + '\n' + original), /duplicate specification mapping/);
  assert.match(problems('Specification mapping: SPEC-3 A2'), /specification mappings differ/);
  assert.match(problems('Specification mapping: SPEC-02 A2'), /invalid specification mapping/);
  assert.match(problems('### Another section\n' + original), /missing specification mapping for A2/);
});

function foldedRecords() {
  const { issue, pr } = specifiedRecords();
  const groups = (body) => body.replace(/^(- \[x\] \*\*(A[12])\*\* .+)$/gm, (_line, item, id) =>
    `<details>\n\n<summary>${id} scenario</summary>\n\n${item}\n\n</details>`);
  issue.body = groups(issue.body);
  pr.body = groups(pr.body);
  return { issue, pr };
}

test('complete delivery accepts every separately verified criterion in collapsed groups', () => {
  const { issue, pr } = foldedRecords();
  assert.deepEqual(checkPullRequest(pr, issue), []);
  assert.deepEqual(checkCompletion(issue, [], { present: true, prNumber: 50 }, []), []);
});

test('a criterion missing from collapsed PR verification is rejected', () => {
  const { issue, pr } = foldedRecords();
  pr.body = pr.body.replace('- [x] **A2** ' + evidence, 'Missing test result');
  assert.match(checkPullRequest(pr, issue).join('\n'), /A2: missing from PR Verification/);
});

test('duplicate IDs across collapsed groups are rejected', () => {
  const { issue, pr } = foldedRecords();
  pr.body = pr.body.replace('**A2**', '**A1**');
  assert.match(checkPullRequest(pr, issue).join('\n'), /duplicate criterion A1/);
});

test('a collapsed unchecked item blocks complete delivery', () => {
  const { issue, pr } = foldedRecords();
  issue.body = issue.body.replace('- [x] **A2**', '- [ ] **A2**');
  pr.body = pr.body.replace('- [x] **A2**', '- [ ] **A2**');
  assert.match(checkPullRequest(pr, issue).join('\n'), /A2: PR acceptance checkbox is open/);
});

test('a collapsed checked item requires evidence', () => {
  const { issue, pr } = foldedRecords();
  pr.body = pr.body.replace('- [x] **A2** ' + evidence, '- [x] **A2** No evidence');
  assert.match(checkPullRequest(pr, issue).join('\n'), /A2: verification evidence link is missing/);
});

test('partial delivery preserves the owner and next action in a collapsed group', () => {
  const { issue, pr } = foldedRecords();
  issue.body = issue.body.replace('- [x] **A2**', '- [ ] **A2**');
  pr.body = pr.body.replace('Delivery: complete', 'Delivery: partial')
    .replace('- [x] **A2** ' + evidence, '- [ ] **A2** Owner: @owner Next: verify input');
  assert.deepEqual(checkPullRequest(pr, issue), []);
  pr.body = pr.body.replace('Owner: @owner Next: verify input', 'Pending');
  assert.match(checkPullRequest(pr, issue).join('\n'), /A2: remaining work/);
});

test('completion audit rejects an unchecked criterion inside a collapsed group', () => {
  const { issue } = foldedRecords();
  issue.body = issue.body.replace('- [x] **A2**', '- [ ] **A2**');
  assert.match(checkCompletion(issue, [], { present: true, prNumber: 50 }, []).join('\n'), /A2: Issue acceptance checkbox is open/);
});

test('parent completion needs a record and every required child completed with checked criteria', () => {
  const { issue } = records();
  const child = { number: 51, state: 'closed', state_reason: 'completed',
    body: '## Acceptance criteria\n- [ ] **A1** Still open' };
  const parentEvidence = { present: true };
  assert.deepEqual(completionReference(issue, repository), { present: true, prNumber: 50, commentId: undefined });
  assert.match(checkCompletion(issue, [], parentEvidence, []).join('\n'), /merged completing PR/);
  assert.match(checkCompletion(issue, [child], parentEvidence, []).join('\n'), /open criterion A1/);
  child.body = child.body.replace('[ ]', '[x]');
  assert.deepEqual(checkCompletion(issue, [child], parentEvidence, []), []);
  child.state = 'open';
  assert.match(checkCompletion(issue, [child], parentEvidence, []).join('\n'), /#51 is not completed/);
});

function cliFixture(t, { issue, pr }, options = {}) {
  const temp = mkdtempSync(join(tmpdir(), 'story-acceptance-'));
  t.after(() => rmSync(temp, { recursive: true, force: true }));
  const log = join(temp, 'calls');
  writeFileSync(join(temp, 'gh'), '#!' + process.execPath + '\n' + String.raw`
const fs = require('node:fs');
const args = process.argv.slice(3);
const target = args[2];
const f = JSON.parse(fs.readFileSync(process.env.GATE_FIXTURE));
const method = args.includes('--method') ? args[args.indexOf('--method') + 1] : 'GET';
const data = method !== 'GET' ? JSON.parse(fs.readFileSync(0, 'utf8')) : undefined;
const previous = fs.existsSync(f.log) ? fs.readFileSync(f.log, 'utf8') : '';
fs.appendFileSync(f.log, JSON.stringify({ target, method, data }) + '\n');
let reply;
if (target === 'graphql' && data.query.includes('mergeCommit')) reply = {
  data: { repository: { pullRequest: { mergeCommit: { oid: 'd'.repeat(40) } } } }
};
else if (target === 'graphql' && data.query.includes('parent{')) reply = {
  data: { repository: { issue: { parent: f.parent ?? null } } }
};
else if (target === 'graphql') reply = { data: { repository: {
  issue: { linkedBranches: { nodes: [] } },
  pullRequest: { closingIssuesReferences: { nodes: [{ number: 49, repository: { nameWithOwner: 'owner/repo' } }] } }
} } };
else if (Object.hasOwn(f.responses || {}, target)) reply = f.responses[target];
else if (target.endsWith('/sub_issues?per_page=100')) reply = [f.children || []];
else if (target.endsWith('/pulls/50/commits?per_page=100')) reply = [[{ commit: { message: 'Deliver #49' } }]];
else if (target.endsWith('/pulls/50/files?per_page=100')) reply = [f.files || []];
else if (target.endsWith('/git/ref/heads/main')) reply = { object: { sha: f.pr.base.sha } };
else if (target.endsWith('/pulls?state=open&base=main&per_page=100')) reply = [f.openPulls || [f.pr]];
else if (target.endsWith('/pulls/50')) reply = f.pr;
else if (target.endsWith('/issues/comments/70')) reply = f.staleReview && previous.includes(target)
  ? { ...f.review, body: 'Old design review' } : f.review ?? null;
else if (target.endsWith('/compare/' + 'd'.repeat(40) + '...main?per_page=1')) reply = { behind_by: 0 };
else if (target.endsWith('/issues/49') && method === 'GET') reply = f.stale && previous.includes(target)
  ? { ...f.issue, body: f.issue.body.replace('- [x]', '- [ ]') } : f.issue;
else if (target.endsWith('/issues/49') && method === 'PATCH') reply = { state: data.state };
else if (target.endsWith('/statuses?per_page=100&page=1')) {
  const commit = target.split('/')[4];
  const writes = previous.trim().split('\n').filter(Boolean).map(JSON.parse)
    .filter(call => call.method === 'POST' && call.target.endsWith('/statuses/' + commit));
  reply = writes.reverse().map(({ data }) => ({
    ...data, creator: { login: 'github-actions[bot]', type: 'Bot' },
  })).concat(f.statuses || []);
  if (f.statusCreator && reply[0]) reply[0].creator = f.statusCreator;
}
else if (target.includes('/statuses/')) {
  if (f.rejectPending && data.state === 'pending') throw new Error('Status record limit reached');
  reply = {};
}
else if (target.endsWith('/issues/49/comments')) reply = {};
else throw new Error('Unexpected call: ' + target);
process.stdout.write(JSON.stringify(reply));
`, { mode: 0o700 });
  return (mode, number, overrides = {}) => {
    const fixture = { issue, pr, log, ...options, ...overrides };
    writeFileSync(join(temp, 'data.json'), JSON.stringify(fixture));
    const action = fixture.event || fixture.commentEvent;
    if (action) writeFileSync(join(temp, 'event.json'), JSON.stringify(action));
    let offset = 0;
    try { offset = readFileSync(log, 'utf8').length; } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
    const script = fileURLToPath(new URL('./acceptance-github.mjs', import.meta.url));
    const run = spawnSync(process.execPath, [script, mode, repository, String(number)], {
      encoding: 'utf8', env: { ...process.env, PATH: temp + ':' + process.env.PATH,
        GATE_FIXTURE: join(temp, 'data.json'), GITHUB_RUN_ID: '9001',
        ...(action ? { GITHUB_EVENT_NAME: fixture.eventName || 'issue_comment', GITHUB_EVENT_PATH: join(temp, 'event.json') } : {}),
      },
    });
    const calls = readFileSync(log, 'utf8').slice(offset).trim().split('\n').filter(Boolean).map(JSON.parse);
    return { run, calls };
  };
}

test('the live gate reads design evidence and rejects a review edited during evaluation', t => {
  const model = bindingRecords();
  const valid = cliFixture(t, model, { review: model.review })('pr', 50);
  assert.equal(valid.run.status, 0, valid.run.stderr);
  assert.equal(valid.calls.filter(call => call.target.endsWith('/issues/comments/70')).length, 2);
  const changed = cliFixture(t, model, { review: model.review, staleReview: true })('publish', 50);
  assert.equal(changed.run.status, 0, changed.run.stderr);
  assert.match(changed.run.stdout, /inputs changed/);
  assert.deepEqual(changed.calls.filter(call => call.target.endsWith('/statuses/' + head)).map(call => call.data.state),
    ['pending', 'failure']);
});

test('deleting the linked design review invalidates acceptance through the comment event', t => {
  const model = bindingRecords();
  const { run, calls } = cliFixture(t, model, {
    commentEvent: { issue: { number: 50, state: 'open', pull_request: {} }, comment: { id: 70 } },
  })('dispatch', 50);
  assert.equal(run.status, 0, run.stderr);
  assert.match(run.stdout, /UI-BIND-01: link an independent design QA comment/);
  assert.deepEqual(calls.filter(call => call.target.endsWith('/statuses/' + head)).map(call => call.data.state),
    ['pending', 'failure']);
});

test('a changed linked local WebKit approval triggers current visual evaluation', t => {
  const model = records();
  model.pr.changed_files = 1;
  model.pr.base.repo = { id: 42 };
  model.pr.head.repo.id = 42;
  model.pr.body += '\nLocal WebKit visual evidence: https://github.com/owner/repo/pull/50#issuecomment-75';
  const { run, calls } = cliFixture(t, model, {
    files: [{ filename: 'src/story_writing_agents/desktop_assets/editor.css' }],
    commentEvent: { issue: { number: 50, state: 'open', pull_request: {} }, comment: { id: 75 } },
  })('dispatch', 50);
  assert.equal(run.status, 0, run.stderr);
  assert.match(run.stdout, /WebKit visual validation: Current visual merge checkout is unavailable/);
  assert.deepEqual(calls.filter(call => call.target.endsWith('/statuses/' + head))
    .map(call => call.data.state), ['pending', 'failure']);
});

test('publisher invalidates the same head when the Issue body changes mid-check', t => {
  const verify = cliFixture(t, records(), { stale: true });
  const { run, calls } = verify('publish', 50);
  assert.equal(run.status, 0, run.stderr);
  assert.match(run.stdout, /inputs changed/);
  assert.deepEqual(calls.filter(call => call.target.endsWith('/statuses/' + head)).map(call => call.data.state),
    ['pending', 'failure']);
});

function statusWrites(calls) {
  return calls.filter(call => call.method === 'POST' && call.target.endsWith('/statuses/' + head));
}

test('issue events select the owning and completing parent PRs, leaving unrelated PRs and drafts alone', t => {
  const model = records();
  const unrelated = { ...model.pr, number: 51, body: model.pr.body.replace('Refs #49', 'Refs #90'),
    head: { ...model.pr.head, sha: 'd'.repeat(40) } };
  const draft = { ...model.pr, number: 52, draft: true,
    head: { ...model.pr.head, sha: 'e'.repeat(40) } };
  const verify = cliFixture(t, model, { eventName: 'issues', openPulls: [model.pr, unrelated, draft] });
  const initial = verify('dispatch', 50, { event: { issue: { number: 49 } } });
  assert.equal(initial.run.status, 0, initial.run.stderr);
  assert.deepEqual(statusWrites(initial.calls).map(call => call.data.state), ['pending', 'success']);
  const parent = { number: 49, repository: { nameWithOwner: repository } };
  const child = { number: 48, state: 'open', body: '## Acceptance criteria\n- [ ] **C1** Pending' };
  const childEvent = verify('dispatch', 50, { event: { issue: { number: 48 } }, parent, children: [child] });
  assert.equal(childEvent.run.status, 0, childEvent.run.stderr);
  assert.deepEqual(statusWrites(childEvent.calls).map(call => call.data.state), ['pending', 'failure']);
  const differentIssue = verify('dispatch', 50, { event: { issue: { number: 99 } } });
  assert.equal(differentIssue.run.status, 0, differentIssue.run.stderr);
  assert.ok(!differentIssue.calls.some(call => /\/pulls\/\d+$/.test(call.target)));
  const partial = { ...model.pr, body: model.pr.body.replace('Delivery: complete', 'Delivery: partial') };
  const partialParent = verify('dispatch', 50, { event: { issue: { number: 48 } }, parent, openPulls: [partial] });
  assert.equal(partialParent.run.status, 0, partialParent.run.stderr);
  assert.ok(!partialParent.calls.some(call => /\/pulls\/\d+$/.test(call.target)));
});

test('a draft stays quiet while validation after ready-for-review publishes current evidence', t => {
  const model = records();
  const event = { workflow_run: { event: 'pull_request', head_sha: head, pull_requests: [{ number: 50 }] } };
  const verify = cliFixture(t, model, { eventName: 'workflow_run', event });
  const draft = verify('dispatch', 50, { pr: { ...model.pr, draft: true } });
  assert.equal(draft.run.status, 0, draft.run.stderr);
  assert.deepEqual(statusWrites(draft.calls), []);
  const ready = verify('dispatch', 50);
  assert.equal(ready.run.status, 0, ready.run.stderr);
  assert.deepEqual(statusWrites(ready.calls).map(call => call.data.state), ['pending', 'success']);
});

test('the same records and result do not append statuses, but changed evidence or an unrelated creator does', t => {
  const model = records();
  const verify = cliFixture(t, model);
  const first = verify('publish', 50);
  assert.equal(first.run.status, 0, first.run.stderr);
  assert.match(statusWrites(first.calls).at(-1).data.target_url, /#acceptance-(?:[0-9a-f]{64}-){2}[0-9a-f]{64}$/);
  const repeated = verify('publish', 50);
  assert.equal(repeated.run.status, 0, repeated.run.stderr);
  assert.deepEqual(statusWrites(repeated.calls), []);
  assert.ok(repeated.calls.some(call => call.target.endsWith('/pulls/50/commits?per_page=100')));
  const amendedIssue = { ...model.issue, body: model.issue.body.replace('**A2** Save', '**A2** Save safely') };
  const amended = verify('publish', 50, { issue: amendedIssue });
  assert.equal(amended.run.status, 0, amended.run.stderr);
  assert.deepEqual(statusWrites(amended.calls).map(call => call.data.state), ['pending', 'success']);
  const foreign = verify('publish', 50, {
    issue: amendedIssue, statusCreator: { login: 'other-app[bot]', type: 'Bot' },
  });
  assert.equal(foreign.run.status, 0, foreign.run.stderr);
  assert.deepEqual(statusWrites(foreign.calls).map(call => call.data.state), ['pending', 'success']);
  const revoked = { ...amendedIssue, body: amendedIssue.body.replace('- [x] **A2**', '- [ ] **A2**') };
  const fail = verify('publish', 50, { issue: revoked });
  assert.equal(fail.run.status, 0, fail.run.stderr);
  assert.deepEqual(statusWrites(fail.calls).map(call => call.data.state), ['pending', 'failure']);
  const stillFail = verify('publish', 50, { issue: revoked });
  assert.equal(stillFail.run.status, 0, stillFail.run.stderr);
  assert.deepEqual(statusWrites(stillFail.calls), []);
});

test('current PR and publisher both require visual evidence for desktop changes', t => {
  const model = records();
  model.pr.changed_files = 1;
  model.pr.base.repo = { id: 42 };
  model.pr.head.repo.id = 42;
  const verify = cliFixture(t, model, {
    files: [{ filename: 'src/story_writing_agents/desktop_assets/editor.css' }],
  });
  const direct = verify('pr', 50);
  assert.equal(direct.run.status, 1, direct.run.stderr);
  assert.match(direct.run.stdout, /WebKit visual validation: Current visual merge checkout is unavailable/);
  const published = verify('publish', 50);
  assert.equal(published.run.status, 0, published.run.stderr);
  assert.deepEqual(published.calls.filter(call => call.target.endsWith('/statuses/' + head))
    .map(call => call.data.state), ['pending', 'failure']);
});

test('a requested visual rerun refreshes the same-head status and a duplicate event does not write again', t => {
  const model = records();
  const { pr } = model;
  const root = 'repos/owner/repo';
  const checkout = 'c'.repeat(40);
  pr.changed_files = 1;
  pr.mergeable = true;
  pr.merge_commit_sha = checkout;
  pr.base.repo = { id: 42 };
  pr.head.repo.id = 42;
  const contract = readFileSync(new URL('../../docs/design/visual-contracts.json', import.meta.url)).toString('base64');
  const run = {
    id: 601, workflow_id: 600, path: '.github/workflows/visual-validation.yml',
    display_title: 'WebKit visual validation · PR 50', event: 'pull_request',
    status: 'queued', conclusion: null, run_attempt: 1,
    head_sha: head, head_branch: pr.head.ref, repository: { id: 42 }, head_repository: { id: 42 },
    pull_requests: [{ number: 50 }],
  };
  const listed = (key, rows) => [{ total_count: rows.length, [key]: rows }];
  const responsesFor = current => ({
    [root + '/git/ref/pull/50/merge']: { object: { sha: checkout } },
    [root + '/git/commits/' + checkout]: {
      sha: checkout, tree: { sha: 'd'.repeat(40) }, parents: [{ sha: pr.base.sha }, { sha: head }],
    },
    [root + '/contents/docs/design/visual-contracts.json?ref=' + checkout]: {
      type: 'file', encoding: 'base64', content: contract,
    },
    [root + '/actions/workflows/visual-validation.yml']: { id: 600, state: 'active', path: run.path },
    [root + '/actions/workflows/600/runs?event=pull_request&head_sha=' + head + '&per_page=100']:
      listed('workflow_runs', [current]),
    [root + '/actions/workflows/600/runs?event=workflow_dispatch&head_sha=' + pr.base.sha + '&per_page=100']:
      listed('workflow_runs', []),
    [root + '/actions/runs/601']: current,
  });
  const verify = cliFixture(t, model, {
    files: [{ filename: 'src/story_writing_agents/desktop_assets/editor.css' }], eventName: 'workflow_run',
  });
  const dispatch = current => verify('dispatch', 50, {
    event: { action: 'requested', workflow_run: current }, responses: responsesFor(current),
  });
  const first = dispatch(run);
  assert.equal(first.run.status, 0, first.run.stderr);
  assert.deepEqual(statusWrites(first.calls).map(call => call.data.state), ['pending', 'failure']);
  const repeated = dispatch(run);
  assert.equal(repeated.run.status, 0, repeated.run.stderr);
  assert.deepEqual(statusWrites(repeated.calls), []);
  const rerun = dispatch({ ...run, run_attempt: 2 });
  assert.equal(rerun.run.status, 0, rerun.run.stderr);
  assert.deepEqual(statusWrites(rerun.calls).map(call => call.data.state), ['pending', 'failure']);
  assert.notEqual(statusWrites(first.calls).at(-1).data.target_url, statusWrites(rerun.calls).at(-1).data.target_url);
  const atLimit = verify('dispatch', 50, {
    event: { action: 'requested', workflow_run: { ...run, run_attempt: 3 } },
    responses: responsesFor({ ...run, run_attempt: 3 }), rejectPending: true,
  });
  assert.notEqual(atLimit.run.status, 0);
  assert.match(atLimit.run.stderr, /Status record limit reached/);
  assert.deepEqual(statusWrites(atLimit.calls).map(call => call.data.state), ['pending']);
});

test('closure audit reopens a completed Issue with a missing criterion and explains the decision', t => {
  const model = records({ issueTask: '[ ]' });
  model.issue.state = 'closed';
  model.issue.state_reason = 'completed';
  model.issue.body = model.issue.body.replace('Completion evidence: ' + evidence, '');
  const verify = cliFixture(t, model);
  const { run, calls } = verify('audit', 49);
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(calls.find(call => call.method === 'PATCH').data, { state: 'open' });
  assert.match(calls.find(call => call.method === 'POST').data.body, /A2: Issue acceptance checkbox is open/);
});

test('completion verifies the GraphQL merge commit when REST omits it', t => {
  const model = records();
  model.pr.state = 'closed';
  model.pr.merged = true;
  const verify = cliFixture(t, model);
  const { run, calls } = verify('issue', 49);
  assert.equal(run.status, 0, run.stderr);
  assert.match(run.stdout, /Acceptance gate passed/);
  assert.ok(calls.some(call => call.target.includes('/compare/')));
});
