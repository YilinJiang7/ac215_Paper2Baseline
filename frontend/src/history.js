// Recent baselines, kept in this browser's localStorage. Nothing is sent to or
// stored on the backend: the Download button of an old entry still uses
// GET /generated/{run_id}/download, which works while the server has the files.

import { isValidResult } from './pipeline.js';

export const HISTORY_KEY = 'p2b.history.v1';
export const MAX_ENTRIES = 5;

function browserStorage() {
  try { return window.localStorage; } catch { return null; }
}

const isEntry = (entry) => Boolean(entry) && typeof entry.id === 'string' && typeof entry.savedAt === 'number'
  && typeof entry.goal === 'string' && Array.isArray(entry.fileNames) && isValidResult(entry.result);

/** Newest first. Returns [] when storage is unavailable or holds something unreadable. */
export function loadHistory(storage = browserStorage()) {
  try {
    const list = JSON.parse(storage?.getItem(HISTORY_KEY) || '[]');
    return Array.isArray(list) ? list.filter(isEntry).slice(0, MAX_ENTRIES) : [];
  } catch {
    return [];
  }
}

// Write the list; if the browser's quota is exceeded, drop the oldest entries until it fits.
function persist(list, storage) {
  let kept = list;
  while (storage) {
    try {
      storage.setItem(HISTORY_KEY, JSON.stringify(kept));
      return kept;
    } catch {
      if (kept.length <= 1) { try { storage.removeItem(HISTORY_KEY); } catch { /* ignore */ } return []; }
      kept = kept.slice(0, -1);
    }
  }
  return kept; // no storage: keep the list for this page visit only
}

export function makeEntry({ goal, fileNames, totalMs, result, now = Date.now() }) {
  return { id: String(now), savedAt: now, goal, fileNames, totalMs, result };
}

/** Add a finished run at the top and keep the newest MAX_ENTRIES. Returns the list as stored. */
export function addEntry(entry, storage = browserStorage()) {
  const rest = loadHistory(storage).filter((item) => item.id !== entry.id);
  return persist([entry, ...rest].slice(0, MAX_ENTRIES), storage);
}

export function removeEntry(id, storage = browserStorage()) {
  return persist(loadHistory(storage).filter((item) => item.id !== id), storage);
}

export function formatWhen(time) {
  return new Date(time).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}
