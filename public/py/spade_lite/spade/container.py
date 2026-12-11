"""The container: the agents of this process (``Container()`` is always the same one).

Here every agent lives in the same program, so every message goes from one agent to the other
through the container. Listeners hear agents arriving and leaving; message hooks see every
message sent and received (``on_send(msg, sender)``, ``on_receive(msg, behaviour)``).
"""

import logging

from . import _runtime

logger = logging.getLogger("spade.Container")


class Container:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._listeners = []
            cls._instance._message_hooks = []
        return cls._instance

    @property
    def agents(self):
        """The agents of the process that are running."""
        return list(_runtime.runtime.online.values())

    def has_agent(self, jid):
        return str(jid).split("/")[0] in _runtime.runtime.online

    def get_agent(self, jid):
        """The agent with this JID. Raises KeyError if it is not running in this process."""
        return _runtime.runtime.online[str(jid).split("/")[0]]

    def add_listener(self, listener):
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_listener(self, listener):
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _notify(self, agent, registered):
        for listener in tuple(self._listeners):
            try:
                listener(agent, registered)
            except Exception:  # a listener must not break the agent
                logger.exception("Error in container listener %s", listener)

    def add_message_hook(self, hook):
        if hook not in self._message_hooks:
            self._message_hooks.append(hook)

    def remove_message_hook(self, hook):
        if hook in self._message_hooks:
            self._message_hooks.remove(hook)

    def _hook_send(self, msg, sender):
        for hook in tuple(self._message_hooks):
            try:
                hook.on_send(msg, sender)
            except Exception:
                logger.exception("Error in message hook %s", hook)

    def _hook_receive(self, msg, behaviour):
        for hook in tuple(self._message_hooks):
            try:
                hook.on_receive(msg, behaviour)
            except Exception:
                logger.exception("Error in message hook %s", hook)
