// Learn SPADE — client for the Pyodide worker (public/js/learn-pyodide-worker.js).
// One worker is shared by the whole page and only one program runs at a time.
// A program that outlives its time limit (or is stopped by the learner) is
// ended by terminating the worker; the next run boots a fresh one.

export type RunStatus = 'loading' | 'running';

export interface RunResult {
  ok: boolean;
  reason: 'done' | 'error' | 'timeout' | 'stopped' | 'unavailable';
  message?: string;
}

export interface RunHandlers {
  onStatus?(status: RunStatus): void;
  onOutput?(stream: 'out' | 'err', line: string): void;
}

interface Job {
  id: number;
  handlers: RunHandlers;
  resolve(result: RunResult): void;
  timeoutMs: number;
  timer?: number;
}

const WORKER_URL = '/js/learn-pyodide-worker.js';

let worker: Worker | null = null;
let booted = false;
let job: Job | null = null;
let seq = 0;

function killWorker() {
  worker?.terminate();
  worker = null;
  booted = false;
}

function finish(result: RunResult, kill = false) {
  if (!job) return;
  const done = job;
  job = null;
  window.clearTimeout(done.timer);
  if (kill) killWorker();
  done.resolve(result);
}

function ensureWorker(): Worker {
  if (worker) return worker;
  worker = new Worker(WORKER_URL);
  worker.onmessage = (event) => {
    const msg = event.data;
    if (msg.type === 'ready') {
      booted = true;
      return;
    }
    if (!job || msg.id !== job.id) return;
    switch (msg.type) {
      case 'started': {
        booted = true;
        job.handlers.onStatus?.('running');
        const { timeoutMs } = job;
        job.timer = window.setTimeout(
          () => finish({ ok: false, reason: 'timeout' }, true),
          timeoutMs,
        );
        break;
      }
      case 'stdout':
        job.handlers.onOutput?.('out', msg.text);
        break;
      case 'stderr':
        job.handlers.onOutput?.('err', msg.text);
        break;
      case 'done':
        finish({ ok: msg.ok, reason: msg.ok ? 'done' : 'error' });
        break;
      case 'fatal':
        finish({ ok: false, reason: 'unavailable', message: msg.error }, true);
        break;
    }
  };
  worker.onerror = (event) => {
    finish({ ok: false, reason: 'unavailable', message: event.message }, true);
    killWorker();
  };
  return worker;
}

/** Start downloading Python in the background so the first Run is faster. */
export function warmUp() {
  if (!booted && !job) ensureWorker().postMessage({ type: 'boot' });
}

/** Run a program. The time limit counts from when Python starts, not the download. */
export function runPython(
  code: string,
  filename: string,
  handlers: RunHandlers = {},
  timeoutMs = 10000,
): { result: Promise<RunResult>; stop(): void } {
  finish({ ok: false, reason: 'stopped' }, true); // at most one program at a time
  const id = ++seq;
  const result = new Promise<RunResult>((resolve) => {
    job = { id, handlers, resolve, timeoutMs };
  });
  handlers.onStatus?.(booted ? 'running' : 'loading');
  ensureWorker().postMessage({ type: 'run', id, code, filename });
  return {
    result,
    stop: () => {
      if (job?.id === id) finish({ ok: false, reason: 'stopped' }, true);
    },
  };
}
