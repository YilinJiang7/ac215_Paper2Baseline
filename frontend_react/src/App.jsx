import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { PipelineError, downloadUrl, streamPipeline } from './api.js';
import { AboutDialog, DetailPanel, GoalDialog, Icon, Logo, PATHS, Track } from './components.jsx';
import {
  STEPS, applyEvent, clock, duration, initialProgress, isValidResult, liveDetails, markFailed,
  statesFromResult, stepDetails, summarize, visibleSteps,
} from './pipeline.js';

const isPdf = (file) => file.type === 'application/pdf' || /\.pdf$/i.test(file.name);
const fileKey = (file) => `${file.name}:${file.size}`;

export default function App() {
  const [screen, setScreen] = useState('input'); // input | running | done | error
  const [goal, setGoal] = useState('');
  const [files, setFiles] = useState([]);
  const [fileError, setFileError] = useState('');
  const [dragging, setDragging] = useState(false);
  const [progress, setProgress] = useState(initialProgress);
  const [legacy, setLegacy] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [openId, setOpenId] = useState(null);
  const [about, setAbout] = useState(false);
  const [goalOpen, setGoalOpen] = useState(false);
  const [startedAt, setStartedAt] = useState(0);
  const [now, setNow] = useState(0);
  const [totalMs, setTotalMs] = useState(0);
  const picker = useRef(null);
  const abort = useRef(null);

  const running = screen === 'running';
  const ready = goal.trim().length > 0 && files.length > 0;

  // Tick the elapsed clock, and warn before a refresh throws the run away.
  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    const warn = (event) => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => { clearInterval(timer); window.removeEventListener('beforeunload', warn); };
  }, [running]);

  useEffect(() => () => abort.current?.abort(), []);

  const addFiles = useCallback((list) => {
    const incoming = Array.from(list || []);
    const pdfs = incoming.filter(isPdf);
    setFileError(pdfs.length < incoming.length ? 'Only PDF files can be added.' : '');
    if (pdfs.length) {
      setFiles((current) => {
        const seen = new Set(current.map(fileKey));
        return [...current, ...pdfs.filter((file) => !seen.has(fileKey(file)))];
      });
    }
  }, []);

  const start = useCallback(async () => {
    if (!ready) return;
    const controller = new AbortController();
    abort.current = controller;
    const began = Date.now();
    let current = initialProgress();
    setProgress(current); setLegacy(false); setResult(null); setError(''); setOpenId(null);
    setStartedAt(began); setNow(began); setScreen('running');
    try {
      for await (const event of streamPipeline({ goal: goal.trim(), files, signal: controller.signal })) {
        if (event.type === 'progress') { current = applyEvent(current, event); setProgress(current); }
        else if (event.type === 'legacy') setLegacy(true);
        else if (event.type === 'result') {
          if (!isValidResult(event.result)) throw new PipelineError('The server returned a result this page cannot read.');
          setResult(event.result); setTotalMs(Date.now() - began); setScreen('done');
        }
      }
    } catch (failure) {
      if (controller.signal.aborted) return;
      setError(failure instanceof PipelineError ? failure.message : 'Something unexpected went wrong in this page. Reload it and try again.');
      setProgress(markFailed(current)); setTotalMs(Date.now() - began); setScreen('error');
    }
  }, [goal, files, ready]);

  const backToInputs = () => { setScreen('input'); setOpenId(null); };
  const reset = () => { setGoal(''); setFiles([]); setFileError(''); setResult(null); setError(''); backToInputs(); };

  const final = useMemo(() => (result ? statesFromResult(result) : null), [result]);
  const summary = useMemo(() => (result ? summarize(result) : null), [result]);
  const states = screen === 'done' && final ? final.states : progress.states;
  const steps = visibleSteps(screen === 'done' && final ? final.hasFix : progress.hasFix);
  const currentStep = steps.find((step) => step.id === progress.current) || STEPS[0];
  const openIndex = steps.findIndex((step) => step.id === openId);
  // After a run the panel reads the final result; before that it shows the backend's messages so far.
  const detail = openIndex < 0 ? null
    : screen === 'done' ? stepDetails(openId, result)
    : liveDetails(openId, progress, { stopped: screen === 'error' });
  const paperLabel = files.length === 1 ? files[0].name : `${files.length} papers`;

  return (
    <div className="page">
      <header className="top">
        <Logo />
        <button type="button" className="btn pill" onClick={() => setAbout(true)}>How it works</button>
      </header>

      <main className="main">
        <div className="column">
          {screen === 'input' && (
            <section className="intro">
              <h1>Upload a paper. Get code that runs.</h1>
              <p className="lead">Tell us what you want to build. We write the code, run it and check it for you.</p>
              <form className={`composer${dragging ? ' is-dragging' : ''}`}
                onSubmit={(event) => { event.preventDefault(); start(); }}
                onDragOver={(event) => { event.preventDefault(); setDragging(true); }}
                onDragLeave={() => setDragging(false)}
                onDrop={(event) => { event.preventDefault(); setDragging(false); addFiles(event.dataTransfer.files); }}>
                <label className="sr-only" htmlFor="goal">What do you want to build?</label>
                <textarea id="goal" value={goal} onChange={(event) => setGoal(event.target.value)}
                  placeholder="What do you want to build from this paper?" />
                {files.length > 0 && (
                  <ul className="chips" aria-label="Papers">
                    {files.map((file) => (
                      <li key={fileKey(file)} className="chip">
                        <Icon d={PATHS.file} size={20} />
                        <span>{file.name}</span>
                        <button type="button" aria-label={`Remove ${file.name}`}
                          onClick={() => setFiles((list) => list.filter((item) => item !== file))}>
                          <Icon d={PATHS.close} size={16} width={2.4} />
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
                <div className="composer-row">
                  <div className="composer-left">
                    <input ref={picker} className="sr-only" id="papers" type="file" accept="application/pdf,.pdf" multiple
                      tabIndex={-1} aria-label="Paper PDF files"
                      onChange={(event) => { addFiles(event.target.files); event.target.value = ''; }} />
                    <button type="button" className="btn soft" onClick={() => picker.current?.click()}>
                      <Icon d={PATHS.plus} size={20} />
                      {files.length ? 'Add another PDF' : 'Add paper PDF'}
                    </button>
                  </div>
                  <button type="submit" className="btn primary" disabled={!ready}>Build baseline</button>
                </div>
                {fileError && <p className="field-error" role="alert">{fileError}</p>}
              </form>
              <p className="preview-caption">Six steps, about 6 minutes:</p>
            </section>
          )}

          {running && (
            <section className="heading">
              <h1>Building your baseline</h1>
              <div className="meta">
                <span className="clock" aria-label="Elapsed time">{clock(now - startedAt)} elapsed</span>
                <span>{paperLabel}</span>
                <button type="button" className="btn pill small" onClick={() => setGoalOpen(true)}>View your goal</button>
              </div>
            </section>
          )}

          {screen === 'done' && summary && (
            <section className="heading result">
              <h1>{summary.title}</h1>
              <p className={`status tone-${summary.tone}`}>
                <span className="status-icon" aria-hidden="true">
                  <Icon size={15} width={3}
                    d={summary.tone === 'good' ? PATHS.check : summary.tone === 'bad' ? PATHS.close : summary.tone === 'warn' ? PATHS.warn : PATHS.minus} />
                </span>
                <strong>{summary.status}</strong>
                <span className="status-time">in {duration(totalMs)}</span>
              </p>
              <div className="actions">
                {summary.runId && (
                  <a className="btn primary big" href={downloadUrl(summary.runId)} download>
                    <Icon d={PATHS.download} size={24} width={2.2} />
                    <span>Download code</span>
                    {summary.fileCount > 0 && <small>ZIP, {summary.fileCount} files</small>}
                  </a>
                )}
                {summary.kind === 'repository' && summary.repos[0] && (
                  <a className="btn primary big" href={summary.repos[0].html_url} target="_blank" rel="noreferrer">
                    <Icon d={PATHS.external} size={24} width={2.2} />
                    <span>Open repository</span>
                  </a>
                )}
                {summary.kind === 'no_match' && (
                  <button type="button" className="btn primary big" onClick={backToInputs}>Change your goal</button>
                )}
                <button type="button" className="btn outline big" onClick={reset}>Start a new baseline</button>
              </div>
              {summary.note && <p className="note">{summary.note}</p>}
            </section>
          )}

          {screen === 'error' && (
            <section className="heading result">
              <h1>The run stopped</h1>
              <p className="status tone-bad">
                <span className="status-icon" aria-hidden="true"><Icon d={PATHS.close} size={15} width={3} /></span>
                <strong>Stopped at: {currentStep.name}</strong>
                <span className="status-time">after {duration(totalMs)}</span>
              </p>
              <p className="error-box" role="alert">{error}</p>
              <div className="actions">
                <button type="button" className="btn primary big" onClick={backToInputs}>Back to your inputs</button>
                <button type="button" className="btn outline big" onClick={reset}>Start a new baseline</button>
              </div>
              <p className="note">Your goal and papers are kept. Nothing is retried automatically, so a second run never starts by accident.</p>
            </section>
          )}

          <Track steps={steps} states={screen === 'input' ? {} : states} openId={openId}
            onOpen={setOpenId} canOpen={screen !== 'input'} />

          {running && (
            <section className="live" aria-live="polite">
              <span className="spinner" aria-hidden="true" />
              <div>
                <strong>{legacy ? 'Working on your baseline' : currentStep.name}</strong>
                <span>{legacy ? 'This server reports no live steps. The result appears when the run ends.' : progress.live || 'Starting'}</span>
              </div>
            </section>
          )}

          {detail && (
            <DetailPanel step={steps[openIndex]} index={openIndex} count={steps.length} detail={detail} onClose={() => setOpenId(null)} />
          )}

          {running && !detail && <p className="hint">Keep this tab open. Click a finished step to see what it did.</p>}
          {screen === 'done' && !detail && <p className="hint">Click any step to see what happened.</p>}
        </div>
      </main>

      {about && <AboutDialog onClose={() => setAbout(false)} />}
      {goalOpen && <GoalDialog goal={goal.trim()} fileNames={files.map((file) => file.name)} onClose={() => setGoalOpen(false)} />}
    </div>
  );
}
