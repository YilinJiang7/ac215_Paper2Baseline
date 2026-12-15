// Pure logic: turn backend progress events and the final result into what the
// screen shows. No React and no network in this file, so it is easy to test.

export const STEPS = [
  { id: 'read', name: 'Read paper',
    about: 'Pulls the method, equations and settings out of your PDF.',
    icon: 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 13h6M9 17h4' },
  { id: 'relevance', name: 'Check relevance',
    about: 'Makes sure the paper fits your goal before any code is written.',
    icon: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z' },
  { id: 'code', name: 'Find or write code',
    about: 'Recommends the official repository if one exists. Otherwise writes the code and reviews it.',
    icon: 'M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 6l-3 12' },
  { id: 'data', name: 'Prepare data',
    about: 'Gets a small dataset the code can run on.',
    icon: 'M4 6h16v12H4zM4 10h16M4 14h16M10 6v12' },
  { id: 'run', name: 'Run in sandbox',
    about: 'Runs the code in an isolated environment and records what happened.',
    icon: 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM10 9l5 3-5 3z' },
  { id: 'evaluate', name: 'Evaluate',
    about: 'Checks the results. If something looks wrong, fixes the code once and runs it again.',
    icon: 'M9 12l2 2 4-4M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6z' },
];

// Shown only when the backend starts an automatic repair.
export const FIX_STEP = {
  id: 'fix', name: 'Fix and re-run',
  about: 'The first result did not pass, so the code is fixed once and run again.',
  icon: 'M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7',
};

const ORDER = ['read', 'relevance', 'code', 'data', 'run', 'evaluate', 'fix'];

// Backend stage name -> step on screen. See backend/src/main.py, code_agent.py, validation.py.
const STAGE_TO_STEP = {
  papers: 'read', matching: 'relevance',
  code: 'code', search: 'code', writer: 'code', reviewer: 'code',
  dataset: 'data', execution: 'run', evaluation: 'evaluate',
  repair: 'fix', reexecution: 'fix', reevaluation: 'fix',
};
// Only these stages finish a step; "writer done" is still inside "Find or write code".
const CLOSING_STAGES = new Set(['papers', 'matching', 'code', 'dataset', 'execution', 'evaluation', 'reevaluation']);

export function initialProgress() {
  return {
    states: { read: 'pending', relevance: 'pending', code: 'pending', data: 'pending', run: 'pending', evaluate: 'pending', fix: 'pending' },
    hasFix: false, current: null, live: '',
    log: {}, // step id -> { messages: [...], start, end }: what the backend said about that step
  };
}

export function visibleSteps(hasFix) {
  return hasFix ? [...STEPS, FIX_STEP] : STEPS;
}

function record(next, step, message, now, closes = false) {
  const before = next.log[step];
  const entry = before ? { ...before, messages: [...before.messages] } : { messages: [], start: now, end: null };
  if (message && entry.messages[entry.messages.length - 1] !== message) entry.messages.push(message);
  if (closes && entry.end === null) entry.end = now;
  next.log = { ...next.log, [step]: entry };
}

/** Apply one event from POST /pipeline/stream. Returns a new progress object. */
export function applyEvent(progress, event, now = Date.now()) {
  if (!event || event.type !== 'progress') return progress;
  const { stage, state, message = '' } = event;
  const next = { ...progress, states: { ...progress.states } };

  if (stage === 'validation') {
    if (state === 'skipped') {
      for (const id of ['data', 'run', 'evaluate']) {
        if (next.states[id] === 'pending') { next.states[id] = 'skipped'; record(next, id, message, now, true); }
      }
    } else if (state === 'running') next.live = message;
    return next;
  }
  if (stage === 'model_response') {
    next.live = message;
    if (next.current) record(next, next.current, message, now);
    return next;
  }

  const step = STAGE_TO_STEP[stage];
  if (!step) return progress;
  if (step === 'fix') next.hasFix = true;

  if (state === 'running') {
    // A later step started, so anything still marked running before it has finished.
    for (const id of ORDER.slice(0, ORDER.indexOf(step))) {
      if (next.states[id] === 'running') { next.states[id] = 'done'; record(next, id, '', now, true); }
    }
    next.states[step] = 'running';
    next.current = step;
    next.live = message;
    record(next, step, message, now);
  } else if (state === 'done') {
    const closes = CLOSING_STAGES.has(stage);
    if (closes) next.states[step] = 'done';
    else next.live = message;
    record(next, step, message, now, closes);
  } else if (state === 'skipped') {
    next.states[step] = 'skipped';
    record(next, step, message, now, true);
  } else if (state === 'error') {
    next.states[step] = 'error';
    next.current = step;
    next.live = message;
    record(next, step, message, now, true);
  }
  return next;
}

/**
 * What a step's panel shows before the final result exists (while the run is
 * still going, or after it stopped): the backend's own messages for that step.
 */
export function liveDetails(stepId, progress, { stopped = false } = {}) {
  const entry = progress.log?.[stepId];
  const state = progress.states[stepId];
  const took = entry && entry.end !== null ? duration(entry.end - entry.start) : '';
  const summary = state === 'skipped' ? 'This step was skipped.'
    : state === 'error' ? 'This step stopped with an error.'
    : took ? `Finished in ${took}.` : 'Finished.';
  return {
    summary,
    rows: keep([row('What happened', entry?.messages || [])]),
    note: stopped ? '' : 'The full details appear here when the run finishes.',
  };
}

/** The run failed or the connection dropped: mark the step that was in flight. */
export function markFailed(progress) {
  const states = { ...progress.states };
  let current = progress.current;
  const running = ORDER.find((id) => states[id] === 'running');
  if (running) { states[running] = 'error'; current = running; }
  else if (!ORDER.some((id) => states[id] === 'error')) {
    const first = ORDER.find((id) => states[id] === 'pending') || 'read';
    states[first] = 'error'; current = first;
  }
  return { ...progress, states, current };
}

const last = (list) => (Array.isArray(list) && list.length ? list[list.length - 1] : undefined);
const validationOf = (result) => result?.code_result?.validation;

/** Final step states, read from the result itself (the source of truth once a run ends). */
export function statesFromResult(result) {
  const states = { read: 'done', relevance: 'done', code: 'skipped', data: 'skipped', run: 'skipped', evaluate: 'skipped', fix: 'pending' };
  const code = result?.code_result;
  if (!code) return { states, hasFix: false };
  states.code = 'done';
  const validation = code.validation;
  if (code.mode !== 'generated_codebase' || !validation) return { states, hasFix: false };

  const attempts = validation.attempts || [];
  const [first, second] = attempts;
  const failedAt = validation.status === 'error' ? validation.stage : null;
  const hasFix = attempts.length > 1 || Boolean(validation.revised_run_id) || failedAt === 'writer_repair';

  states.data = validation.dataset ? 'done' : (failedAt === 'dataset' || failedAt === 'artifact') ? 'error' : 'skipped';
  if (first) {
    states.run = first.execution?.status === 'succeeded' ? 'done' : 'warn';
    const verdict = first.evaluation_report?.verdict;
    states.evaluate = verdict === 'ok' ? 'done' : (verdict || first.evaluation_error) ? 'warn' : 'skipped';
  } else if (failedAt === 'execution') states.run = 'error';

  if (hasFix) {
    if (second) states.fix = second.outcome === 'succeeded' && second.evaluation_report?.verdict === 'ok' ? 'done' : 'warn';
    else states.fix = 'error';
  }
  return { states, hasFix };
}

const OUTCOME_TEXT = {
  failed: 'The code stopped with an error',
  timeout: 'The run timed out',
  install_failed: 'The dependencies could not be installed',
  invalid_spec: 'No runnable entry point was found',
  invalid_metrics: 'Ran, but produced no usable metrics',
  error: 'The sandbox itself failed',
  inconclusive: 'The result could not be judged',
};

const DATA_NOTE = {
  synthetic: "Checked on generated data. This is not a reproduction of the paper's results.",
  substitute_dataset: "Checked on a different real dataset for the same task. Scores are not comparable with the paper.",
  paper_dataset_subset: "Checked on a small sample of the paper's dataset, not the full benchmark.",
  none: "The program made its own data, so this run says little about the paper's results.",
};

const DATA_STEP_NOTE = {
  synthetic: 'Generated data shows that the code runs. Scores on it cannot be compared with the paper.',
  substitute_dataset: 'This is a different real dataset for the same task. Scores on it cannot be compared with the paper.',
  paper_dataset_subset: "This is a small sample of the paper's own dataset, not the full benchmark.",
};

/**
 * What the finished screen says. kind is one of:
 * ready | attention | failed | unverified | repository | no_match
 * Running the code and passing the result check are separate facts and are never merged.
 */
export function summarize(result) {
  const code = result?.code_result;
  if (!code) {
    const match = (result?.purpose_matches || [])[0];
    return { kind: 'no_match', tone: 'neutral', title: 'This paper does not match your goal',
      status: 'No code was written', note: match?.reason || '' };
  }
  if (code.mode === 'existing_repository') {
    const all = [...(code.repository_search?.repositories || [])].sort((a, b) => (b.confidence || 0) - (a.confidence || 0));
    const confident = all.filter((repo) => (repo.confidence || 0) >= 0.65);
    return { kind: 'repository', tone: 'neutral', title: 'An implementation already exists',
      status: 'Found on GitHub. Not run here.', repos: confident.length ? confident : all.slice(0, 1),
      note: 'Existing repositories are recommended as they are. Paper2Baseline does not run them.' };
  }

  const generated = code.generated || {};
  const base = { runId: generated.run_id, fileCount: (generated.files || []).length };
  const validation = code.validation;
  if (!validation) {
    return { ...base, kind: 'unverified', tone: 'warn', title: 'Your code is ready',
      status: 'Not run. The sandbox is not available here.', note: 'This code was reviewed but has not been executed.' };
  }

  const attempts = validation.attempts || [];
  const final = last(attempts) || {};
  const verdict = final.evaluation_report?.verdict;
  const fixed = attempts.length > 1;
  const note = DATA_NOTE[validation.dataset?.mode] || '';
  const status = validation.status;

  if (status === 'error') {
    const where = { artifact: 'before the run', dataset: 'while preparing data', execution: 'while running the code', writer_repair: 'during the automatic fix' }[validation.stage] || 'early';
    return { ...base, kind: 'failed', tone: 'bad', title: 'Your code was written, but the check stopped',
      status: `The check stopped ${where}`, note: validation.message || '' };
  }
  if (status === 'succeeded' && verdict === 'ok') {
    return { ...base, kind: 'ready', tone: 'good', title: 'Your baseline is ready',
      status: fixed ? 'Ran successfully after one automatic fix' : 'Ran successfully in a sandbox', note };
  }
  if (status === 'succeeded') {
    return { ...base, kind: 'attention', tone: 'warn', title: 'Your baseline ran',
      status: 'Ran in a sandbox, but the result check could not finish', note };
  }
  if (status === 'suspicious' || verdict === 'suspicious') {
    return { ...base, kind: 'attention', tone: 'warn', title: 'Your baseline runs, but check the results',
      status: fixed ? 'Ran, but the results still look off after one automatic fix' : 'Ran, but the results look off', note };
  }
  return { ...base, kind: 'failed', tone: 'bad', title: 'Your code needs a fix before it runs',
    status: (OUTCOME_TEXT[status] || `Run outcome: ${String(status).replace(/_/g, ' ')}`) + (fixed ? ', even after one automatic fix' : ''), note };
}

// ---------- details for each step ----------

const titleCase = (text) => String(text || '').replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
const row = (k, v) => ({ k, v });
const keep = (rows) => rows.filter((r) => (Array.isArray(r.v) ? r.v.length : r.v !== undefined && r.v !== null && r.v !== ''));

export function formatNumber(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return String(value);
  if (Number.isInteger(value)) return String(value);
  const abs = Math.abs(value);
  return abs >= 100 ? value.toFixed(1) : abs >= 1 ? value.toFixed(3) : String(Number(value.toPrecision(3)));
}

function metricLines(metrics, max = 8) {
  return Object.entries(metrics || {}).filter(([, v]) => typeof v === 'number').slice(0, max)
    .map(([name, v]) => `${name.replace(/_/g, ' ')}: ${formatNumber(v)}`);
}

function tailOf(execution) {
  const run = (execution?.phases || []).find((p) => p.name === 'run') || last(execution?.phases) || {};
  const text = execution?.status === 'succeeded'
    ? run.tails?.stdout
    : execution?.error_summary || run.tails?.stderr || run.tails?.stdout || run.tails?.install;
  return String(text || '').trimEnd().split('\n').slice(-14).join('\n');
}

function runRows(execution) {
  if (!execution) return [];
  const command = execution.spec?.command;
  const run = (execution.phases || []).find((p) => p.name === 'run');
  const times = (execution.phases || []).filter((p) => typeof p.duration_s === 'number')
    .map((p) => `${titleCase(p.name)} ${p.duration_s.toFixed(1)} s`).join(', ');
  const exit = run && run.exit_code !== undefined && run.exit_code !== null ? `, exit code ${run.exit_code}` : '';
  return keep([
    row('Command', Array.isArray(command) ? command.join(' ') : command),
    row('Result', (execution.status === 'succeeded' ? 'Finished' : titleCase(execution.status)) + exit),
    row('Time', times),
  ]);
}

const RUN_SUMMARY = {
  succeeded: 'The code ran from start to finish without errors.',
  failed: 'The code stopped with an error.',
  timeout: 'The run did not finish in time.',
  install_failed: 'The dependencies could not be installed.',
  invalid_spec: 'There was nothing runnable in the generated code.',
  error: 'The sandbox itself failed, not the code.',
};

function comparability(report, mode) {
  const value = report?.comparability;
  if (!value) return '';
  if (value === 'not_comparable') return mode === 'synthetic' ? 'Not comparable (generated data)' : 'Not comparable';
  if (value === 'same_dataset_subset') return "Comparable on a small sample of the paper's dataset";
  if (value === 'substitute_dataset') return 'Not comparable (different dataset, same task)';
  return titleCase(value);
}

function evaluationDetail(attempt, mode) {
  const report = attempt?.evaluation_report;
  if (!report) {
    return { summary: attempt?.evaluation_error ? 'The result check could not finish.' : 'The results were not checked.',
      rows: [], note: attempt?.evaluation_error || '' };
  }
  const verdict = report.verdict;
  const summary = verdict === 'ok' ? 'The results look right.'
    : verdict === 'suspicious' ? 'The results look off.'
    : verdict === 'failed' ? 'The run failed, so there were no results to check.'
    : 'The result could not be judged.';
  const baseline = report.baseline?.majority_accuracy;
  return {
    summary,
    rows: keep([
      row('Verdict', verdict === 'ok' ? 'OK' : titleCase(verdict)),
      row('Metrics', metricLines(report.metrics || attempt.execution?.metrics_raw)),
      row('Majority baseline', typeof baseline === 'number' ? formatNumber(baseline) : ''),
      row('Paper reports', (report.paper_reported || []).slice(0, 4).map((f) => `${f.metric}: ${f.value}`)),
      row('Against the paper', comparability(report, mode)),
      row('Suggested changes', report.suggestions || []),
    ]),
    note: report.reason || '',
  };
}

/** Content of the panel that opens when a step is clicked. Returns null if there is nothing to show. */
export function stepDetails(stepId, result) {
  if (!result) return null;
  const code = result.code_result;
  const generated = code?.generated || {};
  const validation = validationOf(result) || {};
  const attempts = validation.attempts || [];
  const mode = validation.dataset?.mode;

  if (stepId === 'read') {
    const papers = result.papers || [];
    if (papers.length === 1) {
      const p = papers[0];
      return { summary: 'Read the paper and kept the parts your goal needs.', rows: keep([
        row('Paper', p.title || p.source_filename || p.paper_id),
        row('File', p.title ? p.source_filename : ''),
        row('Pages', p.page_count),
        row('Methods', (p.method_names || []).slice(0, 6).join(', ')),
      ]), note: p.description || p.overall_summary || '' };
    }
    return { summary: `Read ${papers.length} papers.`,
      rows: papers.map((p, i) => row(`Paper ${i + 1}`, p.title || p.source_filename || p.paper_id)) };
  }

  if (stepId === 'relevance') {
    const matches = result.purpose_matches || [];
    if (matches.length === 1) {
      const m = matches[0];
      const summary = m.decision === 'relevant' ? 'This paper matches your goal.'
        : m.decision === 'partially_relevant' ? 'This paper partly matches your goal.'
        : 'This paper does not match your goal.';
      return { summary, rows: keep([
        row('Decision', titleCase(m.decision)),
        row('Useful parts', m.useful_aspects || []),
        row('Gaps', m.mismatches_or_gaps || []),
        row('Sections used', (m.selected_resources || []).map(titleCase).join(', ')),
      ]), note: m.reason || '' }; // long prose goes in the wide left column, in full
    }
    const selected = (result.selected_paper_ids || []).length;
    return { summary: `${selected} of ${matches.length} papers match your goal.`,
      rows: matches.map((m) => row(m.title || m.paper_id, `${titleCase(m.decision)}. ${m.reason || ''}`.trim())) };
  }

  if (stepId === 'code') {
    if (!code) return { summary: 'No code was written because no paper matched your goal.', rows: [] };
    if (code.mode === 'existing_repository') {
      const repos = summarize(result).repos || [];
      return { summary: 'Found an existing implementation, so no new code was written.',
        links: repos.map((r) => ({ href: r.html_url, label: String(r.html_url || '').replace(/^https?:\/\/(www\.)?/, ''),
          sub: [typeof r.confidence === 'number' ? `Confidence ${r.confidence.toFixed(2)}` : '', r.reason].filter(Boolean).join('. ') })),
        rows: [], note: 'Existing repositories are recommended as they are. Paper2Baseline does not run them.' };
    }
    const review = generated.review || {};
    const rounds = Array.isArray(review.rounds) ? review.rounds.length : (review.writer_revisions ?? 0) + 1;
    const found = Array.isArray(review.rounds) ? review.rounds.reduce((n, r) => n + (r.issues || []).length + (r.blockers || []).length, 0) : null;
    const open = (review.unresolved || []).length;
    const reviewText = review.status || review.rounds
      ? `${rounds} review round${rounds === 1 ? '' : 's'}.` + (found !== null ? ` ${found} issue${found === 1 ? '' : 's'} found, ${open} left open.` : open ? ` ${open} issue${open === 1 ? '' : 's'} left open.` : '')
      : '';
    return { summary: generated.summary || 'Wrote new code and reviewed it before running.', rows: keep([
      row('Existing code', code.repository_search ? 'Searched GitHub first. No suitable repository was found.' : ''),
      row('Files', (generated.files || []).join(', ')),
      row('Review', reviewText),
      row('Fixed in review', review.changes || []),
      row('Still open', review.unresolved || []),
      row('Needs', (generated.artifact?.dependencies || []).join(', ')),
    ]) };
  }

  if (stepId === 'data') {
    const card = validation.dataset;
    if (!card) {
      return { summary: code?.mode === 'generated_codebase' ? 'No dataset was prepared.' : 'Nothing to prepare, because no code was generated.',
        rows: [], note: ['dataset', 'artifact'].includes(validation.stage) ? validation.message || '' : '' };
    }
    const type = { synthetic: 'Generated (synthetic)', substitute_dataset: 'Substitute real dataset',
      paper_dataset_subset: "Sample of the paper's dataset", none: 'None needed' }[card.mode] || titleCase(card.mode);
    const summary = card.mode === 'none' ? 'The program makes its own data, so nothing was prepared.'
      : card.mode === 'synthetic' ? 'Generated a small dataset that fits what the code reads.'
      : 'Prepared a small real dataset that fits what the code reads.';
    const files = card.files || [];
    return { summary, rows: keep([
      row('Type', type),
      row('Source', card.repo_id || ''),
      row('Files', files.map((f) => `${f.path}${typeof f.rows === 'number' ? `, ${f.rows} rows` : ''}`)),
      row('Columns', (files[0]?.columns || []).join(', ')),
      row('Why this data', (card.notes || [])[0]),
    ]), note: DATA_STEP_NOTE[card.mode] || '' };
  }

  if (stepId === 'run') {
    const execution = attempts[0]?.execution;
    if (!execution) {
      return { summary: code?.mode === 'existing_repository' ? 'Existing repositories are not run here.' : 'The code was not run.',
        rows: [], note: validation.stage === 'execution' ? validation.message || '' : '' };
    }
    return { summary: RUN_SUMMARY[execution.status] || `Run finished: ${titleCase(execution.status)}.`,
      rows: runRows(execution), code: tailOf(execution) };
  }

  if (stepId === 'evaluate') {
    if (!attempts[0]) return { summary: 'There were no results to check.', rows: [] };
    return evaluationDetail(attempts[0], mode);
  }

  if (stepId === 'fix') {
    const second = attempts[1];
    if (!second) {
      return { summary: 'The automatic fix could not be completed.', rows: keep([row('New code version', validation.revised_run_id)]),
        note: validation.message || '' };
    }
    const check = evaluationDetail(second, mode);
    return { summary: 'The first result did not pass, so the code was fixed once and run again. ' + check.summary,
      rows: [...runRows(second.execution).filter((r) => r.k !== 'Command'), ...check.rows], code: tailOf(second.execution), note: check.note };
  }
  return null;
}

// ---------- small formatters used by the screens ----------

export function clock(ms) {
  const total = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
}

export function duration(ms) {
  const total = Math.max(0, Math.round(ms / 1000));
  const minutes = Math.floor(total / 60);
  return minutes ? `${minutes} min ${total % 60} s` : `${total} s`;
}

export function isValidResult(result) {
  return Boolean(result) && typeof result === 'object' && Array.isArray(result.papers) && Array.isArray(result.purpose_matches);
}
