import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { isDeepStrictEqual } from 'node:util';

import { buildVisualPlan, classifyVisualPaths, verifyVisualMeasurements } from './visual-contracts.mjs';

export const visualWorkflow = '.github/workflows/visual-validation.yml';
const workflowName = 'visual-validation.yml';
const runTitle = /^WebKit visual validation · PR ([1-9]\d*)$/;
const contractPath = 'docs/design/visual-contracts.json';
const producerPaths = new Set([
  visualWorkflow,
  '.github/scripts/visual-contracts.mjs',
  '.github/scripts/visual-contracts.test.mjs',
  'tools/check_webkit_document_rail.swift',
]);
const maxArtifactBytes = 128 * 1024;
const sha = value => typeof value === 'string' && /^[0-9a-f]{40}$/.test(value);
const positive = value => Number.isSafeInteger(value) && value > 0;

export function visualRunPR(run) {
  if (run?.path?.split('@')[0] !== visualWorkflow ||
      !['pull_request', 'workflow_dispatch'].includes(run.event)) return undefined;
  const number = Number(runTitle.exec(run.display_title)?.[1]);
  return positive(number) ? number : undefined;
}

function paginated(api, path, key, countKey = 'total_count') {
  const pages = api(path, { pages: true });
  const total = pages[0]?.[countKey];
  if (!Number.isSafeInteger(total) || total < 0 ||
      pages.some(page => page[countKey] !== total || !Array.isArray(page[key]))) {
    throw new Error('Incomplete visual Actions listing');
  }
  const rows = pages.flatMap(page => page[key]);
  if (rows.length !== total) throw new Error('Incomplete visual Actions listing');
  return rows;
}

function changedPaths(pr, root, api) {
  const files = api(`${root}/pulls/${pr.number}/files?per_page=100`, { pages: true });
  if (!Array.isArray(files) || files.length !== pr.changed_files ||
      files.some(file => typeof file?.filename !== 'string' ||
        (file.status === 'renamed' && typeof file.previous_filename !== 'string'))) {
    throw new Error('Incomplete changed paths; visual impact is unknown');
  }
  return files.flatMap(file => file.previous_filename ? [file.filename, file.previous_filename] : [file.filename]);
}

function readContract(ref, root, api) {
  const data = api(`${root}/contents/${contractPath}?ref=${ref}`);
  if (data.type !== 'file' || data.encoding !== 'base64' || typeof data.content !== 'string') {
    throw new Error('Visual contract bytes are unavailable');
  }
  return Buffer.from(data.content, 'base64');
}

function assertMain(pr, root, api) {
  if (api(`${root}/git/ref/heads/main`).object?.sha !== pr.base.sha) {
    throw new Error('main moved; refresh the pull request and its visual validation');
  }
}

function expectedPlan(pr, paths, root, api) {
  const base = pr.base.sha;
  const head = pr.head.sha;
  if (![base, head].every(sha) || pr.mergeable !== true) {
    throw new Error('Current visual merge checkout is unavailable');
  }
  const checkout = api(`${root}/git/ref/pull/${pr.number}/merge`).object?.sha;
  if (!sha(checkout) || (pr.merge_commit_sha != null && pr.merge_commit_sha !== checkout)) {
    throw new Error('Current visual merge checkout is unavailable');
  }
  const merge = api(`${root}/git/commits/${checkout}`);
  if (merge.sha !== checkout || !isDeepStrictEqual(merge.parents?.map(parent => parent.sha), [base, head])) {
    throw new Error('Visual merge checkout has different parents');
  }
  return buildVisualPlan({ base, head, checkout, tree: merge.tree?.sha, paths, contractBytes: readContract(checkout, root, api) });
}

function checkBaseline(pr, plan, root, api, observe) {
  if (!plan.paths.includes(contractPath)) return;
  const previous = buildVisualPlan({
    base: plan.base, head: plan.head, checkout: plan.checkout, tree: plan.tree,
    paths: [contractPath], contractBytes: readContract(plan.base, root, api),
  });
  if (previous.contractSha256 === plan.contractSha256) return;
  for (const original of previous.cases) {
    const current = plan.cases.find(item => item.id === original.id);
    if (!current || current.scenario !== original.scenario ||
        Object.keys(original.expected).some(key => !Object.hasOwn(current.expected, key))) {
      throw new Error(`Do not remove registered visual coverage for ${original.id}`);
    }
  }
  const commentId = visualBaselineCommentId(pr, root);
  if (!commentId) throw new Error('Record a current Visual contract approval comment for the changed baseline');
  const link = `https://github.com/${root.slice('repos/'.length)}/pull/${pr.number}#issuecomment-${commentId}`;
  const comment = api(`${root}/issues/comments/${commentId}`);
  observe(['baseline approval', commentId, comment.updated_at, comment.body, comment.author_association]);
  const marker = `Visual contract approved: ${plan.head} ${plan.contractSha256}`;
  if (comment.html_url !== link || !comment.issue_url?.endsWith(`/${root}/issues/${pr.number}`) ||
      !['OWNER', 'MEMBER', 'COLLABORATOR'].includes(comment.author_association) ||
      !(comment.body || '').split(/\r?\n/).includes(marker)) {
    throw new Error('Visual contract approval does not match the current head and contract hash');
  }
}

function matchesRun(run, pr, workflowId, event) {
  const dispatched = event === 'workflow_dispatch';
  const source = dispatched ? pr.base : pr.head;
  return positive(run?.id) && run.workflow_id === workflowId && run.event === event &&
    visualRunPR(run) === pr.number && run.head_branch === source.ref &&
    run.head_sha === source.sha && run.repository?.id === pr.base.repo?.id &&
    run.head_repository?.id === source.repo?.id &&
    (dispatched || !run.pull_requests?.length || run.pull_requests.some(pull => pull.number === pr.number));
}

function newestRun(pr, root, api, trustedOnly) {
  const workflow = api(`${root}/actions/workflows/${workflowName}`);
  if (workflow.path !== visualWorkflow || workflow.state !== 'active' || !positive(workflow.id)) {
    throw new Error('Canonical WebKit visual workflow is unavailable');
  }
  const candidates = [];
  const events = trustedOnly ? ['workflow_dispatch'] : ['pull_request', 'workflow_dispatch'];
  for (const event of events) {
    const commit = event === 'workflow_dispatch' ? pr.base.sha : pr.head.sha;
    const lists = `${root}/actions/workflows/${workflow.id}/runs?event=${event}&head_sha=${commit}&per_page=100`;
    candidates.push(...paginated(api, lists, 'workflow_runs').filter(run => matchesRun(run, pr, workflow.id, event)));
  }
  const latest = candidates.sort((left, right) => right.id - left.id)[0];
  if (!latest) {
    throw new Error(trustedOnly ? 'Run WebKit visual validation on main for this PR' : 'Current WebKit visual validation is missing');
  }
  const run = api(`${root}/actions/runs/${latest.id}`);
  if (run.id !== latest.id || !matchesRun(run, pr, workflow.id, latest.event) ||
      !positive(run.run_attempt) || run.run_attempt !== latest.run_attempt) {
    throw new Error(`Latest WebKit visual run ${latest.id} has no successful current attempt`);
  }
  return run;
}

const planJobName = 'Plan WebKit visual validation';
const measureJobName = 'Measure WebKit visual contracts';

function evidenceCommentId(pr, root, label) {
  const lines = (pr.body || '').split(/\r?\n/).filter(line => line.startsWith(label));
  if (lines.length !== 1) return undefined;
  const prefix = `https://github.com/${root.slice('repos/'.length)}/pull/${pr.number}#issuecomment-`;
  const link = lines[0].slice(label.length);
  const id = link.startsWith(prefix) && Number(link.slice(prefix.length));
  if (positive(id) && link === prefix + id) return String(id);
}

export function localVisualCommentId(pr, root) {
  return evidenceCommentId(pr, root, 'Local WebKit visual evidence: ');
}

export function visualBaselineCommentId(pr, root) {
  return evidenceCommentId(pr, root, 'Visual contract approval: ');
}

function readLocalApproval(pr, id, root, api) {
  const comment = api(`${root}/issues/comments/${id}`);
  const link = `https://github.com/${root.slice('repos/'.length)}/pull/${pr.number}#issuecomment-${id}`;
  const author = comment.user;
  const body = comment.body;
  if (String(comment.id) !== id || comment.html_url !== link ||
      typeof comment.issue_url !== 'string' || !comment.issue_url.endsWith(`/${root}/issues/${pr.number}`) ||
      author?.type !== 'User' || !positive(author.id) || !/^[a-z\d](?:[a-z\d-]*[a-z\d])?$/i.test(author.login || '') ||
      !Number.isFinite(Date.parse(comment.created_at)) || comment.created_at !== comment.updated_at ||
      typeof body !== 'string' || Buffer.byteLength(body) > 48 * 1024) {
    throw new Error('Local WebKit evidence must be an unedited individual approval on this pull request');
  }
  const role = api(`${root}/collaborators/${author.login}/permission`);
  if (role.permission !== 'admin' || role.user?.id !== author.id) {
    throw new Error('Local WebKit evidence requires a current repository administrator');
  }
  return { body, authorId: author.id, createdAt: comment.created_at };
}

function localMeasurement(approval, run, plan) {
  const blocks = [...approval.body.replace(/\r\n/g, '\n').matchAll(/^```webkit-visual-evidence\n([\s\S]*?)\n```$/gm)];
  if (blocks.length !== 1) throw new Error('Local WebKit approval must contain one evidence block');
  let evidence;
  try {
    evidence = JSON.parse(blocks[0][1]);
  } catch (error) {
    throw new Error('Local WebKit evidence is not valid JSON', { cause: error });
  }
  if (evidence?.runId !== run.id || evidence.attempt !== run.run_attempt || !isDeepStrictEqual(evidence.plan, plan)) {
    throw new Error('Local WebKit evidence does not match the current run attempt and plan');
  }
  return evidence.measurements;
}

function currentJob(jobs, name, runner, run) {
  const matching = jobs.filter(job => job.name === name);
  const job = matching[0];
  if (matching.length !== 1 || job.status !== 'completed' || job.run_id !== run.id ||
      job.run_attempt !== run.run_attempt || job.head_sha !== run.head_sha || !job.labels?.includes(runner)) {
    throw new Error(`Missing successful current visual job: ${name}`);
  }
  return job;
}

function readAttempt(pr, run, root, api, readArtifact, local, observe) {
  const endpoint = `${root}/actions/runs/${run.id}`;
  const jobs = paginated(api, `${endpoint}/attempts/${run.run_attempt}/jobs?per_page=100`, 'jobs');
  const planner = currentJob(jobs, planJobName, 'ubuntu-24.04', run);
  const measurement = currentJob(jobs, measureJobName, 'macos-15', run);
  observe(['jobs', planner.id, planner.conclusion, measurement.id, measurement.conclusion, measurement.runner_id]);
  if (planner.conclusion !== 'success') throw new Error(`Missing successful current visual job: ${planJobName}`);
  if (local) {
    if (measurement.conclusion !== 'cancelled' || measurement.runner_id !== 0 ||
        measurement.runner_name !== '' || !Array.isArray(measurement.steps) || measurement.steps.length !== 0) {
      throw new Error('Local WebKit evidence requires cancellation before a macOS runner was assigned');
    }
  } else if (measurement.conclusion !== 'success') {
    throw new Error(`Missing successful current visual job: ${measureJobName}`);
  }

  const artifacts = paginated(api, `${endpoint}/artifacts?per_page=100`, 'artifacts');
  const sourceRepo = (run.event === 'workflow_dispatch' ? pr.base : pr.head).repo.id;
  const names = local ? ['plan'] : ['plan', 'measurements'];
  return names.map(kind => {
    const name = `webkit-visual-${kind}-a${run.run_attempt}`;
    const matching = artifacts.filter(artifact => artifact.name === name);
    const artifact = matching[0];
    const provenance = artifact?.workflow_run;
    if (matching.length !== 1 || artifact.expired !== false || !positive(artifact.id) ||
        !positive(artifact.size_in_bytes) || artifact.size_in_bytes > maxArtifactBytes ||
        provenance?.id !== run.id || provenance.repository_id !== pr.base.repo.id ||
        provenance.head_repository_id !== sourceRepo || provenance.head_sha !== run.head_sha) {
      throw new Error(`Missing unique current visual artifact: ${name}`);
    }
    observe(['artifact', name, artifact.id, artifact.digest]);
    return readArtifact(artifact.id, `${kind}.json`);
  });
}

export function readVisualArtifact(root, id, entry) {
  if (!positive(id) || !['plan.json', 'measurements.json'].includes(entry)) throw new Error('Invalid visual artifact');
  const directory = mkdtempSync(join(tmpdir(), 'story-visual-evidence-'));
  try {
    const archive = join(directory, 'evidence.zip');
    const options = { maxBuffer: maxArtifactBytes, timeout: 20_000, stdio: ['ignore', 'pipe', 'pipe'] };
    writeFileSync(archive, execFileSync('gh', ['api', `${root}/actions/artifacts/${id}/zip`], options));
    const entries = execFileSync('unzip', ['-Z1', archive], options).toString('utf8').trimEnd();
    if (entries !== entry) throw new Error(`Visual artifact must contain only ${entry}`);
    return JSON.parse(execFileSync('unzip', ['-p', archive, entry], options).toString('utf8'));
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}

export function checkVisualEvidence(pr, { root, api, readArtifact, observe = () => {} }) {
  const impact = classifyVisualPaths(changedPaths(pr, root, api));
  if (!impact.affected) return;
  if (pr.base.ref !== 'main' || !positive(pr.base.repo?.id) || !positive(pr.head.repo?.id)) {
    throw new Error('Visual validation requires an identifiable main candidate');
  }
  assertMain(pr, root, api);
  const expected = expectedPlan(pr, impact.paths, root, api);
  observe(['plan', expected.checkout, expected.tree, expected.contractSha256]);
  checkBaseline(pr, expected, root, api, observe);
  const trustedOnly = impact.paths.some(path => producerPaths.has(path));
  const localId = localVisualCommentId(pr, root);
  const run = newestRun(pr, root, api, trustedOnly);
  observe(['run', run.id, run.run_attempt, run.status, run.conclusion]);
  const useLocal = Boolean(localId && pr.head.repo.id === pr.base.repo.id &&
    run.event === 'workflow_dispatch' && run.conclusion === 'failure');
  if (run.status !== 'completed' || (run.conclusion !== 'success' && !useLocal)) {
    throw new Error(`Latest WebKit visual run ${run.id} has no successful current attempt`);
  }
  const [plan, report] = readAttempt(pr, run, root, api, readArtifact, useLocal, observe);
  if (!isDeepStrictEqual(plan, expected)) {
    throw new Error('WebKit visual plan does not match the current merge tree, contract or cases');
  }
  const approval = useLocal ? readLocalApproval(pr, localId, root, api) : null;
  if (approval) observe(['local approval', localId, approval]);
  verifyVisualMeasurements(expected, approval ? localMeasurement(approval, run, expected) : report);
  if (approval && !isDeepStrictEqual(approval, readLocalApproval(pr, localId, root, api))) {
    throw new Error('Local WebKit approval changed during evaluation');
  }
  const current = newestRun(pr, root, api, trustedOnly);
  if (current.id !== run.id || current.run_attempt !== run.run_attempt ||
      current.status !== run.status || current.conclusion !== run.conclusion) {
    throw new Error('Visual run changed during evaluation');
  }
  if (api(`${root}/git/ref/pull/${pr.number}/merge`).object?.sha !== expected.checkout) {
    throw new Error('Visual merge checkout changed during evaluation');
  }
  assertMain(pr, root, api);
}
