const criterionId = '[A-Z][A-Z0-9-]*[0-9]';
const itemPattern = new RegExp('^ {0,3}[-*+] \\[([ xX])\\] \\*\\*(' + criterionId + ')\\*\\*\\s+(.+)$');
const taskPattern = /^\s*[-*+]\s+\[[ xX]\]/;
const closingReference = /\b(?:close[sd]?|fix(?:e[sd])?|resolv(?:e|es|ed))\s*:?\s*(?:(?:[\w.-]+\/[\w.-]+)?#\d+|https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/issues\/\d+)\b/i;

function markdownLines(body) {
  let fence;
  return (body || '').replace(/<!--[\s\S]*?-->/g, '').split(/\r?\n/).filter(line => {
    const marker = line.match(/^ {0,3}(\x60{3,}|~{3,})(.*)$/);
    if (fence) {
      if (marker && marker[1][0] === fence[0] && marker[1].length >= fence.length && !marker[2].trim()) {
        fence = undefined;
      }
      return false;
    }
    if (marker) {
      fence = marker[1];
      return false;
    }
    return true;
  });
}

function section(body, title) {
  const lines = markdownLines(body);
  const start = lines.findIndex(line => line.trim().toLowerCase() === ('## ' + title).toLowerCase());
  if (start < 0) return [];
  const end = lines.findIndex((line, index) => index > start && /^##? /.test(line));
  return lines.slice(start + 1, end < 0 ? undefined : end);
}

function singleValue(lines, prefix) {
  const values = lines.filter(line => line.startsWith(prefix)).map(line => line.slice(prefix.length).trim());
  return values.length === 1 ? values[0] : undefined;
}

function criteria(lines, name, problems) {
  const byId = new Map();
  for (const line of lines.filter(line => taskPattern.test(line))) {
    const match = itemPattern.exec(line);
    if (!match) {
      problems.push(name + ': every checkbox needs a stable bold criterion ID');
      continue;
    }
    const [, state, id, description] = match;
    if (byId.has(id)) problems.push(name + ': duplicate criterion ' + id);
    byId.set(id, { checked: state.toLowerCase() === 'x', description });
  }
  if (!byId.size) problems.push(name + ': no acceptance criteria');
  return byId;
}

function githubEvidence(line) {
  return /https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/(?:pull\/\d+|issues\/\d+|actions\/runs\/\d+|commit\/[a-f0-9]{7,40})(?:[\/#?][^\s)>]*)?(?=$|[\s)>])/.test(line || '');
}

export function delivery(body) {
  const related = section(body, 'Related Issue');
  const refs = related.map(line => /^Refs #([1-9]\d*)$/.exec(line.trim())).filter(Boolean);
  return {
    number: refs.length === 1 ? Number(refs[0][1]) : undefined,
    mode: singleValue(related, 'Delivery:'),
  };
}

const baselinePrefix = 'Specification baseline:';
const mappingPrefix = 'Specification mapping:';
const mappingPattern = new RegExp('^' + mappingPrefix + '\\s+(SPEC-[1-9]\\d*)\\s+(' + criterionId + ')$');

function specificationRecords(lines, heading, name, issue, required, problems) {
  const headings = lines.filter(line => line.trim() === '### ' + heading);
  if (headings.length !== 1) problems.push(name + ': record one ' + heading + ' section');
  const start = lines.indexOf(headings[0]);
  const end = lines.findIndex((line, index) => index > start && /^ {0,3}### /.test(line));
  const scope = start < 0 ? [] : lines.slice(start + 1, end < 0 ? undefined : end);
  const baseline = singleValue(scope, baselinePrefix);
  const validBlob = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/blob\/[a-f0-9]{40}\/[^\s<>?#]+(?:#[^\s<>]+)?$/.test(baseline || '');
  const commentPrefix = issue.html_url + '#issuecomment-';
  const validComment = issue.html_url && baseline?.startsWith(commentPrefix) &&
    /^[1-9]\d*$/.test(baseline.slice(commentPrefix.length));
  if (!validBlob && !validComment) problems.push(name + ': record one specification baseline permalink');
  const pairs = new Set();
  const covered = new Set();
  for (const line of scope.filter(line => line.startsWith(mappingPrefix))) {
    const match = mappingPattern.exec(line.trimEnd());
    if (!match) {
      problems.push(name + ': invalid specification mapping');
      continue;
    }
    const [, spec, criterion] = match;
    const pair = spec + ' ' + criterion;
    if (pairs.has(pair)) problems.push(name + ': duplicate specification mapping ' + pair);
    pairs.add(pair);
    if (!required.has(criterion)) problems.push(name + ': unknown mapped criterion ' + criterion);
    covered.add(criterion);
  }
  for (const id of required.keys()) {
    if (!covered.has(id)) problems.push(name + ': missing specification mapping for ' + id);
  }
  return { baseline, pairs };
}

function checkSpecifications(pr, issue, required, problems) {
  const issueLines = section(issue.body, 'Use cases and expected results');
  const prLines = section(pr.body, 'What changed');
  const issueHeading = 'Design and specifications';
  const prHeading = 'Design conformance';
  const present = [...markdownLines(issue.body), ...markdownLines(pr.body)].some(line => {
    const value = line.trim();
    return value === '### ' + issueHeading || value === '### ' + prHeading ||
      value.startsWith(baselinePrefix) || value.startsWith(mappingPrefix);
  });
  if (!present) return;

  const planned = specificationRecords(issueLines, issueHeading, 'Issue design', issue, required, problems);
  const delivered = specificationRecords(prLines, prHeading, 'PR design', issue, required, problems);
  if (planned.baseline !== delivered.baseline) problems.push('PR design: specification baseline differs from Issue');
  if (planned.pairs.size !== delivered.pairs.size || [...planned.pairs].some(pair => !delivered.pairs.has(pair))) {
    problems.push('PR design: specification mappings differ from Issue');
  }
}

const designBindingCriterion = 'UI-BIND-01';
const independentDesignQA = 'Independent design QA:';

function hasDesignImpact(issue) {
  return section(issue?.body, 'Implementation summary').some(line => /^Design impact:\s*required\b/i.test(line));
}

function needsDesignBindingReview(pr, issue) {
  return hasDesignImpact(issue) && (pr.state === 'open' ||
    section(issue.body, 'Acceptance criteria').some(line => itemPattern.exec(line)?.[2] === designBindingCriterion));
}

export function designBindingCommentId(pr, issue) {
  if (!needsDesignBindingReview(pr, issue) || !pr.html_url) return undefined;
  const url = singleValue(section(pr.body, 'Verification'), independentDesignQA);
  const prefix = pr.html_url + '#issuecomment-';
  if (!url?.startsWith(prefix)) return undefined;
  const id = url.slice(prefix.length);
  return /^[1-9]\d*$/.test(id) ? id : undefined;
}

function isFigmaNodeLink(value) {
  if (!value || !URL.canParse(value)) return false;
  const url = new URL(value);
  return url.protocol === 'https:' && ['www.figma.com', 'figma.com'].includes(url.host) &&
    !url.username && !url.password && /^\/design\/[a-z\d]+(?:\/[^/]+)?\/?$/i.test(url.pathname) &&
    /^\d+[:-]\d+$/.test(url.searchParams.get('node-id') || '');
}

function checkDesignBindings(pr, issue, required, checklist, comment, problems) {
  if (!needsDesignBindingReview(pr, issue)) return;
  if (!required.get(designBindingCriterion)?.checked || !checklist.get(designBindingCriterion)?.checked) {
    problems.push(designBindingCriterion + ': check the design asset binding criterion in the Issue and PR');
  }
  const id = designBindingCommentId(pr, issue);
  if (!id || comment?.html_url !== pr.html_url + '#issuecomment-' + id ||
      !['OWNER', 'MEMBER', 'COLLABORATOR'].includes(comment.author_association)) {
    problems.push(designBindingCriterion + ': link an independent design QA comment on this PR from a repository collaborator');
    return;
  }
  const record = markdownLines(comment.body);
  if (singleValue(record, 'Design asset bindings verified:') !== pr.head.sha ||
      !isFigmaNodeLink(singleValue(record, 'Figma binding scope:'))) {
    problems.push(designBindingCriterion + ': the design QA comment needs the current candidate head and a Figma scope node link');
  }
}

export function checkPullRequest(pr, issue, commitMessages = [], designBindingReview) {
  const problems = [];
  const { number, mode } = delivery(pr.body);
  if (!number || issue?.number !== number || issue?.pull_request) {
    return ['Related Issue: identify one owning Issue with Refs #N'];
  }
  if (pr.head.ref.match(/^issue-([1-9]\d*)-/)?.[1] !== String(number)) {
    problems.push('Head branch does not identify Issue #' + number);
  }
  if (!['complete', 'partial'].includes(mode)) problems.push('Related Issue: use Delivery: complete or Delivery: partial');
  if ([...markdownLines(pr.body), ...commitMessages].some(line => closingReference.test(line))) {
    problems.push('Remove automatic Issue closing references from the PR body and commits');
  }
  const required = criteria(section(issue.body, 'Acceptance criteria'), 'Issue #' + number, problems);
  checkSpecifications(pr, issue, required, problems);
  const verification = section(pr.body, 'Verification');
  const recordedHead = singleValue(verification, 'Candidate head:')?.replace(/^\x60|\x60$/g, '');
  if (recordedHead !== pr.head.sha) problems.push('Verification: record the current candidate head ' + pr.head.sha);
  const checklist = criteria(verification, 'PR Verification', problems);
  if (hasDesignImpact(issue) && !githubEvidence(singleValue(verification, independentDesignQA))) {
    problems.push('Verification: independent design QA evidence is missing');
  }
  checkDesignBindings(pr, issue, required, checklist, designBindingReview, problems);
  let delivered = 0;
  let remaining = 0;
  for (const [id, item] of required) {
    const result = checklist.get(id);
    if (!result) {
      problems.push(id + ': missing from PR Verification');
      continue;
    }
    if (result.checked) {
      if (!preexistingEvidence(result.description)) delivered += 1;
      if (!item.checked) problems.push(id + ': Issue acceptance checkbox is open');
      if (!githubEvidence(result.description)) problems.push(id + ': verification evidence link is missing');
    } else {
      remaining += 1;
      if (mode === 'complete') problems.push(id + ': PR acceptance checkbox is open');
      if (item.checked) problems.push(id + ': PR and Issue checkbox disagree');
      if (mode === 'partial' && !/Owner:\s*@[\w-]+\s+Next:\s*\S/i.test(result.description)) {
        problems.push(id + ': remaining work needs Owner: @login Next: action');
      }
    }
  }
  for (const id of checklist.keys()) {
    if (!required.has(id)) problems.push(id + ': no matching Issue acceptance criterion');
  }
  if (!delivered) problems.push('PR Verification: no criteria delivered');
  if (mode === 'partial' && !remaining) problems.push('Partial delivery needs at least one remaining criterion');
  return problems;
}

function preexistingEvidence(description) {
  return /^Prior evidence:\s+/.test(description) && githubEvidence(description);
}

export function managedIssue(issue) {
  return Boolean(issue.milestone) ||
    markdownLines(issue.body).some(line => /^## Acceptance criteria\s*$/i.test(line)) ||
    (issue.labels || []).some(label => label.name === 'workflow:managed');
}

export function completionReference(issue, repository) {
  const value = singleValue(section(issue.body, 'Related work and verification plan'), 'Completion evidence:');
  const pullPrefix = 'https://github.com/' + repository + '/pull/';
  const pull = value?.startsWith(pullPrefix) && value.slice(pullPrefix.length).match(/^([1-9]\d*)(?:#[^\s]+)?$/);
  const issuePrefix = 'https://github.com/' + repository + '/issues/' + issue.number + '#issuecomment-';
  const comment = value?.startsWith(issuePrefix) && value.slice(issuePrefix.length).match(/^[1-9]\d*$/);
  return {
    present: Boolean(pull || comment),
    prNumber: pull ? Number(pull[1]) : undefined,
    commentId: comment ? comment[0] : undefined,
  };
}

export function checkCompletion(issue, children, evidence, prProblems) {
  const problems = [];
  const required = criteria(section(issue.body, 'Acceptance criteria'), 'Issue #' + issue.number, problems);
  for (const [id, item] of required) {
    if (!item.checked) problems.push(id + ': Issue acceptance checkbox is open');
  }
  if (!evidence.present) problems.push('Completion evidence is missing');
  if (!children.length && !evidence.prNumber) problems.push('Completion evidence must identify the merged completing PR');
  return [...problems, ...childProblems(children), ...prProblems];
}

export function childProblems(children) {
  const problems = [];
  for (const child of children) {
    if (child.state !== 'closed' || child.state_reason !== 'completed') {
      problems.push('Sub-Issue #' + child.number + ' is not completed');
      continue;
    }
    const required = criteria(section(child.body, 'Acceptance criteria'), 'Sub-Issue #' + child.number, problems);
    for (const [id, item] of required) {
      if (!item.checked) problems.push('Sub-Issue #' + child.number + ' has open criterion ' + id);
    }
  }
  return problems;
}
