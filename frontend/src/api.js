// Talks to the Paper2Baseline backend through the /api prefix.
// In Docker, nginx forwards /api/* to the backend; in `npm run dev`, Vite does.

export const API_BASE = '/api';

export class PipelineError extends Error {}

export const downloadUrl = (runId) => `${API_BASE}/generated/${encodeURIComponent(runId)}/download`;

function buildForm(goal, files) {
  const form = new FormData();
  form.append('purpose', goal);
  for (const file of files) form.append('files', file, file.name);
  return form;
}

async function httpError(response) {
  let detail = '';
  try {
    const text = await response.text();
    try { detail = JSON.parse(text).detail ?? text; } catch { detail = text; }
  } catch { /* no body */ }
  if (typeof detail !== 'string') detail = JSON.stringify(detail);
  return new PipelineError(detail.trim() || `The server answered with status ${response.status}.`);
}

async function request(fetchImpl, url, init) {
  try {
    return await fetchImpl(url, init);
  } catch (error) {
    if (error?.name === 'AbortError') throw error;
    throw new PipelineError('Could not reach the server. Check that the backend is running, then try again.');
  }
}

/**
 * Start one run and yield backend events as they arrive:
 *   {type:'progress', stage, state, message} | {type:'heartbeat'} | {type:'legacy'} | {type:'result', result}
 * Throws PipelineError on a server error or a dropped connection.
 * A started run is never retried here: a retry would start a second experiment.
 */
export async function* streamPipeline({ goal, files, signal, fetchImpl = fetch }) {
  const response = await request(fetchImpl, `${API_BASE}/pipeline/stream`, { method: 'POST', body: buildForm(goal, files), signal });

  // An older backend has no streaming route. Nothing has started yet, so one plain request is safe.
  if (response.status === 404 || response.status === 405) {
    yield { type: 'legacy' };
    const plain = await request(fetchImpl, `${API_BASE}/pipeline`, { method: 'POST', body: buildForm(goal, files), signal });
    if (!plain.ok) throw await httpError(plain);
    yield { type: 'result', result: await plain.json() };
    return;
  }
  if (!response.ok) throw await httpError(response);

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  const parse = (line) => {
    const event = JSON.parse(line);
    if (event.type === 'error') throw new PipelineError(event.message || 'The run failed.');
    if (!['progress', 'heartbeat', 'result'].includes(event.type)) throw new PipelineError('The server sent an unexpected progress message.');
    return event;
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      const lines = buffer.split('\n');
      buffer = done ? '' : lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = parse(line);
        yield event;
        if (event.type === 'result') return;
      }
      if (done) break;
    }
  } catch (error) {
    if (error instanceof PipelineError || error?.name === 'AbortError') throw error;
    throw new PipelineError('The connection was lost before a result arrived. The run may still be going on the server, so check the backend logs before you start another one.');
  }
  throw new PipelineError('The connection ended before a result arrived. The run may still be going on the server, so check the backend logs before you start another one.');
}
