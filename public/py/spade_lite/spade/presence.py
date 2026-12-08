"""Presence: who is online, and who is allowed to know.

The "server" half lives here too: the runtime remembers who is subscribed to
whom and forwards presence updates, as an XMPP server would.
"""

import asyncio
from enum import Enum

from . import _runtime
from .jid import JID


class ContactNotFound(Exception):
    pass


class PresenceNotFound(Exception):
    pass


class PresenceShow(Enum):
    EXTENDED_AWAY = "xa"
    AWAY = "away"
    CHAT = "chat"
    DND = "dnd"
    NONE = "none"


class PresenceType(Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    ERROR = "error"
    PROBE = "probe"
    SUBSCRIBE = "subscribe"
    SUBSCRIBED = "subscribed"
    UNSUBSCRIBE = "unsubscribe"
    UNSUBSCRIBED = "unsubscribed"


class PresenceInfo:
    def __init__(self, presence_type, show, status="", priority=0):
        self.type = presence_type
        self.show = show
        self.status = status
        self.priority = priority

    def is_available(self):
        return self.type == PresenceType.AVAILABLE

    def __eq__(self, other):
        return isinstance(other, PresenceInfo) and (
            self.type,
            self.show,
            self.status,
            self.priority,
        ) == (other.type, other.show, other.status, other.priority)

    def __str__(self):
        return (
            f"PresenceInfo(Type: {self.type}, Show: {self.show}, "
            f"Status: {self.status}, Priority: {self.priority})"
        )

    __repr__ = __str__


class Contact:
    def __init__(self, jid, name, subscription, ask, groups):
        self.jid = jid
        self.name = name
        self.subscription = subscription
        self.ask = ask
        self.groups = groups
        self.current_presence = None
        self.last_presence = None

    def update_presence(self, presence_info):
        if presence_info != self.current_presence:
            self.last_presence = self.current_presence
            self.current_presence = presence_info

    def get_presence(self, resource=None):
        if self.current_presence:
            return self.current_presence
        raise PresenceNotFound(f"No presence information available for contact {self.jid}.")

    def update_subscription(self, subscription, ask):
        self.subscription = subscription
        self.ask = ask

    def is_available(self):
        return self.current_presence is not None and self.current_presence.is_available()

    def is_subscribed(self):
        return self.subscription in ["both", "to"] or self.ask == "subscribe"

    def __str__(self):
        return f"Contact(JID: {self.jid}, Name: {self.name}, Presence: {self.current_presence})"

    __repr__ = __str__


def _later(callback, *args):
    """Deliver like a network would: a moment later, never re-entrantly."""
    asyncio.get_event_loop().call_soon(_call, callback, *args)


def _call(callback, *args):
    """Run a handler; a coroutine handler (async def) is scheduled as a task."""
    result = callback(*args)
    if asyncio.iscoroutine(result):
        task = asyncio.ensure_future(result)
        _runtime.runtime.tasks.add(task)


class PresenceManager:
    def __init__(self, agent, approve_all=False):
        self.contacts = {}
        self.agent = agent
        self.current_presence = None
        self.approve_all = approve_all
        # What the "server" last heard from this agent.
        self._broadcast = PresenceInfo(PresenceType.AVAILABLE, PresenceShow.NONE, "", 0)

    # ---- callbacks: assign your own functions to these ----------------
    def on_subscribe(self, peer_jid):
        pass

    def on_subscribed(self, peer_jid):
        pass

    def on_unsubscribe(self, peer_jid):
        pass

    def on_unsubscribed(self, peer_jid):
        pass

    def on_presence_received(self, presence):
        pass

    def on_available(self, peer_jid, presence_info, last_presence):
        pass

    def on_unavailable(self, peer_jid, presence_info, last_presence):
        pass

    # ---- the agent's own presence -------------------------------------
    def set_presence(
        self,
        presence_type=PresenceType.AVAILABLE,
        show=PresenceShow.CHAT,
        status="",
        priority=0,
    ):
        if not isinstance(presence_type, PresenceType):
            raise TypeError("presence_type must be a PresenceType, e.g. PresenceType.AVAILABLE")
        if not isinstance(show, PresenceShow):
            raise TypeError("show must be a PresenceShow, e.g. PresenceShow.AWAY")
        self.current_presence = PresenceInfo(presence_type, show, status, priority)
        self._broadcast = self.current_presence
        me = self.agent.jid.bare
        for watcher, target in list(_runtime.runtime.subscriptions):
            if target == me:
                _send_presence(me, watcher, self.current_presence)

    def set_available(self):
        self.set_presence(PresenceType.AVAILABLE)

    def set_unavailable(self):
        self.set_presence(PresenceType.UNAVAILABLE, PresenceShow.NONE, None, 0)

    # ---- contacts ------------------------------------------------------
    def _contact(self, jid, subscription="none", ask=""):
        bare = JID(jid).bare
        if bare not in self.contacts:
            self.contacts[bare] = Contact(
                jid=JID(bare), name=bare, subscription=subscription, ask=ask, groups=[]
            )
        return self.contacts[bare]

    def get_contact(self, jid):
        bare = JID(jid).bare
        if bare in self.contacts:
            return self.contacts[bare]
        raise ContactNotFound(f"Contact with JID '{bare}' not found.")

    def get_contact_presence(self, jid, resource=None):
        return self.get_contact(jid).get_presence(resource)

    def get_contacts(self):
        return {jid: c for jid, c in self.contacts.items() if c.is_subscribed()}

    # ---- subscriptions -------------------------------------------------
    def subscribe(self, jid):
        """Ask `jid` for permission to see its presence."""
        contact = self._contact(jid, "to", "subscribe")
        contact.update_subscription(
            "from" if contact.subscription == "from" else "to", "subscribe"
        )
        _send_subscription(self.agent.jid.bare, JID(jid).bare, "subscribe")

    def unsubscribe(self, jid):
        bare = JID(jid).bare
        if bare in self.contacts:
            current = self.contacts[bare].subscription
            if current == "both":
                self.contacts[bare].update_subscription("from", "")
            elif current == "to":
                self.contacts[bare].update_subscription("none", "")
        _runtime.runtime.subscriptions.discard((self.agent.jid.bare, bare))
        _send_subscription(self.agent.jid.bare, bare, "unsubscribe")

    def approve_subscription(self, jid):
        """Let `jid` see this agent's presence."""
        bare = JID(jid).bare
        contact = self._contact(bare)
        contact.update_subscription("both" if contact.subscription == "to" else "from", "")
        me = self.agent.jid.bare
        _runtime.runtime.subscriptions.add((bare, me))
        _send_subscription(me, bare, "subscribed")
        if self.agent.is_alive() or self._broadcast.is_available():
            _send_presence(me, bare, self._broadcast)

    # ---- incoming ------------------------------------------------------
    def _handle_subscription(self, peer, kind):
        contact = self._contact(peer)
        if kind == "subscribe":
            if self.approve_all:
                self.approve_subscription(peer)
            _call(self.on_subscribe, peer)
        elif kind == "subscribed":
            if contact.ask == "subscribe":
                contact.update_subscription(
                    "both" if contact.subscription == "from" else "to", ""
                )
            _call(self.on_subscribed, peer)
        elif kind == "unsubscribe":
            _call(self.on_unsubscribe, peer)
        elif kind == "unsubscribed":
            _call(self.on_unsubscribed, peer)

    def _handle_presence(self, peer, info):
        contact = self._contact(peer)
        contact.update_presence(info)
        if info.type == PresenceType.AVAILABLE:
            _call(self.on_available, peer, info, contact.last_presence)
        elif info.type == PresenceType.UNAVAILABLE:
            _call(self.on_unavailable, peer, info, contact.last_presence)
        _call(self.on_presence_received, info)


def _manager(bare):
    agent = _runtime.runtime.online.get(bare)
    return agent.presence if agent is not None else None


def _send_subscription(sender, to, kind):
    def deliver():
        manager = _manager(to)
        if manager is not None:
            manager._handle_subscription(sender, kind)

    _later(deliver)


def _send_presence(sender, to, info):
    def deliver():
        manager = _manager(to)
        if manager is not None:
            manager._handle_presence(sender, info)

    _later(deliver)
