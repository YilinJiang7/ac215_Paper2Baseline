import { describe, expect, it } from 'vitest';
import {
  applyEvent, clock, duration, initialProgress, isValidResult, liveDetails, markFailed,
  statesFromResult, stepDetails, summarize,
} from './pipeline.js';

const progress = (stage, state, message = '') => ({ type: 'progress', stage, state, message });
const play = (events) => events.reduce(applyEvent, initialProgress());

const attempt = (verdict = 'ok', status = 'succeeded') => ({
  outcome: status !== 'succeeded' ? status : verdict === 'ok' ? 'succeeded' : verdict,
  execution: {
    run_id: 'run1', execution_id: 'exec1', status, metrics_raw: { accuracy: 0.81 },
    spec: { command: ['python', 'main.py'] },
    phases: [{ name: 'run', exit_code: status === 'succeeded' ? 0 : 1, duration_s: 1.2, tails: { stdout: 'training finished', stderr: 'Traceback' } }],
  },
  evaluation_report: {
    verdict, reason: 'Checked against the majority baseline.', comparability: 'not_comparable',
    needs_repair: verdict !== 'ok', suggestions: verdict === 'ok' ? [] : ['Inspect the update step'],
    metrics: { accuracy: 0.81 }, baseline: { majority_accuracy: 0.506 },
  },
});

const generated = (validation) => ({
  papers: [{ paper_id: 'p1', title: 'A paper', source_filename: 'a.pdf' }],
  purpose_matches: [{ paper_id: 'p1', title: 'A paper', decision: 'relevant', reason: 'Matches.', selected_resources: ['method'] }],
  selected_paper_ids: ['p1'],
  code_result: {
    mode: 'generated_codebase',
    generated: { run_id: 'run1', files: ['main.py', 'README.md'], summary: 'A baseline.', review: { status: 'reviewed', writer_revisions: 1, changes: ['Fixed init.'], unresolved: [] } },
    ...(validation ? { validation } : {}),
  },
});
const dataset = { run_id: 'run1', dataset_id: 'd1', mode: 'synthetic', files: [{ path: 'test.csv', rows: 500, columns: ['x1', 'label'] }] };

describe('progress events', () => {
  it('walks the six steps in order and keeps sub-stages inside their step', () => {
    const state = play([
      progress('papers', 'running', 'Reading paper 1/1'), progress('papers', 'done'),
      progress('matching', 'running'), progress('matching', 'done'),
      progress('code', 'running'), progress('search', 'running'), progress('search', 'done'),
      progress('writer', 'running', 'Generating the initial codebase'), progress('writer', 'done', 'Initial code drafted'),
      progress('reviewer', 'running', 'Reviewing code (round 1)'),
    ]);
    expect(state.states).toMatchObject({ read: 'done', relevance: 'done', code: 'running', data: 'pending' });
    expect(state.current).toBe('code');
    expect(state.live).toBe('Reviewing code (round 1)');
    expect(state.hasFix).toBe(false);
  });

  it('closes the code step only on the code stage, then moves through validation', () => {
    const state = play([
      progress('code', 'running'), progress('reviewer', 'done'), progress('code', 'done'),
      progress('validation', 'running', 'Validating generated code'),
      progress('dataset', 'running'), progress('dataset', 'done'),
      progress('execution', 'running'), progress('execution', 'done'),
      progress('evaluation', 'running', 'Evaluating actual metrics'),
    ]);
    expect(state.states).toMatchObject({ code: 'done', data: 'done', run: 'done', evaluate: 'running', fix: 'pending' });
  });

  it('adds the fix step only when a repair starts', () => {
    const state = play([progress('evaluation', 'running'), progress('evaluation', 'done'), progress('repair', 'running', 'Repairing code')]);
    expect(state.hasFix).toBe(true);
    expect(state.states.fix).toBe('running');
    expect(play([...[progress('repair', 'running'), progress('repair', 'done'), progress('reexecution', 'running'),
      progress('reexecution', 'done'), progress('reevaluation', 'running'), progress('reevaluation', 'done')]]).states.fix).toBe('done');
  });

  it('marks skipped steps for a repository recommendation and for no relevant paper', () => {
    expect(play([progress('code', 'done'), progress('validation', 'skipped', 'Repository recommendation only')]).states)
      .toMatchObject({ code: 'done', data: 'skipped', run: 'skipped', evaluate: 'skipped' });
    expect(play([progress('code', 'skipped'), progress('validation', 'skipped')]).states)
      .toMatchObject({ code: 'skipped', data: 'skipped', run: 'skipped', evaluate: 'skipped' });
  });

  it('shows model format retries as live text without moving the step', () => {
    const state = play([progress('matching', 'running'), progress('model_response', 'running', 'Model response format was invalid; retrying (2/3)')]);
    expect(state.states.relevance).toBe('running');
    expect(state.live).toContain('retrying');
  });

  it('ignores heartbeats and unknown stages', () => {
    const start = initialProgress();
    expect(applyEvent(start, { type: 'heartbeat' })).toBe(start);
    expect(applyEvent(start, progress('something_new', 'running'))).toBe(start);
  });

  it('marks the step in flight when the run fails', () => {
    const failed = markFailed(play([progress('papers', 'running')]));
    expect(failed.states.read).toBe('error');
    expect(markFailed(initialProgress()).states.read).toBe('error');
    const validationError = markFailed(play([progress('dataset', 'error', 'Validation stopped at dataset: boom')]));
    expect(validationError.states.data).toBe('error');
    expect(validationError.states.read).toBe('pending');
  });
});

describe('details while the run is still going', () => {
  const at = (events) => events.reduce((state, [event, time]) => applyEvent(state, event, time), initialProgress());

  it('shows what the backend said about a finished step and how long it took', () => {
    const state = at([
      [progress('papers', 'running', 'Reading paper 1/1: a.pdf'), 1000], [progress('papers', 'done', 'Processed 1 paper(s)'), 22000],
      [progress('matching', 'running', 'Matching methods to your experiment'), 22000],
    ]);
    expect(liveDetails('read', state)).toEqual({
      summary: 'Finished in 21 s.',
      rows: [{ k: 'What happened', v: ['Reading paper 1/1: a.pdf', 'Processed 1 paper(s)'] }],
      note: 'The full details appear here when the run finishes.',
    });
  });

  it('keeps writer, reviewer and model retry messages under the code step', () => {
    const state = at([
      [progress('code', 'running', 'Finding or generating a reviewed implementation'), 0],
      [progress('writer', 'running', 'Generating the initial codebase'), 10], [progress('writer', 'done', 'Initial code drafted'), 20],
      [progress('model_response', 'running', 'Model response format was invalid; retrying (2/3)'), 30],
      [progress('reviewer', 'running', 'Reviewing code (round 1)'), 40], [progress('code', 'done', 'Code selection or generation completed'), 90000],
    ]);
    const detail = liveDetails('code', state);
    expect(detail.summary).toBe('Finished in 1 min 30 s.');
    expect(detail.rows[0].v).toHaveLength(6);
    expect(detail.rows[0].v).toContain('Model response format was invalid; retrying (2/3)');
  });

  it('explains skipped and failed steps, without promising more after a stopped run', () => {
    const skipped = at([[progress('validation', 'skipped', 'Repository recommendation only'), 5]]);
    expect(liveDetails('run', skipped)).toMatchObject({ summary: 'This step was skipped.', rows: [{ k: 'What happened', v: ['Repository recommendation only'] }] });
    const failed = markFailed(at([[progress('papers', 'running', 'Reading paper 1/1: a.pdf'), 0]]));
    expect(liveDetails('read', failed, { stopped: true })).toMatchObject({ summary: 'This step stopped with an error.', note: '' });
  });
});

describe('long text', () => {
  it('is shown in full, never cut with an ellipsis', () => {
    const reason = 'Because '.repeat(120).trim();
    const result = { papers: [{ paper_id: 'p1', title: 'T', description: reason }], purpose_matches: [{ paper_id: 'p1', decision: 'relevant', reason }], selected_paper_ids: ['p1'], code_result: null };
    expect(stepDetails('relevance', result).note).toBe(reason);
    expect(stepDetails('read', result).note).toBe(reason);
  });
});

describe('finished screen', () => {
  it('says ready only when the run succeeded and the result check passed', () => {
    const result = generated({ status: 'succeeded', dataset, attempts: [attempt('ok')] });
    expect(summarize(result)).toMatchObject({ kind: 'ready', tone: 'good', runId: 'run1', fileCount: 2, status: 'Ran successfully in a sandbox' });
    expect(summarize(result).note).toContain('not a reproduction');
    expect(statesFromResult(result)).toEqual({ hasFix: false,
      states: { read: 'done', relevance: 'done', code: 'done', data: 'done', run: 'done', evaluate: 'done', fix: 'pending' } });
  });

  it('keeps a suspicious run as a warning, also after a repair', () => {
    const result = generated({ status: 'suspicious', dataset, attempts: [attempt('suspicious'), attempt('suspicious')], revised_run_id: 'run2' });
    const summary = summarize(result);
    expect(summary.kind).toBe('attention');
    expect(summary.tone).toBe('warn');
    expect(summary.status).toContain('after one automatic fix');
    expect(statesFromResult(result)).toMatchObject({ hasFix: true, states: { evaluate: 'warn', fix: 'warn' } });
  });

  it('reports a repaired run that passes as ready after one fix', () => {
    const result = generated({ status: 'succeeded', dataset, attempts: [attempt('suspicious'), attempt('ok')], revised_run_id: 'run2' });
    expect(summarize(result)).toMatchObject({ kind: 'ready', status: 'Ran successfully after one automatic fix' });
    expect(statesFromResult(result).states).toMatchObject({ evaluate: 'warn', fix: 'done' });
  });

  it('does not treat a missing evaluation as a pass', () => {
    const record = attempt('ok');
    delete record.evaluation_report;
    record.evaluation_error = 'Model request timed out';
    const result = generated({ status: 'succeeded', dataset, attempts: [record] });
    expect(summarize(result)).toMatchObject({ kind: 'attention', tone: 'warn' });
    expect(statesFromResult(result).states.evaluate).toBe('warn');
    expect(stepDetails('evaluate', result)).toMatchObject({ summary: 'The result check could not finish.', note: 'Model request timed out' });
  });

  it('reports a failed execution as failed and shows the error tail', () => {
    const result = generated({ status: 'failed', dataset, attempts: [attempt('failed', 'failed')] });
    expect(summarize(result)).toMatchObject({ kind: 'failed', tone: 'bad', status: 'The code stopped with an error' });
    expect(statesFromResult(result).states.run).toBe('warn');
    expect(stepDetails('run', result).code).toContain('Traceback');
  });

  it('keeps the first execution when the repair itself fails', () => {
    const result = generated({ status: 'error', stage: 'writer_repair', message: 'Writer failed', dataset, attempts: [attempt('suspicious')] });
    expect(summarize(result)).toMatchObject({ kind: 'failed', status: 'The check stopped during the automatic fix', note: 'Writer failed' });
    expect(statesFromResult(result)).toMatchObject({ hasFix: true, states: { run: 'done', evaluate: 'warn', fix: 'error' } });
    expect(stepDetails('fix', result).summary).toBe('The automatic fix could not be completed.');
  });

  it('handles a dataset failure before any attempt', () => {
    const result = generated({ status: 'error', stage: 'dataset', message: 'Dataset Agent unreachable', attempts: [] });
    expect(statesFromResult(result).states).toMatchObject({ data: 'error', run: 'skipped', evaluate: 'skipped' });
    expect(stepDetails('data', result).note).toBe('Dataset Agent unreachable');
  });

  it('says generated code is unverified when no validation came back', () => {
    expect(summarize(generated(null))).toMatchObject({ kind: 'unverified', tone: 'warn', runId: 'run1' });
  });

  it('never presents a recommended repository as executed', () => {
    const result = { papers: [], purpose_matches: [], selected_paper_ids: ['p1'], code_result: { mode: 'existing_repository',
      repository_search: { suitable: true, repositories: [
        { html_url: 'https://github.com/a/low', confidence: 0.3, reason: 'Baseline only.' },
        { html_url: 'https://github.com/ermongroup/ddim', confidence: 0.98, reason: 'Official implementation.' }] } } };
    const summary = summarize(result);
    expect(summary.kind).toBe('repository');
    expect(summary.runId).toBeUndefined();
    expect(summary.status).toContain('Not run');
    expect(summary.repos.map((r) => r.html_url)).toEqual(['https://github.com/ermongroup/ddim']);
    expect(statesFromResult(result).states).toMatchObject({ code: 'done', data: 'skipped', run: 'skipped', evaluate: 'skipped' });
    expect(stepDetails('code', result).links[0]).toMatchObject({ label: 'github.com/ermongroup/ddim' });
  });

  it('explains when no paper matched the goal', () => {
    const result = { papers: [{ paper_id: 'p1' }], purpose_matches: [{ paper_id: 'p1', decision: 'not_relevant', reason: 'Different task.' }], selected_paper_ids: [], code_result: null };
    expect(summarize(result)).toMatchObject({ kind: 'no_match', note: 'Different task.' });
    expect(statesFromResult(result).states.code).toBe('skipped');
    expect(stepDetails('relevance', result).summary).toBe('This paper does not match your goal.');
  });
});

describe('step details', () => {
  const result = generated({ status: 'succeeded', dataset, attempts: [attempt('ok')] });

  it('summarizes the review and the dataset', () => {
    const code = stepDetails('code', result);
    expect(code.rows.find((r) => r.k === 'Files').v).toBe('main.py, README.md');
    expect(code.rows.find((r) => r.k === 'Fixed in review').v).toEqual(['Fixed init.']);
    const data = stepDetails('data', result);
    expect(data.rows.find((r) => r.k === 'Files').v).toEqual(['test.csv, 500 rows']);
    expect(data.note).toContain('cannot be compared');
  });

  it('shows the run and the verdict with the baseline', () => {
    const run = stepDetails('run', result);
    expect(run.rows).toEqual([{ k: 'Command', v: 'python main.py' }, { k: 'Result', v: 'Finished, exit code 0' }, { k: 'Time', v: 'Run 1.2 s' }]);
    expect(run.code).toBe('training finished');
    const check = stepDetails('evaluate', result);
    expect(check.rows.find((r) => r.k === 'Verdict').v).toBe('OK');
    expect(check.rows.find((r) => r.k === 'Majority baseline').v).toBe('0.506');
    expect(check.rows.find((r) => r.k === 'Against the paper').v).toBe('Not comparable (generated data)');
  });
});

describe('helpers', () => {
  it('formats time', () => {
    expect(clock(222000)).toBe('3:42');
    expect(duration(373000)).toBe('6 min 13 s');
    expect(duration(42000)).toBe('42 s');
  });
  it('validates the result shape', () => {
    expect(isValidResult({ papers: [], purpose_matches: [] })).toBe(true);
    expect(isValidResult({ papers: [] })).toBe(false);
    expect(isValidResult(null)).toBe(false);
  });
});
