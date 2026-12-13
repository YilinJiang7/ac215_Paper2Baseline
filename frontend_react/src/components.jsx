import { useEffect, useRef } from 'react';
import { STEPS, FIX_STEP } from './pipeline.js';

export function Icon({ d, size = 24, width = 2, className }) {
  return (
    <svg className={className} aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth={width} strokeLinecap="round" strokeLinejoin="round">
      <path d={d} />
    </svg>
  );
}

export const PATHS = {
  check: 'M5 12.5l4.5 4.5L19 7.5',
  close: 'M6 6l12 12M18 6L6 18',
  plus: 'M12 5v14M5 12h14',
  file: 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5',
  download: 'M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19h14',
  warn: 'M12 7v6M12 16.5v.5',
  minus: 'M7 12h10',
  external: 'M14 5h5v5M19 5l-8 8M11 7H6a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1v-5',
};

export function Logo() {
  return (
    <div className="logo">
      <svg aria-hidden="true" width="34" height="34" viewBox="0 0 34 34" fill="none">
        <rect width="34" height="34" rx="11" fill="var(--accent)" />
        <path d="M11.5 9h7.5l4 4v12h-11.5z" stroke="#fff" strokeWidth="1.9" strokeLinejoin="round" />
        <path d="M15.4 16.2l4.2 2.6-4.2 2.6z" fill="#fff" />
      </svg>
      <span>Paper2Baseline</span>
    </div>
  );
}

function nodeIcon(step, state) {
  if (state === 'done') return PATHS.check;
  if (state === 'warn') return PATHS.warn;
  if (state === 'error') return PATHS.close;
  if (state === 'skipped') return PATHS.minus;
  return step.icon;
}

const STATE_LABEL = { done: 'done', running: 'in progress', warn: 'needs a look', error: 'stopped', skipped: 'skipped', pending: 'not started' };

/**
 * The horizontal pipeline. A step can be opened once it has finished and
 * there is a result to read details from (canOpen).
 */
export function Track({ steps, states, openId, onOpen, canOpen }) {
  return (
    <div className="track-scroll">
      <ol className="track" style={{ '--n': steps.length }}>
        {steps.map((step) => {
          const state = states[step.id] || 'pending';
          const openable = canOpen && state !== 'pending' && state !== 'running';
          return (
            <li key={step.id} className={`track-item is-${state}`}>
              <button type="button" className="track-button" disabled={!openable}
                aria-expanded={openable ? openId === step.id : undefined}
                onClick={() => onOpen(openId === step.id ? null : step.id)}>
                <span className={`node${openId === step.id ? ' is-open' : ''}`}>
                  <Icon d={nodeIcon(step, state)} size={28} width={state === 'warn' ? 2.6 : 2} />
                </span>
                <span className="track-name">{step.name}</span>
                <span className="sr-only">, {STATE_LABEL[state]}</span>
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function Value({ v }) {
  if (Array.isArray(v)) {
    return v.length === 1 ? <>{v[0]}</> : <ul className="detail-list">{v.map((item, i) => <li key={i}>{item}</li>)}</ul>;
  }
  return <>{String(v)}</>;
}

export function DetailPanel({ step, index, count, detail, onClose }) {
  useEffect(() => {
    const onKey = (event) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  // Bring the panel into view when it opens or switches to another step.
  const panel = useRef(null);
  useEffect(() => { panel.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' }); }, [step.id]);

  const hasRows = detail.rows && detail.rows.length > 0;
  return (
    <section ref={panel} className="detail" aria-label={`${step.name} details`}>
      <span className="detail-notch" aria-hidden="true" style={{ left: `${((index + 0.5) / count) * 100}%` }} />
      <div className="detail-head">
        <div>
          <p className="detail-step">Step {index + 1} of {count}</p>
          <h2>{step.name}</h2>
        </div>
        <button type="button" className="icon-button" aria-label="Close details" onClick={onClose}>
          <Icon d={PATHS.close} size={18} width={2.4} />
        </button>
      </div>
      <div className={`detail-body${hasRows ? '' : ' is-single'}`}>
        <div className="detail-main">
          <p className="detail-summary">{detail.summary}</p>
          {detail.links && detail.links.length > 0 && (
            <ul className="detail-links">
              {detail.links.map((link) => (
                <li key={link.href}>
                  <a href={link.href} target="_blank" rel="noreferrer">{link.label}<Icon d={PATHS.external} size={16} /></a>
                  {link.sub && <span>{link.sub}</span>}
                </li>
              ))}
            </ul>
          )}
          {detail.code && <pre className="detail-code">{detail.code}</pre>}
          {detail.note && <p className="detail-note">{detail.note}</p>}
        </div>
        {hasRows && (
          <dl className="detail-rows">
            {detail.rows.map((r) => (
              <div key={r.k}>
                <dt>{r.k}</dt>
                <dd><Value v={r.v} /></dd>
              </div>
            ))}
          </dl>
        )}
      </div>
    </section>
  );
}

function Dialog({ title, onClose, children }) {
  useEffect(() => {
    const onKey = (event) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="overlay">
      <button type="button" className="scrim" aria-label="Close" onClick={onClose} />
      <div className="dialog" role="dialog" aria-modal="true" aria-labelledby="dialog-title">
        <div className="dialog-head">
          <h2 id="dialog-title">{title}</h2>
          <button type="button" className="icon-button" aria-label="Close" onClick={onClose} autoFocus>
            <Icon d={PATHS.close} size={18} width={2.4} />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

/** The goal and papers of the current run, so they can be checked at any time. */
export function GoalDialog({ goal, fileNames, onClose }) {
  return (
    <Dialog title="Your goal" onClose={onClose}>
      <p className="goal-text">{goal}</p>
      <ul className="chips" aria-label="Papers">
        {fileNames.map((name) => (
          <li key={name} className="chip is-static"><Icon d={PATHS.file} size={20} /><span>{name}</span></li>
        ))}
      </ul>
    </Dialog>
  );
}

export function AboutDialog({ onClose }) {
  return (
    <Dialog title="How Paper2Baseline works" onClose={onClose}>
        <p className="dialog-lead">Most paper code does not run on the first try. Paper2Baseline hands you a baseline that already has.</p>
        <ol className="about-steps">
          {STEPS.map((step) => (
            <li key={step.id}>
              <span className="about-icon"><Icon d={step.icon} size={22} /></span>
              <span><strong>{step.name}</strong><span>{step.about}</span></span>
            </li>
          ))}
        </ol>
        <p className="dialog-foot">A full run takes about 6 minutes. {FIX_STEP.name} appears only when the first result does not pass.</p>
    </Dialog>
  );
}
