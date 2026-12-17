import asyncio

from . import _runtime
from .behaviour import FSMBehaviour
from .container import Container
from .web import WebApp
from .events import EventBus, EventKind, behaviour_ref
from .jid import JID
from .presence import PresenceManager


CONNECT_DELAY = 0.05  # seconds


class DisconnectedException(Exception):
    pass


class ConnectionFailure(DisconnectedException):
    """The agent could not connect to the XMPP server in time."""


class Agent:
    def __init__(self, jid, password, port=5222, verify_security=False):
        self.jid = JID(jid)
        self.password = password
        self.port = port
        self.verify_security = verify_security
        self.behaviours = []
        self.presence = None
        self._values = {}
        self.events = EventBus()
        self.web = WebApp(self)
        self.waiting_at_barrier = False  # start_agents(barrier=True): not begun yet
        self._hosted = {}  # name -> a barrier this agent coordinates
        self._alive = False
        self._stopped = asyncio.Event()
        self._stopped.set()

    @property
    def name(self):
        return self.jid.local

    async def start(self, auto_register=True, timeout=10, barrier=None):
        """Connect the agent, run setup() and start its behaviours.

        With a barrier, its behaviours begin when every agent of the barrier has
        started: ``start(barrier=agent.barrier("market", participants=jids))``.
        It returns after setup(), without waiting for the others.
        """
        from .barrier import AgentBarrier, Barrier, TREE

        if isinstance(barrier, AgentBarrier):
            if barrier.mode != TREE:
                raise ValueError(
                    "An agent starts at a barrier of participants: "
                    "agent.barrier(name, participants=jids)"
                )
            barrier = barrier._state.start_barrier()
        elif barrier is not None and not isinstance(barrier, Barrier):
            raise TypeError(f"barrier is a barrier of participants, not {barrier!r}")
        if self._alive:
            return
        rt = _runtime.runtime
        await self._hook_plugin_before_connection()
        # connecting to a server takes a moment: until then, messages to it are lost
        await asyncio.sleep(CONNECT_DELAY)
        rt.online[self.jid.bare] = self
        Container()._notify(self, True)
        if self not in rt.agents:
            rt.agents.append(self)
        self.presence = PresenceManager(agent=self, approve_all=False)
        await self._hook_plugin_after_connection()
        await self.setup()
        self._alive = True
        self._stopped.clear()
        self.events.publish(EventKind.AGENT_STARTED, jid=str(self.jid))
        if barrier is not None:
            barrier._join(self)
        elif not self.waiting_at_barrier:
            self._begin()

    def barrier(self, name, participants=None, *, parties=None, coordinator=None,
                timeout=None, retry=1.0, fanout=None):
        """A barrier, where this agent and others wait for each other::

            self.barrier("market", participants=jids)    # these agents
            self.barrier("batch", parties=50)            # each 50 agents
            self.barrier("phase")                        # an open group
            self.barrier("batch", coordinator="boss@x")  # a barrier of another agent

        Returns an AgentBarrier: ``await barrier.wait()``, ``join()``, ``leave()``,
        ``abort()``.
        """
        from .barrier import barrier_of

        return barrier_of(self, name, participants, parties=parties, coordinator=coordinator,
                          timeout=timeout, retry=retry, fanout=fanout)

    def _begin(self):
        """Start the behaviours that have not started yet."""
        self.waiting_at_barrier = False
        for behaviour in self.behaviours:
            if not behaviour._started:
                behaviour._start()

    async def _hook_plugin_before_connection(self, *args, **kwargs):
        """Plugins (mixins) override this to prepare before connecting."""

    async def _hook_plugin_after_connection(self, *args, **kwargs):
        """Plugins (mixins) override this to set themselves up once connected."""

    async def setup(self):
        """Override to add the agent's initial behaviours."""

    async def stop(self, timeout=5.0):
        """Kill the behaviours, wait up to `timeout` seconds for them to end, and disconnect."""
        if not self._alive:
            return
        if self.presence:
            self.presence.set_unavailable()
        behaviours = list(self.behaviours)
        for behaviour in behaviours:
            behaviour.kill()
        current = asyncio.current_task()
        tasks = {
            b._task
            for b in behaviours
            if b._task is not None and b._task is not current and not b._task.done()
        }
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=timeout)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.wait(pending, timeout=1.0)
        self._alive = False
        _runtime.runtime.online.pop(self.jid.bare, None)
        Container()._notify(self, False)
        self.events.publish(EventKind.AGENT_STOPPED, jid=str(self.jid))
        self._stopped.set()

    async def __aenter__(self):
        """`async with MyAgent(jid, password) as agent:` starts it, and stops it at the end."""
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        await self.stop()

    async def send(self, msg):
        """Send a message from the agent itself, outside its behaviours."""
        from .message import Message

        if not self._alive:
            raise RuntimeError(f"Agent {self.jid} cannot send messages: it is not started")
        if not isinstance(msg, Message):
            raise TypeError("send() expects a spade.message.Message")
        if msg.to is None:
            raise ValueError("The message has no receiver: set its 'to' field")
        if not msg.sender:
            msg.sender = str(self.jid)
        Container()._hook_send(msg, self)
        await asyncio.sleep(0)
        _runtime.deliver(msg)
        self.events.publish(EventKind.MESSAGE_SENT, message=msg, behaviour=None)

    def is_alive(self):
        return self._alive

    def add_behaviour(self, behaviour, template=None):
        behaviour.set_agent(self)
        if isinstance(behaviour, FSMBehaviour):
            for state in behaviour._states.values():
                state.set_agent(self)
        behaviour.set_template(template)
        self.behaviours.append(behaviour)
        self.events.behaviour_event(EventKind.BEHAVIOUR_ADDED, behaviour)
        if self._alive and not self.waiting_at_barrier:
            behaviour._start()

    def remove_behaviour(self, behaviour):
        if not self.has_behaviour(behaviour):
            raise ValueError("This behaviour is not registered")
        self.behaviours.remove(behaviour)
        behaviour.kill()
        self.events.behaviour_event(EventKind.BEHAVIOUR_REMOVED, behaviour)

    def has_behaviour(self, behaviour):
        return behaviour in self.behaviours

    def submit(self, coro):
        """Run a coroutine as a task of the agent, without waiting for it."""
        return asyncio.ensure_future(coro)

    def set(self, name, value):
        """Store a value in the agent's knowledge base."""
        self._values[name] = value

    def get(self, name):
        return self._values.get(name)

    def _dispatch(self, message):
        matched = []
        for behaviour in self.behaviours:
            if not behaviour.is_done() and behaviour.match(message):
                behaviour.enqueue(message._copy())
                matched.append(behaviour_ref(behaviour))
        if matched:
            self.events.publish(EventKind.MESSAGE_RECEIVED, message=message, behaviours=matched)
        else:
            self.events.publish(EventKind.MESSAGE_UNMATCHED, message=message, behaviours=[])
