import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { delimiter, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { buildVisualPlan, classifyVisualPaths, verifyVisualMeasurements } from './visual-contracts.mjs';

const gitIdentity = { base: 'a'.repeat(40), head: 'b'.repeat(40), checkout: 'c'.repeat(40), tree: 'd'.repeat(40) };
const assets = 'src/story_writing_agents/desktop_assets/';
const manifest = 'docs/design/visual-contracts.json';
const shared = assets + 'shared.css';
const reference = { fileKey: 'design', nodeId: '1:2', revision: 'approved', approval: 'review-record' };
const cases = [
  { id: 'webkit.rail.light', scenario: 'rail', theme: 'light', width: 1360, height: 904,
    reference, expected: { 'rail.width': 236 } },
  { id: 'webkit.rail.dark', scenario: 'rail', theme: 'dark', width: 1360, height: 904,
    reference, expected: { 'row.active.color': 'rgb(105, 219, 238)' } },
  { id: 'webkit.overflow', scenario: 'overflow', theme: 'light', width: 1000, height: 440,
    reference, expected: { 'row.longWraps': true } },
  { id: 'webkit.compact', scenario: 'compact', theme: 'light', width: 650, height: 740,
    reference, expected: { 'rail.display': 'none' } },
  { id: 'webkit.menu', scenario: 'menu', theme: 'light', width: 1360, height: 904,
    reference, expected: { 'menu.saveOnRight': true, 'popup.y': 38 } },
];
const contractBytes = Buffer.from(JSON.stringify({ schemaVersion: 1, cases }, null, 2) + '\n');
const host = { system: 'macOS', version: '15.0', architecture: 'arm64' };
const caseIds = cases.map(({ id }) => id);

function plan(paths = [shared], overrides = {}) {
  return buildVisualPlan({ ...gitIdentity, paths, contractBytes, ...overrides });
}

function report() {
  return { schemaVersion: 1, host: { ...host }, cases: cases.map(({ id, expected }) => ({ id, actual: { ...expected } })) };
}

test('known shared assets and the visual verification tooling select every pilot case', () => {
  for (const path of [
    shared, assets + 'index.html', assets + 'editor.js', assets + 'fonts/inter.ttf',
    'src/story_writing_agents/writing_desktop_editor.py',
    'src/story_writing_agents/cli.py', 'src/story_writing_agents/cli_parser.py',
    'pyproject.toml', 'MANIFEST.in', manifest, 'tools/check_webkit_document_rail.swift',
    '.github/scripts/visual-contracts.mjs', '.github/scripts/visual-contracts.test.mjs',
    '.github/scripts/visual-acceptance.mjs', '.github/workflows/acceptance-gate.yml',
    '.github/workflows/visual-validation.yml',
  ]) {
    assert.deepEqual(classifyVisualPaths([path]), { paths: [path], unmapped: [], affected: true }, path);
    assert.deepEqual(plan([path]).cases, cases, path);
  }
});

test('backend-only changes skip the pilot and novel desktop assets are conservatively unmapped', () => {
  const backend = ['README.md', 'src/story_writing_agents/providers/codex.py',
    'src/story_writing_agents/runtime_resources/future.py'];
  assert.deepEqual(classifyVisualPaths(backend), { paths: backend, unmapped: [], affected: false });
  assert.deepEqual(plan(backend).cases, []);
  const novelAsset = assets + 'experimental/new asset.css';
  const changed = plan([...backend, novelAsset, novelAsset]);
  assert.deepEqual(changed.paths, [...backend, novelAsset].sort());
  assert.deepEqual(changed.unmapped, [novelAsset]);
  assert.deepEqual(changed.cases, cases);
});

test('plan pins the Git provenance and hashes the original contract bytes', () => {
  assert.deepEqual(plan(), {
    schemaVersion: 1, ...gitIdentity,
    contractSha256: createHash('sha256').update(contractBytes).digest('hex'),
    paths: [shared], unmapped: [], cases,
  });
  for (const key of Object.keys(gitIdentity)) {
    assert.throws(() => plan([shared], { [key]: 'abc123' }), new RegExp(key + ' must be a full'));
  }
  assert.throws(() => classifyVisualPaths(['/tmp/path']), /repository-relative/);
  assert.throws(() => classifyVisualPaths(['docs/../invalid']), /repository-relative/);
});

test('plan rejects missing or invalid contract bytes on both affected and unaffected paths', () => {
  for (const paths of [[shared], ['README.md']]) {
    assert.throws(() => plan(paths, { contractBytes: undefined }), /contract bytes are required/);
    assert.throws(() => plan(paths, { contractBytes: Buffer.from('{') }), /Invalid visual contract JSON/);
  }
  const makeBytes = (items, schemaVersion = 1) => Buffer.from(JSON.stringify({ schemaVersion, cases: items }));
  assert.throws(() => plan([shared], { contractBytes: makeBytes(cases, 2) }), /schemaVersion/);
  assert.throws(() => plan([shared], { contractBytes: makeBytes([]) }), /at least one case/);
  assert.throws(() => plan([shared], { contractBytes: makeBytes([cases[0], cases[0]]) }), /duplicate case ID/);
  for (const [change, reason] of [
    [{ id: '' }, /invalid case ID/], [{ id: '../rail' }, /invalid case ID/],
    [{ scenario: 'unknown' }, /unsupported scenario/], [{ theme: 'custom' }, /unsupported scenario or theme/],
    [{ height: 0 }, /positive integers/], [{ reference: { ...reference, approval: '' } }, /incomplete design reference/],
    [{ expected: {} }, /scalar observations/], [{ expected: { width: null } }, /scalar observations/],
    [{ expected: { width: [236] } }, /scalar observations/],
  ]) {
    assert.throws(() => plan([shared], { contractBytes: makeBytes([{ ...cases[0], ...change }]) }), reason);
  }
});

test('exact measurements pass regardless of order and return the planned IDs and macOS host', () => {
  const observed = report();
  observed.cases.reverse();
  assert.deepEqual(verifyVisualMeasurements(plan(), observed), { host, caseIds });
  assert.deepEqual(verifyVisualMeasurements(plan([]), { ...observed, cases: [] }), { host, caseIds: [] });
});

test('measurement verification rejects invalid hosts and missing, duplicate, unexpected or failed cases', () => {
  for (const [change, reason] of [
    [value => { value.host.system = 'Linux'; }, /must identify the macOS host/],
    [value => { value.cases.pop(); }, /webkit\.menu: missing measurement case/],
    [value => { value.cases.push(value.cases[0]); }, /duplicate case ID webkit\.rail\.light/],
    [value => { value.cases.push({ id: 'unplanned', actual: {} }); }, /unplanned: unexpected measurement case/],
    [value => { value.cases[0].error = 'fixture navigation timed out'; }, /measurement failed: fixture navigation timed out/],
  ]) {
    const observed = report();
    change(observed);
    assert.throws(() => verifyVisualMeasurements(plan(), observed), reason);
  }
});

test('measurement verification diagnoses incomplete keys and strict scalar differences', () => {
  const observed = report();
  delete observed.cases[0].actual['rail.width'];
  observed.cases[1].actual.extra = true;
  observed.cases[2].actual['row.longWraps'] = [true];
  observed.cases[3].actual['rail.display'] = false;
  observed.cases[4].actual['menu.saveOnRight'] = false;
  observed.cases[4].actual['popup.y'] = 34;
  assert.throws(() => verifyVisualMeasurements(plan(), observed), error => {
    assert.match(error.message, /"rail\.width": missing observation/);
    assert.match(error.message, /"extra": unexpected observation/);
    assert.match(error.message, /"row\.longWraps": observation must be a scalar/);
    assert.match(error.message, /"rail\.display": expected "none", got false/);
    assert.match(error.message, /"menu\.saveOnRight": expected true, got false/);
    assert.match(error.message, /"popup\.y": expected 38, got 34/);
    return true;
  });
});

const script = fileURLToPath(new URL('./visual-contracts.mjs', import.meta.url));
function scratch(t) {
  const directory = mkdtempSync(join(tmpdir(), 'story-visual-contracts-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  return directory;
}

function planCli(directory, overrides = {}) {
  const fixture = {
    ...gitIdentity, paths: [shared, 'docs/moved asset\nname.css', assets + 'fonts/inter.ttf'],
    parents: [gitIdentity.base, gitIdentity.head], contract: contractBytes.toString('base64'), ...overrides,
  };
  const output = join(directory, 'plan.json');
  writeFileSync(join(directory, 'git'), '#!' + process.execPath + '\n' + String.raw`
const assert = require('node:assert/strict');
const fixture = JSON.parse(process.env.VISUAL_TEST_GIT_FIXTURE);
const [noReplace, command, ...args] = process.argv.slice(2);
assert.equal(noReplace, '--no-replace-objects');
switch (command) {
  case 'rev-list':
    assert.deepEqual(args, ['--parents', '--max-count=1', fixture.checkout, '--']);
    console.log([fixture.checkout, ...fixture.parents].join(' '));
    break;
  case 'rev-parse':
    assert.deepEqual(args, ['--verify', fixture.checkout + '^{tree}']);
    console.log(fixture.tree);
    break;
  case 'diff':
    assert.deepEqual(args, ['--no-ext-diff', '--no-relative', '--no-renames', '--name-only', '-z',
      fixture.base, fixture.checkout, '--']);
    process.stdout.write(fixture.paths.join('\0') + '\0');
    break;
  case 'show':
    assert.deepEqual(args, [fixture.checkout + ':docs/design/visual-contracts.json']);
    if (fixture.contract === null) {
      console.error('manifest absent from checkout');
      process.exitCode = 1;
    } else process.stdout.write(Buffer.from(fixture.contract, 'base64'));
    break;
  default:
    throw new Error('Unexpected git command ' + command);
}
`, { mode: 0o700 });
  const run = spawnSync(process.execPath, [script, 'plan', fixture.base, fixture.head, fixture.checkout, output], {
    encoding: 'utf8',
    env: { ...process.env, PATH: directory + delimiter + process.env.PATH, VISUAL_TEST_GIT_FIXTURE: JSON.stringify(fixture) },
  });
  return { run, output, fixture };
}

test('plan CLI reads the pinned manifest and retains rename endpoints and deleted paths from NUL output', t => {
  const { run, output, fixture } = planCli(scratch(t));
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(JSON.parse(readFileSync(output, 'utf8')), plan(fixture.paths));
});

test('plan CLI rejects wrong parent order, extra parents and missing pinned manifest', t => {
  const directory = scratch(t);
  for (const parents of [[gitIdentity.head, gitIdentity.base], [gitIdentity.base, gitIdentity.head, 'e'.repeat(40)]]) {
    const { run, output } = planCli(directory, { parents });
    assert.equal(run.status, 1);
    assert.match(run.stderr, /exactly base and head as its ordered parents/);
    assert.equal(existsSync(output), false);
  }
  const { run, output } = planCli(directory, { contract: null });
  assert.equal(run.status, 1);
  assert.match(run.stderr, /manifest absent from checkout/);
  assert.equal(existsSync(output), false);
});

test('check CLI returns exact case IDs and exits unsuccessfully on a mismatch', t => {
  const directory = scratch(t);
  const planPath = join(directory, 'plan.json');
  const reportPath = join(directory, 'report.json');
  const observed = report();
  writeFileSync(planPath, JSON.stringify(plan()));
  writeFileSync(reportPath, JSON.stringify(observed));
  const check = () => spawnSync(process.execPath, [script, 'check', planPath, reportPath], { encoding: 'utf8' });
  const passed = check();
  assert.equal(passed.status, 0, passed.stderr);
  assert.deepEqual(JSON.parse(passed.stdout), { host, caseIds });
  observed.cases[4].actual['popup.y'] = 34;
  writeFileSync(reportPath, JSON.stringify(observed));
  const failed = check();
  assert.equal(failed.status, 1);
  assert.match(failed.stderr, /"popup\.y": expected 38, got 34/);
});
