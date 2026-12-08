import asyncio

from . import _runtime
from .behaviour import FSMBehaviour
from .jid import JID
from .presence import PresenceManager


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
        self._alive = False
        self._stopped = asyncio.Event()
        self._stopped.set()

    @property
    def name(self):
        return self.jid.local

    async def start(self, auto_register=True, timeout=10):
        """Connect the agent, run setup() and start its behaviours."""
        if self._alive:
            return
        rt = _runtime.runtime
        await self._hook_plugin_before_connection()
        rt.online[self.jid.bare] = self
        if self not in rt.agents:
            rt.agents.append(self)
        self.presence = PresenceManager(agent=self, approve_all=False)
        await self._hook_plugin_after_connection()
        await self.setup()
        self._alive = True
        self._stopped.clear()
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
        await asyncio.sleep(0)
        _runtime.deliver(msg)

    def is_alive(self):
        return self._alive

    def add_behaviour(self, behaviour, template=None):
        behaviour.set_agent(self)
        if isinstance(behaviour, FSMBehaviour):
            for state in behaviour._states.values():
                state.set_agent(self)
        behaviour.set_template(template)
        self.behaviours.append(behaviour)
        if self._alive:
            behaviour._start()

    def remove_behaviour(self, behaviour):
        if not self.has_behaviour(behaviour):
            raise ValueError("This behaviour is not registered")
        self.behaviours.remove(behaviour)
        behaviour.kill()

    def has_behaviour(self, behaviour):
        return behaviour in self.behaviours

    def set(self, name, value):
        """Store a value in the agent's knowledge base."""
        self._values[name] = value

    def get(self, name):
        return self._values.get(name)

    def _dispatch(self, message):
        for behaviour in self.behaviours:
            if not behaviour.is_done() and behaviour.match(message):
                behaviour.enqueue(message._copy())
