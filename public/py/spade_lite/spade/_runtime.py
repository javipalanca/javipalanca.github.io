"""The in-memory "platform": agent registry, message bus and program runner."""

import asyncio
import linecache
import os
import sys
import traceback

_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))


class _Runtime:
    def __init__(self):
        self.online = {}  # bare JID -> Agent
        self.agents = []  # every agent started in this program
        self.mains = []  # coroutines passed to spade.run()
        self.tasks = set()  # behaviour tasks
        self.subscriptions = set()  # (watcher, target): watcher sees target's presence
        self.trees = {}  # name -> the barrier of participants with that name
        self.pubsub = {}  # (service, node) -> {"items": [...], "subscribers": set()}
        self.files = {}  # url -> bytes: the HTTP upload service of the "server"
        self.user_file = None


runtime = _Runtime()


def run(coro, embedded_xmpp_server=False, **_kwargs):
    """Run the program's main coroutine: ``spade.run(main())``."""
    if not asyncio.iscoroutine(coro):
        raise TypeError("spade.run() expects a coroutine, as in spade.run(main())")
    runtime.mains.append(asyncio.ensure_future(coro))


async def wait_until_finished(agents):
    """Block until the given agent (or every agent in a list) has stopped."""
    if not isinstance(agents, (list, tuple, set)):
        agents = [agents]
    for agent in agents:
        await agent._stopped.wait()


async def start_agents(agents, barrier=False, timeout=None, participants=None):
    """Start several agents. With a barrier their behaviours begin together, once
    every agent has started, so none writes to an agent that is not there yet.

    ``barrier=True`` waits for these agents; ``barrier="name"`` with the
    ``participants`` of every program waits for all of them (here they all live in
    this program: the ones that are not started never arrive).
    """
    from .barrier import Barrier, _tree

    if not isinstance(agents, list):
        agents = [agents]
    if not barrier:
        # each agent begins as soon as it is connected, while the next ones may
        # still be connecting (here, deterministically, in the order of the list)
        for agent in agents:
            await agent.start()
        return
    mine = [agent.jid for agent in agents]
    if barrier is True:
        together = Barrier(
            "start_agents:" + ",".join(sorted(agent.jid.bare for agent in agents)),
            mine,
            timeout=timeout,
        )
    else:
        together = _tree(barrier, mine if participants is None else participants, timeout, None).start_barrier()
    await asyncio.gather(*(agent.start(barrier=together) for agent in agents))
    await together._started()


def deliver(message):
    """Route a message to its receiver, if that agent is online."""
    target = runtime.online.get(message.to.bare)
    if target is not None:
        target._dispatch(message)


def format_exception(exc):
    """A traceback showing only the learner's own frames."""
    frames = [
        frame
        for frame in traceback.extract_tb(exc.__traceback__)
        if frame.filename == runtime.user_file
    ]
    lines = []
    if frames:
        lines.append("Traceback (most recent call last):\n")
        lines.extend(traceback.format_list(frames))
    lines.extend(traceback.format_exception_only(type(exc), exc))
    return "".join(lines)


def report(exc, context=None):
    if context:
        print(context, file=sys.stderr)
    print(format_exception(exc), file=sys.stderr, end="")


async def _shutdown():
    for agent in list(runtime.agents):
        if agent.is_alive():
            await agent.stop()
    pending = [task for task in runtime.tasks | set(runtime.mains) if not task.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


async def _execute(code, filename="main.py"):
    """Run a learner's program from start to finish. Returns True on success."""
    global runtime
    runtime = _Runtime()
    runtime.user_file = filename
    linecache.cache[filename] = (len(code), None, code.splitlines(True), filename)
    ok = True
    try:
        exec(compile(code, filename, "exec"), {"__name__": "__main__", "__file__": filename})
        done = 0
        while done < len(runtime.mains):  # spade.run() may be called more than once
            await runtime.mains[done]
            done += 1
    except Exception as exc:
        ok = False
        report(exc)
    finally:
        await _shutdown()
        sys.stdout.flush()
        sys.stderr.flush()
    return ok
