"""Barriers: agents that begin together, and wait for each other at any moment.

In SPADE the agents of a barrier tell each other with XMPP presence that they
have arrived, even from other programs: along a tree for a barrier of
participants, or to the agent that coordinates it. Here every agent lives in the
same program, so they see each other at once.
"""

import asyncio
import warnings
from dataclasses import dataclass

from .jid import JID

BARRIER_WAITING = "barrier.waiting"
BARRIER_ARRIVED = "barrier.arrived"
BARRIER_RELEASED = "barrier.released"
BARRIER_TIMEOUT = "barrier.timeout"
BARRIER_JOINED = "barrier.joined"
BARRIER_LEFT = "barrier.left"
BARRIER_ABORTED = "barrier.aborted"


def _bare(jid):
    return JID(str(jid)).bare


class BarrierTimeout(TimeoutError):
    """Not all the agents of a barrier arrived in time (``missing``: who did not)."""

    def __init__(self, barrier, missing):
        self.barrier = barrier
        self.missing = sorted(missing)
        super().__init__(f"Barrier {barrier!r}: {', '.join(self.missing)} did not arrive in time")


class BarrierError(Exception):
    """A barrier refused an agent (e.g. it waits at an open group it did not join)."""

    def __init__(self, barrier, message):
        self.barrier = barrier
        super().__init__(f"Barrier {barrier!r}: {message}")


class BarrierBroken(BarrierError):
    """Its coordinator aborted the barrier while the agent waited (``abort()``)."""


@dataclass(frozen=True)
class BarrierPass:
    """What ``wait()`` returns: which release it was (``generation``), the place of
    the agent in it (``index``, None in a barrier of participants) and the agents
    released together (``agents``, in the order they arrived)."""

    barrier: str
    generation: int
    index: object
    agents: tuple


class Barrier:
    """The agents ``jids`` begin together, when all of them have started."""

    def __init__(self, name, jids, timeout=None, retry=1.0):
        if not name:
            raise ValueError("A barrier needs a name")
        self.name = name
        self.jids = frozenset(_bare(jid) for jid in jids)
        if not self.jids:
            raise ValueError("A barrier needs the JIDs of its agents")
        self.timeout = timeout
        self.retry = retry
        self.arrived = set()
        self.released = False
        self._error = None
        self._agents = {}
        self._done = asyncio.Event()
        self._timer = None

    def __repr__(self):
        return f"Barrier({self.name!r}, {sorted(self.jids)}, arrived={len(self.arrived)}/{len(self.jids)})"

    @property
    def timed_out(self):
        return self._error is not None

    @property
    def missing(self):
        """The JIDs of the agents that have not arrived yet."""
        return set(self.jids - self.arrived)

    async def wait(self):
        """Deprecated: start the agents with start_agents(..., barrier=...), which
        returns when they have begun."""
        warnings.warn(
            "Barrier.wait() is deprecated: start the agents with "
            "spade.start_agents(agents, barrier=name, participants=jids), which "
            "returns when all of them have begun",
            DeprecationWarning,
            stacklevel=2,
        )
        await self._started()

    async def _started(self):
        await self._done.wait()
        if self._error is not None:
            raise self._error

    def _publish(self, agent, kind, **data):
        agent.events.publish(kind, barrier=self.name, **data)

    def _join(self, agent):
        jid = _bare(agent.jid)
        if jid not in self.jids:
            raise ValueError(f"{jid} is not one of the agents of the barrier {self.name!r}")
        if jid in self._agents:
            raise RuntimeError(f"{jid} has already joined the barrier {self.name!r}")
        self._done.clear()
        self._agents[jid] = agent
        agent.waiting_at_barrier = True
        self._publish(agent, BARRIER_WAITING, parties=len(self.jids), missing=len(self.missing - {jid}))
        if self.timeout is not None and self._timer is None:
            self._timer = asyncio.get_running_loop().call_later(self.timeout, self._expire)
        self.arrived.add(jid)
        self._publish(agent, BARRIER_ARRIVED, jid=jid, arrived=len(self.arrived), missing=len(self.missing))
        if not self.missing:
            self._release()

    def _release(self):
        self.released = True
        if self._timer is not None:
            self._timer.cancel()
        for agent in list(self._agents.values()):
            self._publish(agent, BARRIER_RELEASED, parties=len(self.jids))
            agent._begin()
        self._done.set()

    def _expire(self):
        if self.released or self._error is not None:
            return
        self._error = BarrierTimeout(self.name, self.missing)
        for agent in list(self._agents.values()):
            self._publish(agent, BARRIER_TIMEOUT, missing=len(self._error.missing))
            asyncio.ensure_future(agent.stop())
        self._done.set()


TREE, COUNT, OPEN, REFERENCE = "tree", "count", "open", "reference"


class _Tree:
    """A barrier of participants: each wait() of its agents is a new round."""

    mode = TREE

    def __init__(self, name, jids, timeout, fanout):
        self.name = name
        self.jids = jids
        self.timeout = timeout
        self.fanout = fanout
        self.starter = None  # the Barrier of start_agents(barrier=name) / start(barrier=)
        self.next_round = {}  # jid -> its next round
        self.rounds = {}  # round -> {jid: future}

    def start_barrier(self):
        if self.starter is None or self.starter.released or self.starter.timed_out:
            self.starter = Barrier(self.name, self.jids, timeout=self.timeout)
        return self.starter

    def arrive(self, jid):
        if jid not in self.jids:
            raise BarrierError(self.name, f"{jid} is not one of its participants")
        n = self.next_round.get(jid, 0)
        self.next_round[jid] = n + 1
        waiting = self.rounds.setdefault(n, {})
        future = asyncio.get_running_loop().create_future()
        waiting[jid] = future
        if set(waiting) == self.jids:
            del self.rounds[n]
            agents = tuple(sorted(self.jids)) if len(self.jids) <= 100 else None
            for each in waiting.values():
                if not each.done():
                    each.set_result(BarrierPass(self.name, n, None, agents))
        return future, n

    def give_up(self, jid, n):
        self.rounds.get(n, {}).pop(jid, None)
        if self.next_round.get(jid) == n + 1:
            self.next_round[jid] = n

    def timeout_error(self, jid, n):
        return BarrierTimeout(self.name, self.jids - set(self.rounds.get(n, {})) - {jid})


class _Host:
    """A barrier coordinated by an agent: by number (``parties``) or an open group."""

    def __init__(self, name, agent, parties):
        self.name = name
        self.agent = agent
        self.coordinator = agent.jid.bare
        self.parties = parties
        self.mode = COUNT if parties is not None else OPEN
        self.members = set()
        self.waiting = {}  # jid -> future, in the order they arrived
        self.generation = 0

    def arrive(self, jid):
        if self.mode == OPEN and jid not in self.members:
            raise BarrierError(self.name, f"{jid} is not a member of the group: it joins it first")
        future = asyncio.get_running_loop().create_future()
        self.waiting[jid] = future
        self._check()
        return future

    def give_up(self, jid, future):
        if self.waiting.get(jid) is future:
            del self.waiting[jid]

    def join(self, jid):
        if self.mode == COUNT:
            raise BarrierError(self.name, "it is a barrier by number, not an open group")
        if jid not in self.members:
            self.members.add(jid)
            self._publish(BARRIER_JOINED, jid=jid, members=len(self.members))

    def leave(self, jid):
        if self.mode == COUNT:
            raise BarrierError(self.name, "it is a barrier by number, not an open group")
        if jid in self.members:
            self.members.discard(jid)
            self._publish(BARRIER_LEFT, jid=jid, members=len(self.members))
        future = self.waiting.pop(jid, None)
        if future is not None and not future.done():
            future.set_exception(BarrierError(self.name, f"{jid} left the group"))
        self._check()

    def _check(self):
        if self.mode == COUNT:
            if len(self.waiting) < self.parties:
                return
            released = list(self.waiting)[: self.parties]
        else:
            if not self.waiting or not self.members <= set(self.waiting):
                return
            released = list(self.waiting)
        agents = tuple(released) if len(released) <= 100 else None
        for index, jid in enumerate(released):
            future = self.waiting.pop(jid)
            if not future.done():
                future.set_result(BarrierPass(self.name, self.generation, index, agents))
        self.generation += 1

    def _publish(self, kind, **data):
        self.agent.events.publish(kind, barrier=self.name, **data)

    def abort(self):
        waiting, self.waiting = self.waiting, {}
        self._publish(BARRIER_ABORTED, agents=len(waiting))
        for future in waiting.values():
            if not future.done():
                future.set_exception(BarrierBroken(self.name, "its coordinator aborted it"))


async def _host_of(name, coordinator, deadline, retry):
    """The barrier ``name`` of the agent ``coordinator``: an agent that waits asks
    until the coordinator is there and has it, as in SPADE."""
    from ._runtime import runtime

    loop = asyncio.get_running_loop()
    delay = min(retry, 0.1)
    while True:
        agent = runtime.online.get(coordinator)
        host = getattr(agent, "_hosted", {}).get(name) if agent is not None else None
        if host is not None:
            return host
        if deadline is not None and loop.time() >= deadline:
            message = f"{coordinator} has no barrier {name!r}" if agent else f"{coordinator} did not answer"
            raise BarrierTimeout(name, [], message)
        pause = delay if deadline is None else min(delay, max(deadline - loop.time(), 0))
        await asyncio.sleep(pause)
        delay = min(delay * 2, max(retry, 1.0))


class AgentBarrier:
    """A barrier as an agent sees it: what ``agent.barrier(...)`` returns."""

    def __init__(self, agent, state, name, coordinator=None, timeout=None, retry=1.0):
        self.agent = agent
        self._state = state  # _Tree, _Host, or None (a barrier of another agent)
        self._name = name
        self._coordinator = coordinator
        self._timeout = timeout
        self._retry = retry

    @property
    def name(self):
        return self._name

    @property
    def mode(self):
        """``tree``, ``count``, ``open``, or ``reference`` (a barrier of another agent)."""
        return REFERENCE if self._state is None else self._state.mode

    @property
    def coordinator(self):
        return self._coordinator

    @property
    def parties(self):
        return getattr(self._state, "parties", None)

    @property
    def participants(self):
        return self._state.jids if isinstance(self._state, _Tree) else frozenset()

    def __repr__(self):
        return f"<AgentBarrier {self.name!r} ({self.mode}) of {self.agent.jid.bare}>"

    def _deadline(self, timeout):
        timeout = self._timeout if timeout is None else timeout
        return None if timeout is None else asyncio.get_running_loop().time() + timeout

    async def _host(self, deadline):
        if self._state is not None:
            return self._state
        return await _host_of(self.name, self._coordinator, deadline, self._retry)

    async def wait(self, timeout=None):
        """Waits until the barrier releases its agents; returns a BarrierPass."""
        jid = self.agent.jid.bare
        deadline = self._deadline(timeout)
        loop = asyncio.get_running_loop()
        if isinstance(self._state, _Tree):
            future, n = self._state.arrive(jid)
            try:
                left = None if deadline is None else max(deadline - loop.time(), 0)
                return await asyncio.wait_for(asyncio.shield(future), left)
            except asyncio.TimeoutError:
                error = self._state.timeout_error(jid, n)
                self._state.give_up(jid, n)
                raise error from None
        host = await self._host(deadline)
        future = host.arrive(jid)
        try:
            left = None if deadline is None else max(deadline - loop.time(), 0)
            return await asyncio.wait_for(asyncio.shield(future), left)
        except asyncio.TimeoutError:
            host.give_up(jid, future)
            raise BarrierTimeout(self.name, [], "it was not released in time") from None

    def _group(self):
        if self.mode in (TREE, COUNT):
            raise BarrierError(self.name, "only the agents of an open group join it and leave it")

    async def join(self, timeout=None):
        """The agent joins the open group: its releases wait for it from now on."""
        self._group()
        host = await self._host(self._deadline(timeout))
        host.join(self.agent.jid.bare)

    async def leave(self):
        """The agent leaves the open group: its releases no longer wait for it."""
        self._group()
        host = await self._host(None)
        host.leave(self.agent.jid.bare)

    def abort(self):
        """The agents that wait now get BarrierBroken (the coordinator only)."""
        if not isinstance(self._state, _Host):
            raise RuntimeError(
                f"Only the agent that coordinates the barrier {self.name!r} can abort it"
            )
        self._state.abort()


def _tree(name, participants, timeout, fanout):
    from ._runtime import runtime

    jids = frozenset(_bare(jid) for jid in participants)
    if not jids:
        raise ValueError("A barrier needs the JIDs of its agents")
    fanout = 16 if fanout is None else fanout
    tree = runtime.trees.get(name)
    if tree is None:
        tree = runtime.trees[name] = _Tree(name, jids, timeout, fanout)
    elif tree.jids != jids or tree.fanout != fanout:
        raise ValueError(
            f"The barrier {name!r} already has other participants or another fanout "
            "in this program"
        )
    return tree


def barrier_of(agent, name, participants=None, *, parties=None, coordinator=None,
               timeout=None, retry=1.0, fanout=None):
    """What ``agent.barrier(...)`` returns (see Agent.barrier)."""
    if not name:
        raise ValueError("A barrier needs a name")
    if participants is not None:
        if coordinator is not None or parties is not None:
            raise ValueError(
                "A barrier with participants has no coordinator and no parties: "
                "its agents wait for each other"
            )
        tree = _tree(name, participants, timeout, fanout)
        return AgentBarrier(agent, tree, name, timeout=timeout, retry=retry)
    if fanout is not None:
        raise ValueError("Only a barrier with participants has a fanout")
    if coordinator is not None:
        if not isinstance(coordinator, (str, JID)):
            raise TypeError(
                f"coordinator is the JID of the agent that coordinates the barrier, not {coordinator!r}"
            )
        if parties is not None:
            raise ValueError(
                "Only the coordinator says the parties of a barrier: a barrier of "
                "another agent is agent.barrier(name, coordinator=jid)"
            )
        coordinator = _bare(coordinator)
        if coordinator != agent.jid.bare:
            return AgentBarrier(agent, None, name, coordinator, timeout, retry)
    if parties is not None and (not isinstance(parties, int) or parties < 1):
        raise ValueError("parties is how many agents it releases at once: 1 or more")
    hosted = agent._hosted
    host = hosted.get(name)
    if host is None:
        host = hosted[name] = _Host(name, agent, parties)
    elif coordinator is None and host.parties != parties:
        raise ValueError(
            f"{agent.jid.bare} already coordinates a barrier {name!r} "
            f"({host.mode}{f', parties={host.parties}' if host.parties else ''})"
        )
    return AgentBarrier(agent, host, name, agent.jid.bare, timeout, retry)
