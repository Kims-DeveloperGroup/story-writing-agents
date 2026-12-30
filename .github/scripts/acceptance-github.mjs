import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

import { checkCompletion, checkPullRequest, childProblems, completionReference, delivery, designBindingCommentId, managedIssue } from './acceptance-gate.mjs';
import { checkVisualEvidence, localVisualCommentId, readVisualArtifact, visualRunPR } from './visual-acceptance.mjs';

const [mode, repository, argument] = process.argv.slice(2);
const context = 'Acceptance gate';
const shaPattern = /^[0-9a-f]{40}$/;
const positive = /^[1-9]\d*$/;

if (!/^[\w.-]+\/[\w.-]+$/.test(repository || '') || !['pr', 'issue', 'publish', 'audit', 'dispatch'].includes(mode)) {
  throw new Error('Usage: node .github/scripts/acceptance-github.mjs <pr|issue|publish|audit|dispatch> OWNER/REPO <number>');
}
const root = 'repos/' + repository;
const apiVersion = 'X-GitHub-Api-Version: 2026-03-10';

function api(path, { pages = false, method, data } = {}) {
  const args = ['api', '-H', apiVersion, path];
  if (pages) args.push('--paginate', '--slurp');
  if (method) args.push('--method', method, '--input', '-');
  const result = execFileSync('gh', args, {
    encoding: 'utf8', input: data ? JSON.stringify(data) : undefined,
    maxBuffer: 16 * 1024 * 1024, stdio: ['pipe', 'pipe', 'inherit'],
  });
  const decoded = JSON.parse(result);
  return pages ? decoded.flat() : decoded;
}

function getIssue(number) {
  return api(root + '/issues/' + number);
}

function getPull(number) {
  return api(root + '/pulls/' + number);
}

function childrenOf(number) {
  return api(root + '/issues/' + number + '/sub_issues?per_page=100', { pages: true });
}

function openPulls() {
  return api(root + '/pulls?state=open&base=main&per_page=100', { pages: true });
}

function repositoryQuery(query, variables) {
  const [owner, name] = repository.split('/');
  const response = api('graphql', {
    method: 'POST', data: { query, variables: { owner, name, ...variables } },
  });
  if (response.errors || !response.data?.repository) throw new Error('Unable to read GitHub repository records');
  return response.data.repository;
}

function linkedInDevelopment(pr, number) {
  const query = 'query($owner:String!,$name:String!,$number:Int!,$pull:Int!) {' +
    'repository(owner:$owner,name:$name){issue(number:$number){linkedBranches(first:100)' +
    '{nodes{ref{name repository{nameWithOwner}}}}}pullRequest(number:$pull)' +
    '{closingIssuesReferences(first:20){nodes{number repository{nameWithOwner}}}}}}';
  const records = repositoryQuery(query, { number, pull: pr.number });
  const branches = records?.issue?.linkedBranches?.nodes;
  const issues = records?.pullRequest?.closingIssuesReferences?.nodes;
  if (!Array.isArray(branches) || !Array.isArray(issues)) {
    throw new Error('Unable to read native Development links');
  }
  return branches.some(({ ref }) =>
    ref?.name === pr.head.ref && ref.repository?.nameWithOwner === pr.head.repo?.full_name) ||
    issues.some(issue => issue.number === number && issue.repository?.nameWithOwner === repository);
}

function mergedCommit(number) {
  const query = 'query($owner:String!,$name:String!,$number:Int!) {' +
    'repository(owner:$owner,name:$name){pullRequest(number:$number){mergeCommit{oid}}}}';
  return repositoryQuery(query, { number }).pullRequest?.mergeCommit?.oid;
}

function getDesignBindingReview(pr, issue) {
  const id = designBindingCommentId(pr, issue);
  if (!id) return undefined;
  try {
    return api(root + '/issues/comments/' + id);
  } catch {
    // An inaccessible or deleted review cannot support acceptance.
    return undefined;
  }
}

function currentProblemIds(pr, issue, bindingReview) {
  const prefix = root + '/pulls/' + pr.number;
  const commits = api(prefix + '/commits?per_page=100', { pages: true });
  if (commits.length !== pr.commits) throw new Error('Unable to verify every PR commit');
  return checkPullRequest(pr, issue, commits.map(commit => commit.commit.message), bindingReview);
}

function evaluatePull(pr, issue) {
  const owner = delivery(pr.body);
  const children = owner.number && owner.mode === 'complete' ? childrenOf(owner.number) : [];
  const bindingReview = getDesignBindingReview(pr, issue);
  const problems = currentProblemIds(pr, issue, bindingReview);
  if (pr.state === 'open' && issue?.state === 'closed') {
    problems.push('The owning Issue is closed');
  }
  if (pr.state === 'open' && issue && !linkedInDevelopment(pr, issue.number)) {
    problems.push('Link the branch or PR in the owning Issue Development section');
  }
  problems.push(...childProblems(children));
  return { problems, children, bindingReview };
}

function issueFor(pr) {
  const { number } = delivery(pr.body);
  return number ? getIssue(number) : undefined;
}

function snapshot(pr, issue, children, bindingReview) {
  return createHash('sha256').update(JSON.stringify([
    pr.number, pr.head.sha, pr.base.sha, pr.merge_commit_sha, pr.body, pr.state, pr.draft,
    issue?.number, issue?.body, issue?.state,
    children.map(child => [child.number, child.state, child.state_reason, child.body]),
    [bindingReview?.html_url, bindingReview?.author_association, bindingReview?.body],
  ])).digest('hex');
}

function evaluateStable(pr) {
  const issue = issueFor(pr);
  const { problems, children, bindingReview } = evaluatePull(pr, issue);
  const before = snapshot(pr, issue, children, bindingReview);
  if (pr.state === 'open' && !pr.draft && !problems.length) {
    try {
      checkVisualEvidence(pr, { root, api, readArtifact: (id, entry) => readVisualArtifact(root, id, entry) });
    } catch (error) {
      problems.push('WebKit visual validation: ' + error.message.replace(/\r?\n/g, '; '));
    }
  }
  const current = getPull(pr.number);
  const latestIssue = issueFor(current);
  const latestChildren = latestIssue && delivery(current.body).mode === 'complete' ? childrenOf(latestIssue.number) : [];
  if (before !== snapshot(current, latestIssue, latestChildren, getDesignBindingReview(current, latestIssue))) {
    problems.push('Acceptance inputs changed during evaluation; run the gate again');
  }
  if (current.state === 'open' && latestIssue && !linkedInDevelopment(current, latestIssue.number)) {
    problems.push('The candidate Development link is missing');
  }
  if (pr.draft) problems.push('PR is still a draft');
  return problems;
}

function status(sha, state, description) {
  if (!shaPattern.test(sha)) throw new Error('Invalid candidate SHA');
  const run = process.env.GITHUB_RUN_ID;
  const data = { state, context, description };
  if (positive.test(run || '')) data.target_url = 'https://github.com/' + repository + '/actions/runs/' + run;
  api(root + '/statuses/' + sha, { method: 'POST', data });
}

function publish(number) {
  const pr = getPull(number);
  if (pr.base.ref !== 'main') return;
  if (pr.state !== 'open' && !pr.merged) return;
  const sameCandidate = openPulls().filter(other => other.head.sha === pr.head.sha);
  if (pr.merged && sameCandidate.length) throw new Error('An open main PR already uses this candidate');
  status(pr.head.sha, 'pending', 'Checking Issue and PR acceptance evidence');
  try {
    if (pr.state === 'open' && sameCandidate.length !== 1) {
      throw new Error('Multiple open main PRs share this candidate; use distinct commits');
    }
    const problems = evaluateStable(pr);
    report(problems);
    status(pr.head.sha, problems.length ? 'failure' : 'success',
      problems.length ? 'Acceptance criteria failed; see gate output' : 'Current acceptance records verified');
  } catch (error) {
    status(pr.head.sha, 'error', 'Acceptance records unavailable; see gate output');
    throw error;
  }
}

function completion(issue) {
  const children = childrenOf(issue.number);
  const evidence = completionReference(issue, repository);
  const prProblems = [];
  if (evidence.commentId && children.length) {
    const comment = api(root + '/issues/comments/' + evidence.commentId);
    if (!comment.issue_url?.endsWith('/' + root + '/issues/' + issue.number) ||
        !['OWNER', 'MEMBER', 'COLLABORATOR'].includes(comment.author_association)) {
      prProblems.push('Parent completion requires an integration comment on its own Issue from a repository collaborator');
    }
  }
  if (evidence.prNumber) {
    const pr = getPull(evidence.prNumber);
    if (!pr.merged || pr.base.ref !== 'main' || delivery(pr.body).mode !== 'complete') {
      prProblems.push('Completion PR must be a completing delivery merged to main');
    } else {
      const sha = mergedCommit(pr.number);
      if (!shaPattern.test(sha || '')) throw new Error('Unable to verify the PR merge commit');
      const compare = api(root + '/compare/' + sha + '...main?per_page=1');
      if (compare.behind_by !== 0) prProblems.push('Completion merge is not integrated on current main');
      prProblems.push(...currentProblemIds(pr, issue, getDesignBindingReview(pr, issue)));
    }
  }
  return checkCompletion(issue, children, evidence, prProblems);
}

function report(problems) {
  for (const problem of problems) console.log('- ' + problem);
  if (!problems.length) console.log('Acceptance gate passed');
  return problems.length === 0;
}

function audit(number) {
  const issue = getIssue(number);
  if (issue.state !== 'closed' || issue.state_reason !== 'completed' || !managedIssue(issue)) return;
  const problems = completion(issue);
  if (report(problems)) return;
  const fresh = getIssue(number);
  if (fresh.state !== 'closed' || fresh.state_reason !== 'completed' ||
      fresh.closed_at !== issue.closed_at || fresh.body !== issue.body) {
    throw new Error('Issue changed during audit; verify its current disposition');
  }

  const reopened = api(root + '/issues/' + number, {
    method: 'PATCH', data: { state: 'open' },
  });
  if (reopened.state !== 'open') throw new Error('Issue did not reopen');
  api(root + '/issues/' + number + '/comments', {
    method: 'POST', data: { body: 'Acceptance gate reopened this Issue after a completed closure.\n\n' +
      problems.map(problem => '- ' + problem).join('\n') +
      '\n\nRoot can close the Issue after recording current evidence for the remaining criteria.' },
  });
}

function dispatch() {
  const event = JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH, 'utf8'));
  if (process.env.GITHUB_EVENT_NAME === 'workflow_dispatch') {
    const number = event.inputs?.pr_number;
    if (!positive.test(String(number))) throw new Error('Provide a PR number');
    publish(Number(number));
    return;
  }
  if (['issues', 'push'].includes(process.env.GITHUB_EVENT_NAME)) {
    publishAll(openPulls().map(pr => pr.number));
    return;
  }
  if (process.env.GITHUB_EVENT_NAME === 'issue_comment') {
    const number = event.issue?.number;
    const commentId = String(event.comment?.id);
    if (!event.issue?.pull_request || event.issue.state !== 'open' ||
        !positive.test(String(number)) || !positive.test(commentId)) return;
    const pr = getPull(number);
    if (pr.state === 'open' && pr.base.ref === 'main' &&
        (localVisualCommentId(pr, root) === commentId ||
          designBindingCommentId(pr, issueFor(pr)) === commentId)) publish(number);
    return;
  }
  const run = event.workflow_run;
  const visual = visualRunPR(run);
  if (visual) {
    if (run.status === 'completed') publish(visual);
    return;
  }
  if (run?.event !== 'pull_request' || !shaPattern.test(run.head_sha || '')) return;
  const prs = new Set((run.pull_requests || []).map(pr => pr.number));
  if (!prs.size) {
    for (const pr of openPulls()) {
      if (pr.head.sha === run.head_sha && pr.head.ref === run.head_branch &&
          pr.head.repo?.id === run.head_repository?.id) prs.add(pr.number);
    }
  }
  publishAll(prs);
}

function publishAll(numbers) {
  const errors = [];
  for (const number of numbers) {
    try {
      publish(number);
    } catch (error) {
      errors.push(new Error('PR #' + number + ': ' + error.message));
    }
  }
  if (errors.length) throw new AggregateError(errors, 'Acceptance evaluation could not finish');
}

if (mode === 'dispatch') {
  dispatch();
} else {
  if (!positive.test(argument || '')) throw new Error('Provide an Issue or PR number');
  const number = Number(argument);
  if (mode === 'publish') publish(number);
  if (mode === 'audit') audit(number);
  if (mode === 'issue' && !report(completion(getIssue(number)))) process.exitCode = 1;
  if (mode === 'pr') {
    const pr = getPull(number);
    if (pr.base.ref !== 'main') throw new Error('The PR does not target main');
    console.log('PR #' + number + ' base ' + pr.base.sha + ' head ' + pr.head.sha);
    if (!report(evaluateStable(pr))) process.exitCode = 1;
  }
}
