"""spade_artifact-lite: artifacts for the Learn SPADE course.

Mirrors the spade_artifact plugin: Artifact (a passive entity that publishes
observations) and ArtifactMixin (lets an agent focus on artifacts). It runs on
the simulated publish-subscribe service of spade_pubsub-lite.
"""

import asyncio

from spade import _runtime
from spade.jid import JID
from spade_pubsub import PubSubMixin

__all__ = ["Artifact", "ArtifactMixin"]
__version__ = "lite"


class Artifact:
    """Something agents use and observe. It has no goals of its own."""

    def __init__(self, jid, password, pubsub_server=None, verify_security=False):
        self.jid = JID(jid)
        self.password = password
        self.pubsub_server = pubsub_server or f"pubsub.{self.jid.domain}"
        self.presence = None
        self._values = {}
        self._alive = False
        self._task = None
        self._node = self.jid.bare
        self.pubsub = PubSubMixin.PubSubComponent(self)

    @property
    def name(self):
        return self.jid.local

    async def start(self, auto_register=True):
        rt = _runtime.runtime
        if self not in rt.agents:
            rt.agents.append(self)
        if (self.pubsub_server, self._node) not in rt.pubsub:
            await self.pubsub.create(self.pubsub_server, self._node)
        await self.setup()
        self._alive = True
        self._task = asyncio.ensure_future(self._run())
        rt.tasks.add(self._task)

    async def _run(self):
        try:
            await self.run()
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            _runtime.report(exc, f"Exception running artifact {self.name}:")

    async def setup(self):
        """Override to prepare the artifact."""

    async def run(self):
        """Override: the artifact's own activity, usually a loop that publishes."""
        raise NotImplementedError

    async def publish(self, payload):
        """Tell every agent that is focused on this artifact."""
        if not isinstance(payload, str):
            raise TypeError("An artifact publishes text: convert the value with str()")
        await self.pubsub.publish(self.pubsub_server, self._node, payload, ifrom=self.jid.bare)

    def kill(self):
        self._alive = False

    async def stop(self):
        self.kill()
        if self._task is not None and self._task is not asyncio.current_task() and not self._task.done():
            self._task.cancel()

    def is_alive(self):
        return self._alive

    async def join(self, timeout=None):
        if self._task is not None:
            await asyncio.wait_for(asyncio.shield(self._task), timeout)

    def set(self, name, value):
        self._values[name] = value

    def get(self, name):
        return self._values.get(name)


class ArtifactComponent:
    def __init__(self, agent):
        self.agent = agent
        self.focus_callbacks = {}

    def on_item_published(self, msg):
        node = msg["pubsub_event"]["items"]["node"]
        if node in self.focus_callbacks:
            item = msg["pubsub_event"]["items"]["item"]
            self.focus_callbacks[node](item["publisher"], item["payload"].text)

    async def focus(self, artifact_jid, callback):
        """Start observing an artifact: callback(artifact_jid, payload) on each publication."""
        await self.agent.pubsub.subscribe(self.agent.pubsub_server, str(artifact_jid))
        self.focus_callbacks[str(artifact_jid)] = callback

    async def ignore(self, artifact_jid):
        await self.agent.pubsub.unsubscribe(self.agent.pubsub_server, str(artifact_jid))
        self.focus_callbacks.pop(str(artifact_jid), None)


class ArtifactMixin(PubSubMixin):
    """Gives an agent ``self.artifacts``. Put it before Agent in the class definition."""

    def __init__(self, *args, pubsub_server=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.pubsub_server = pubsub_server or f"pubsub.{self.jid.domain}"

    async def _hook_plugin_after_connection(self, *args, **kwargs):
        await super()._hook_plugin_after_connection(*args, **kwargs)
        self.artifacts = ArtifactComponent(self)
        self.pubsub.set_on_item_published(self.artifacts.on_item_published)
