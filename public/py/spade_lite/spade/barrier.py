"""Barriers (spade.Barrier in SPADE 4.3): agents that begin together.

In SPADE the agents of a barrier tell each other with XMPP presence that they
have arrived, even from other programs. Here every agent lives in the same
program, so they see each other at once.
"""

import asyncio

from .jid import JID

BARRIER_WAITING = "barrier.waiting"
BARRIER_ARRIVED = "barrier.arrived"
BARRIER_RELEASED = "barrier.released"
BARRIER_TIMEOUT = "barrier.timeout"


def _bare(jid):
    return JID(str(jid)).bare


class BarrierTimeout(TimeoutError):
    """Not all the agents of a barrier arrived in time (``missing``: who did not)."""

    def __init__(self, barrier, missing):
        self.barrier = barrier
        self.missing = sorted(missing)
        super().__init__(f"Barrier {barrier!r}: {', '.join(self.missing)} did not arrive in time")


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
        """Waits until the agents of the barrier begin (or raises BarrierTimeout)."""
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
        self._publish(agent, BARRIER_WAITING, parties=sorted(self.jids), missing=sorted(self.missing - {jid}))
        if self.timeout is not None and self._timer is None:
            self._timer = asyncio.get_running_loop().call_later(self.timeout, self._expire)
        self.arrived.add(jid)
        for other in self._agents.values():
            self._publish(other, BARRIER_ARRIVED, jid=jid, missing=sorted(self.missing))
        if not self.missing:
            self._release()

    def _release(self):
        self.released = True
        if self._timer is not None:
            self._timer.cancel()
        for agent in list(self._agents.values()):
            self._publish(agent, BARRIER_RELEASED, parties=sorted(self.jids))
            agent._begin()
        self._done.set()

    def _expire(self):
        if self.released or self._error is not None:
            return
        self._error = BarrierTimeout(self.name, self.missing)
        for agent in list(self._agents.values()):
            self._publish(agent, BARRIER_TIMEOUT, missing=self._error.missing)
            asyncio.ensure_future(agent.stop())
        self._done.set()
