/* Learn SPADE — Python runner (classic Web Worker).
 *
 * Loads Pyodide, installs spade-lite (public/py/spade_lite, an in-memory
 * stand-in for SPADE) and runs learners' programs. It lives in a worker so a
 * program that never ends can be stopped by terminating the worker.
 *
 * Messages in:   { type: 'boot' } | { type: 'run', id, code, filename }
 * Messages out:  { type: 'ready' }
 *                { type: 'started', id }
 *                { type: 'stdout' | 'stderr', id, text }   (one line each)
 *                { type: 'done', id, ok }
 *                { type: 'fatal', id, error }               (could not load)
 */
const PYODIDE_URL = 'https://cdn.jsdelivr.net/pyodide/v0.26.4/full/';
const SHIM_URL = new URL('../py/spade_lite/', self.location.href);
// spade-lite: SPADE itself, plus the SPADE-LLM plugin with a simulated model.
const SHIM_PACKAGES = {
    spade: ['__init__.py', '_runtime.py', 'jid.py', 'message.py', 'template.py', 'presence.py', 'events.py', 'barrier.py', 'container.py', 'web.py', 'behaviour.py', 'agent.py', 'fipa_message.py'],
    spade_llm: [
        '__init__.py',
        '_toy_model.py',
        'tools.py',
        'routing.py',
        'mcp.py',
        'rag.py',
        'extras.py',
        'context.py',
        'guardrails.py',
        'providers.py',
        'multiagent.py',
        'behaviour.py',
        'agent.py',
        'protocols.py',
    ],
    spade_pubsub: ['__init__.py', 'pubsub.py'],
    spade_bdi: ['__init__.py', 'asl.py', 'bdi.py'],
    agentspeak: ['__init__.py'],
    spade_artifact: ['__init__.py'],
    spade_norms: ['__init__.py', '_core.py'],
};

let booting = null;

async function boot() {
    importScripts(PYODIDE_URL + 'pyodide.js');
    const py = await self.loadPyodide({ indexURL: PYODIDE_URL });
    const files = Object.entries(SHIM_PACKAGES).flatMap(([pkg, names]) => {
        py.FS.mkdirTree(`/spade_lite/${pkg}`);
        return names.map((name) => `${pkg}/${name}`);
    });
    await Promise.all(
        files.map(async (path) => {
            const res = await fetch(new URL(path, SHIM_URL));
            if (!res.ok) throw new Error(`Could not load spade-lite (${path}: ${res.status})`);
            py.FS.writeFile(`/spade_lite/${path}`, await res.text());
        }),
    );
    py.runPython("import sys\nsys.path.insert(0, '/spade_lite')\nimport spade");
    return py;
}

self.onmessage = async (event) => {
    const { type, id, code, filename } = event.data;
    let py;
    try {
        py = await (booting || (booting = boot()));
    } catch (err) {
        booting = null;
        self.postMessage({ type: 'fatal', id, error: String((err && err.message) || err) });
        return;
    }

    if (type === 'boot') {
        self.postMessage({ type: 'ready' });
        return;
    }
    if (type !== 'run') return;

    py.setStdout({ batched: (text) => self.postMessage({ type: 'stdout', id, text }) });
    py.setStderr({ batched: (text) => self.postMessage({ type: 'stderr', id, text }) });
    self.postMessage({ type: 'started', id });

    let ok = false;
    try {
        py.globals.set('_learn_code', code);
        py.globals.set('_learn_filename', filename || 'main.py');
        ok = !!(await py.runPythonAsync('await spade._execute(_learn_code, _learn_filename)'));
    } catch (err) {
        self.postMessage({ type: 'stderr', id, text: String((err && err.message) || err) });
    }
    self.postMessage({ type: 'done', id, ok });
};
