import { describe, expect, it } from 'vitest';
import { HISTORY_KEY, MAX_ENTRIES, addEntry, loadHistory, makeEntry, removeEntry } from './history.js';

function fakeStorage({ limit = Infinity } = {}) {
  const data = new Map();
  return {
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => { if (value.length > limit) throw new Error('QuotaExceededError'); data.set(key, value); },
    removeItem: (key) => data.delete(key),
  };
}

const result = (pad = '') => ({ papers: [{ paper_id: 'p1', pad }], purpose_matches: [], code_result: null });
const entry = (n, pad) => makeEntry({ goal: `goal ${n}`, fileNames: [`paper${n}.pdf`], totalMs: 1000 * n, result: result(pad), now: n });

describe('recent baselines', () => {
  it('starts empty and survives unreadable or missing storage', () => {
    expect(loadHistory(fakeStorage())).toEqual([]);
    const broken = fakeStorage(); broken.setItem(HISTORY_KEY, '{not json');
    expect(loadHistory(broken)).toEqual([]);
    expect(loadHistory(null)).toEqual([]);
    expect(addEntry(entry(1), null).map((e) => e.id)).toEqual(['1']);
  });

  it('keeps the newest first and at most five', () => {
    const storage = fakeStorage();
    for (let n = 1; n <= 7; n += 1) addEntry(entry(n), storage);
    const list = loadHistory(storage);
    expect(list).toHaveLength(MAX_ENTRIES);
    expect(list.map((e) => e.goal)).toEqual(['goal 7', 'goal 6', 'goal 5', 'goal 4', 'goal 3']);
    expect(list[0]).toMatchObject({ fileNames: ['paper7.pdf'], totalMs: 7000, savedAt: 7 });
  });

  it('removes one entry and leaves the rest', () => {
    const storage = fakeStorage();
    addEntry(entry(1), storage); addEntry(entry(2), storage);
    expect(removeEntry('2', storage).map((e) => e.id)).toEqual(['1']);
    expect(loadHistory(storage).map((e) => e.id)).toEqual(['1']);
  });

  it('drops the oldest entries when the browser quota is too small', () => {
    const one = JSON.stringify([entry(1, 'x'.repeat(500))]).length;
    const storage = fakeStorage({ limit: one * 2 + 10 });
    addEntry(entry(1, 'x'.repeat(500)), storage); addEntry(entry(2, 'x'.repeat(500)), storage);
    const stored = addEntry(entry(3, 'x'.repeat(500)), storage);
    expect(stored.map((e) => e.id)).toEqual(['3', '2']);
    expect(loadHistory(storage).map((e) => e.id)).toEqual(['3', '2']);
  });

  it('ignores stored items that are not valid entries', () => {
    const storage = fakeStorage();
    storage.setItem(HISTORY_KEY, JSON.stringify([{ id: 'x' }, entry(4)]));
    expect(loadHistory(storage).map((e) => e.id)).toEqual(['4']);
  });
});
