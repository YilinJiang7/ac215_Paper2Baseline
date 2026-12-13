import { describe, expect, it } from 'vitest';
import { PipelineError, downloadUrl, streamPipeline } from './api.js';

const file = new File(['%PDF-1.4'], 'paper.pdf', { type: 'application/pdf' });

function ndjson(chunks, status = 200) {
  const encoder = new TextEncoder();
  const body = new ReadableStream({
    start(controller) { for (const chunk of chunks) controller.enqueue(encoder.encode(chunk)); controller.close(); },
  });
  return new Response(body, { status, headers: { 'Content-Type': 'application/x-ndjson' } });
}

async function collect(fetchImpl) {
  const events = [];
  for await (const event of streamPipeline({ goal: 'goal', files: [file], fetchImpl })) events.push(event);
  return events;
}

describe('streamPipeline', () => {
  it('reads progress, heartbeats and the result, even when a line is split across chunks', async () => {
    const calls = [];
    const fetchImpl = async (url, init) => {
      calls.push({ url, init });
      return ndjson(['{"type":"heartbeat"}\n{"type":"progress","stage":"papers",', '"state":"running","message":"Reading"}\n', '{"type":"result","result":{"papers":[]}}\n']);
    };
    const events = await collect(fetchImpl);
    expect(events.map((e) => e.type)).toEqual(['heartbeat', 'progress', 'result']);
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe('/api/pipeline/stream');
    expect(calls[0].init.body.get('purpose')).toBe('goal');
    expect(calls[0].init.body.getAll('files')[0].name).toBe('paper.pdf');
  });

  it('falls back to /pipeline only when the streaming route does not exist', async () => {
    const urls = [];
    const fetchImpl = async (url) => {
      urls.push(url);
      return url.endsWith('/stream') ? new Response('Not Found', { status: 404 }) : Response.json({ papers: [], purpose_matches: [] });
    };
    const events = await collect(fetchImpl);
    expect(urls).toEqual(['/api/pipeline/stream', '/api/pipeline']);
    expect(events.map((e) => e.type)).toEqual(['legacy', 'result']);
  });

  it('does not retry a stream that ends without a result', async () => {
    let calls = 0;
    const fetchImpl = async () => { calls += 1; return ndjson(['{"type":"progress","stage":"papers","state":"running","message":"x"}\n']); };
    await expect(collect(fetchImpl)).rejects.toThrow(/before a result arrived/);
    expect(calls).toBe(1);
  });

  it('surfaces a terminal error event with the server message and does not retry', async () => {
    let calls = 0;
    const fetchImpl = async () => { calls += 1; return ndjson(['{"type":"error","status_code":502,"message":"Paper processing failed for paper.pdf"}\n']); };
    await expect(collect(fetchImpl)).rejects.toThrow('Paper processing failed for paper.pdf');
    expect(calls).toBe(1);
  });

  it('reads the detail of an HTTP error', async () => {
    const fetchImpl = async () => Response.json({ detail: 'Experiment purpose is required.' }, { status: 400 });
    await expect(collect(fetchImpl)).rejects.toThrow('Experiment purpose is required.');
  });

  it('explains an unreachable server', async () => {
    const fetchImpl = async () => { throw new TypeError('Failed to fetch'); };
    await expect(collect(fetchImpl)).rejects.toBeInstanceOf(PipelineError);
    await expect(collect(fetchImpl)).rejects.toThrow(/Could not reach the server/);
  });
});

describe('downloadUrl', () => {
  it('points at the backend download route through the proxy', () => {
    expect(downloadUrl('eb7f5a624f05')).toBe('/api/generated/eb7f5a624f05/download');
  });
});
