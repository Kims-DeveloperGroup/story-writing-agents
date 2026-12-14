import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const contractPath = 'docs/design/visual-contracts.json';
const assetDirectory = 'src/story_writing_agents/desktop_assets/';
const visualPaths = new Set([
  '.github/scripts/visual-contracts.mjs',
  '.github/scripts/visual-contracts.test.mjs',
  '.github/scripts/visual-acceptance.mjs',
  '.github/workflows/acceptance-gate.yml',
  '.github/workflows/visual-validation.yml',
  contractPath,
  'tools/check_webkit_document_rail.swift',
  'src/story_writing_agents/cli.py',
  'src/story_writing_agents/cli_parser.py',
  'pyproject.toml',
  'MANIFEST.in',
]);
const registeredAssets = new Set([
  'advice.js',
  'archive-flows.js',
  'archive.css',
  'editor-flows.js',
  'editor.css',
  'editor.js',
  'fonts/instrument-serif-OFL.txt',
  'fonts/instrument-serif.ttf',
  'fonts/inter-OFL.txt',
  'fonts/inter.ttf',
  'fonts/jetbrains-mono-OFL.txt',
  'fonts/jetbrains-mono.ttf',
  'fonts/literata-OFL.txt',
  'fonts/literata.ttf',
  'host.js',
  'index.html',
  'shared-flows.js',
  'shared.css',
  'shortcuts.css',
  'shortcuts.js',
  'story.css',
  'story.js',
  'workspace-flows.js',
  'workspace.css',
]);
const contractScenarios = new Set(['rail', 'overflow', 'compact', 'menu']);
const themes = new Set(['light', 'dark']);
const referenceFields = ['fileKey', 'nodeId', 'revision', 'approval'];
const decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });

const isRecord = value => value !== null && typeof value === 'object' &&
  (Object.getPrototypeOf(value) === Object.prototype || Object.getPrototypeOf(value) === null);
const isText = value => typeof value === 'string' && value.trim().length > 0;
const isCaseId = value => typeof value === 'string' && /^[a-z0-9][a-z0-9._-]*$/i.test(value);
const isDimension = value => Number.isSafeInteger(value) && value > 0;
const isScalar = value => typeof value === 'string' || typeof value === 'boolean' || Number.isFinite(value);

function requireObjectId(name, value) {
  if (typeof value !== 'string' || !/^[0-9a-f]{40}$/.test(value)) {
    throw new Error(`${name} must be a full lowercase Git SHA`);
  }
}

function caseMap(cases, source) {
  if (!Array.isArray(cases)) throw new Error(`${source} cases must be an array`);
  const indexed = new Map();
  for (const item of cases) {
    if (!isRecord(item) || !isCaseId(item.id)) throw new Error(`${source} has an invalid case ID`);
    if (indexed.has(item.id)) throw new Error(`${source} has duplicate case ID ${item.id}`);
    indexed.set(item.id, item);
  }
  return indexed;
}

function requireExpected({ id, expected }) {
  if (!isRecord(expected) || !Object.keys(expected).length || !Object.values(expected).every(isScalar)) {
    throw new Error(`${id}: expected must contain scalar observations`);
  }
}

function readContract(contractBytes) {
  if (typeof contractBytes !== 'string' && !(contractBytes instanceof Uint8Array)) {
    throw new Error('Visual contract bytes are required');
  }
  let contract;
  try {
    contract = JSON.parse(typeof contractBytes === 'string' ? contractBytes : decoder.decode(contractBytes));
  } catch (error) {
    throw new Error('Invalid visual contract JSON: ' + error.message, { cause: error });
  }
  if (!isRecord(contract) || contract.schemaVersion !== 1) {
    throw new Error('Unsupported visual contract schemaVersion');
  }
  const cases = caseMap(contract.cases, 'Visual contract');
  if (cases.size === 0) throw new Error('Visual contract must define at least one case');
  for (const item of cases.values()) {
    if (!contractScenarios.has(item.scenario) || !themes.has(item.theme)) {
      throw new Error(`${item.id}: unsupported scenario or theme`);
    }
    if (!isDimension(item.width) || !isDimension(item.height)) {
      throw new Error(`${item.id}: width and height must be positive integers`);
    }
    if (!isRecord(item.reference) || referenceFields.some(field => !isText(item.reference[field]))) {
      throw new Error(`${item.id}: incomplete design reference`);
    }
    requireExpected(item);
  }
  return contract.cases;
}

function pathImpact(path) {
  if (visualPaths.has(path) ||
      /^src\/story_writing_agents\/writing_desktop[^/]*\.py$/.test(path)) return 'visual';
  if (path.startsWith(assetDirectory)) {
    return registeredAssets.has(path.slice(assetDirectory.length)) ? 'visual' : 'unmapped';
  }
  return 'unrelated';
}

export function classifyVisualPaths(paths) {
  if (!Array.isArray(paths) || paths.some(path =>
    typeof path !== 'string' || path.includes('\0') || path.split('/').some(part => ['', '.', '..'].includes(part)))) {
    throw new Error('Paths must be repository-relative Git paths');
  }
  const changedPaths = [...new Set(paths)].sort();
  const unmapped = [];
  let affected = false;
  for (const path of changedPaths) {
    const impact = pathImpact(path);
    if (impact === 'unmapped') unmapped.push(path);
    affected ||= impact !== 'unrelated';
  }
  return { paths: changedPaths, unmapped, affected };
}

export function buildVisualPlan({ base, head, checkout, tree, paths, contractBytes }) {
  for (const [name, value] of Object.entries({ base, head, checkout, tree })) requireObjectId(name, value);
  const contractCases = readContract(contractBytes);
  const impact = classifyVisualPaths(paths);
  return {
    schemaVersion: 1, base, head, checkout, tree,
    contractSha256: createHash('sha256').update(contractBytes).digest('hex'),
    paths: impact.paths,
    unmapped: impact.unmapped,
    cases: impact.affected ? contractCases : [],
  };
}

function compareObservations({ id, expected }, { actual, error }, problems) {
  if (error !== undefined) {
    problems.push(isText(error) ? `${id}: measurement failed: ${error}` : `${id}: invalid measurement error`);
    return;
  }
  if (!isRecord(actual)) {
    problems.push(`${id}: actual observations must be a record`);
    return;
  }
  for (const [key, value] of Object.entries(expected)) {
    const label = `${id} ${JSON.stringify(key)}`;
    if (!Object.hasOwn(actual, key)) problems.push(`${label}: missing observation`);
    else if (!isScalar(actual[key])) problems.push(`${label}: observation must be a scalar`);
    else if (actual[key] !== value) {
      problems.push(`${label}: expected ${JSON.stringify(value)}, got ${JSON.stringify(actual[key])}`);
    }
  }
  for (const key of Object.keys(actual)) {
    if (!Object.hasOwn(expected, key)) problems.push(`${id} ${JSON.stringify(key)}: unexpected observation`);
  }
}

export function verifyVisualMeasurements(plan, report) {
  if (!isRecord(plan) || plan.schemaVersion !== 1) throw new Error('Unsupported visual plan schemaVersion');
  const planned = caseMap(plan.cases, 'Visual plan');
  if (!isRecord(report) || report.schemaVersion !== 1) throw new Error('Unsupported visual report schemaVersion');
  const { host } = report;
  if (!isRecord(host) || host.system !== 'macOS' || !isText(host.version) || !isText(host.architecture)) {
    throw new Error('Visual report must identify the macOS host, version and architecture');
  }
  const measured = caseMap(report.cases, 'Visual report');
  const problems = [];
  for (const [id, item] of planned) {
    requireExpected(item);
    if (measured.has(id)) compareObservations(item, measured.get(id), problems);
    else problems.push(`${id}: missing measurement case`);
  }
  for (const id of measured.keys()) {
    if (!planned.has(id)) problems.push(`${id}: unexpected measurement case`);
  }
  if (problems.length) throw new Error('Visual measurements failed:\n' + problems.join('\n'));
  return { host: { ...host }, caseIds: [...planned.keys()] };
}

function git(...args) {
  return execFileSync('git', ['--no-replace-objects', ...args], { maxBuffer: 16 * 1024 * 1024 });
}

function planCheckout(base, head, checkout) {
  for (const [name, value] of Object.entries({ base, head, checkout })) requireObjectId(name, value);
  const parents = git('rev-list', '--parents', '--max-count=1', checkout, '--').toString('utf8').trim();
  if (parents !== `${checkout} ${base} ${head}`) {
    throw new Error('Checkout must be a merge commit with exactly base and head as its ordered parents');
  }
  const tree = git('rev-parse', '--verify', `${checkout}^{tree}`).toString('utf8').trim();
  const changed = decoder.decode(git('diff', '--no-ext-diff', '--no-relative', '--no-renames', '--name-only', '-z',
    base, checkout, '--'));
  if (changed && !changed.endsWith('\0')) throw new Error('Git changed paths must be NUL-terminated');
  const paths = changed ? changed.slice(0, -1).split('\0') : [];
  const contractBytes = git('show', `${checkout}:${contractPath}`);
  return buildVisualPlan({ base, head, checkout, tree, paths, contractBytes });
}

function main([command, ...args]) {
  if (command === 'plan' && args.length === 4) {
    const [base, head, checkout, output] = args;
    const plan = planCheckout(base, head, checkout);
    writeFileSync(output, JSON.stringify(plan, null, 2) + '\n');
  } else if (command === 'check' && args.length === 2) {
    const [plan, report] = args.map(path => JSON.parse(readFileSync(path, 'utf8')));
    console.log(JSON.stringify(verifyVisualMeasurements(plan, report)));
  } else {
    throw new Error('Usage: visual-contracts.mjs plan BASE HEAD CHECKOUT OUTPUT | check PLAN REPORT');
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  try {
    main(process.argv.slice(2));
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
