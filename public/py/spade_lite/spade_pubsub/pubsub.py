import asyncio
import sys
from xml.etree.ElementTree import Element

from spade import _runtime


class _Stanza(dict):
    """Just enough of an XMPP stanza: nested ["key"] access."""

    def __getitem__(self, key):
        return self.get(key, "")


def _event(service, node, item_id, payload, publisher):
    element = Element("payload", attrib={"xmlns": "spade.pubsub"})
    element.text = payload
    item = _Stanza(id=item_id, payload=element, publisher=publisher)
    items = _Stanza(node=node, item=item)
    return _Stanza({"from": service, "pubsub_event": _Stanza(items=items)})


def _call(callback, *args):
    """Run a callback; a coroutine callback (async def) is scheduled as a task."""
    result = callback(*args)
    if asyncio.iscoroutine(result):
        task = asyncio.ensure_future(result)
        _runtime.runtime.tasks.add(task)


def _error(action, node, reason):
    print(f"Error {action} node <{node}>: {reason}", file=sys.stderr)


class PubSubMixin:
    """Gives an agent ``self.pubsub``. Put it before Agent: class A(PubSubMixin, Agent)."""

    async def _hook_plugin_after_connection(self, *args, **kwargs):
        await super()._hook_plugin_after_connection(*args, **kwargs)
        self.pubsub = self.PubSubComponent(self)

    class PubSubComponent:
        def __init__(self, agent):
            self._agent = agent
            self._on_published = []
            self._on_retracted = []

        @property
        def _nodes(self):
            return _runtime.runtime.pubsub

        async def create(self, target_jid, target_node=None, config=None, ntype=None):
            await asyncio.sleep(0)
            key = (str(target_jid), target_node)
            if key in self._nodes:
                _error("creating", target_node, "conflict (the node already exists)")
                return None
            self._nodes[key] = {"items": [], "subscribers": set()}
            return target_node

        async def delete(self, target_jid, target_node):
            await asyncio.sleep(0)
            if self._nodes.pop((str(target_jid), target_node), None) is None:
                _error("deleting", target_node, "item-not-found (no such node)")

        async def get_nodes(self, target_jid, target_node=None):
            await asyncio.sleep(0)
            return [node for service, node in self._nodes if service == str(target_jid)]

        async def get_node_subscriptions(self, target_jid, target_node=None):
            await asyncio.sleep(0)
            node = self._nodes.get((str(target_jid), target_node))
            return sorted(node["subscribers"]) if node else []

        async def get_items(self, target_jid, target_node):
            await asyncio.sleep(0)
            node = self._nodes.get((str(target_jid), target_node))
            if node is None:
                _error("retrieving items from", target_node, "item-not-found (no such node)")
                return None
            return list(node["items"])

        async def purge(self, target_jid, target_node):
            await asyncio.sleep(0)
            node = self._nodes.get((str(target_jid), target_node))
            if node is not None:
                node["items"].clear()

        async def subscribe(self, target_jid, target_node, bare=True, *args, **kwargs):
            await asyncio.sleep(0)
            node = self._nodes.get((str(target_jid), target_node))
            if node is None:
                _error("subscribing to", target_node, "item-not-found (no such node)")
                return None
            node["subscribers"].add(self._agent.jid.bare)
            return f"sub-{self._agent.jid.local}-{target_node}"

        async def unsubscribe(self, target_jid, target_node, *args, **kwargs):
            await asyncio.sleep(0)
            node = self._nodes.get((str(target_jid), target_node))
            if node is not None:
                node["subscribers"].discard(self._agent.jid.bare)

        def set_on_item_published(self, callback):
            self._on_published.append(callback)

        def set_on_item_retracted(self, callback):
            self._on_retracted.append(callback)

        async def publish(self, target_jid, target_node, payload, item_id=None, ifrom=None):
            await asyncio.sleep(0)
            service = str(target_jid)
            node = self._nodes.get((service, target_node))
            if node is None:
                _error("publishing to", target_node, "item-not-found (no such node)")
                return None
            if not isinstance(payload, str):
                payload = payload.text
            item_id = item_id or f"item-{len(node['items']) + 1}"
            node["items"].append((item_id, payload))
            loop = asyncio.get_event_loop()
            for bare in sorted(node["subscribers"]):
                subscriber = _runtime.runtime.online.get(bare)
                component = getattr(subscriber, "pubsub", None)
                if component is not None:
                    for callback in component._on_published:
                        loop.call_soon(
                            _call,
                            callback,
                            _event(service, target_node, item_id, payload, ifrom or self._agent.jid.bare),
                        )
            return item_id

        async def retract(self, target_jid, target_node, item_id, notify=False):
            await asyncio.sleep(0)
            node = self._nodes.get((str(target_jid), target_node))
            if node is not None:
                node["items"] = [item for item in node["items"] if item[0] != item_id]

        async def notify(self, target_jid, target_node):
            await asyncio.sleep(0)
