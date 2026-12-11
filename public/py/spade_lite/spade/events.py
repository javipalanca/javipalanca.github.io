"""The event bus of an agent (spade.events in SPADE 4.3), in memory.

Everything the agent does is published in ``agent.events``: the messages it sends and
receives (and the ones no behaviour matched), and the life of its behaviours and
finite-state machines. Your own code can publish events too::

    self.agent.events.publish("market.deal", price=42)
"""

import asyncio
import datetime
import heapq
import itertools
from collections import Counter, deque


class EventKind:
    """The kinds of the events published by SPADE (an application may add others)."""

    AGENT_STARTED = "agent.started"
    AGENT_STOPPED = "agent.stopped"
    MESSAGE_SENT = "message.sent"
    MESSAGE_RECEIVED = "message.received"
    MESSAGE_UNMATCHED = "message.unmatched"
    BEHAVIOUR_ADDED = "behaviour.added"
    BEHAVIOUR_STARTED = "behaviour.started"
    BEHAVIOUR_ENDED = "behaviour.ended"
    BEHAVIOUR_REMOVED = "behaviour.removed"
    FSM_STATE = "behaviour.fsm.state"
    FSM_TRANSITION = "behaviour.fsm.transition"
    PRESENCE_CHANGED = "presence.changed"
    PRESENCE_OWN = "presence.own"
    PRESENCE_SUBSCRIPTION = "presence.subscription"
    PRESENCE_ROSTER = "presence.roster"


def message_to_dict(msg):
    return {
        "to": str(msg.to) if msg.to is not None else None,
        "sender": str(msg.sender) if msg.sender else None,
        "body": msg.body,
        "thread": msg.thread,
        "metadata": dict(msg.metadata),
    }


def behaviour_ref(behaviour):
    """How an event names a behaviour: its id, its name and its class."""
    return {"id": behaviour.id, "name": str(behaviour), "class": type(behaviour).__name__}


class Event:
    __slots__ = ("id", "time", "kind", "data", "message")

    def __init__(self, id, kind, data, message=None, time=None):
        self.id = id
        self.time = time if time is not None else datetime.datetime.now()
        self.kind = kind
        self.data = data
        self.message = message

    def to_dict(self):
        """The event as a dict that can be sent as JSON."""
        data = dict(self.data)
        if self.message is not None:
            data["message"] = message_to_dict(self.message)
        return {"id": self.id, "time": self.time.isoformat(), "kind": self.kind, "data": data}

    def matches(self, kinds):
        """Whether the event is of one of these kinds ("message" is any message.* event)."""
        if not kinds:
            return True
        return any(self.kind == k or self.kind.startswith(k + ".") for k in kinds)

    def __repr__(self):
        return f"Event({self.id}, {self.kind!r}, {self.data!r})"


class Subscription:
    """The new events of a bus, as they are published (``async for event in ...``)."""

    _CLOSE = object()

    def __init__(self, bus, kinds, maxsize):
        self.bus = bus
        self.kinds = tuple(kinds) if kinds else None
        self.queue = asyncio.Queue(maxsize=maxsize)
        self.closed = False
        self.overflowed = False

    def _push(self, event):
        if self.closed or not event.matches(self.kinds):
            return
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            self.overflowed = True
            self.close()

    def close(self):
        """Stops receiving events: the reader gets no more of them."""
        if self.closed:
            return
        self.closed = True
        self.bus._subscriptions.discard(self)
        try:
            self.queue.put_nowait(self._CLOSE)
        except asyncio.QueueFull:
            self.queue.get_nowait()
            self.queue.put_nowait(self._CLOSE)

    async def get(self, timeout=None):
        """The next event, waiting at most ``timeout`` seconds (None if none came)."""
        if self.closed and self.queue.empty():
            return None
        try:
            item = await asyncio.wait_for(self.queue.get(), timeout)
        except (asyncio.TimeoutError, TimeoutError):
            return None
        return None if item is self._CLOSE else item

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        while True:
            event = await self.get()
            if event is None:
                return
            yield event

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class EventBus:
    """The last ``size`` events of each family (the first part of their kind) are kept."""

    def __init__(self, size=5000):
        self._size = size
        self._store = {}
        self._ids = itertools.count(1)
        self._subscriptions = set()
        self._listeners = []
        self.counts = Counter()  # how many events of each kind were published
        self.last_id = 0

    @property
    def size(self):
        return self._size

    def __len__(self):
        return sum(len(events) for events in self._store.values())

    def publish(self, kind, message=None, **data):
        """Publishes an event: it is kept and sent to every subscription and listener."""
        self.last_id = next(self._ids)
        event = Event(self.last_id, kind, data, message=message)
        family = kind.split(".", 1)[0]
        self._store.setdefault(family, deque(maxlen=self._size)).append(event)
        self.counts[kind] += 1
        for subscription in tuple(self._subscriptions):
            subscription._push(event)
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception as exc:  # a listener must not break the agent
                print(f"Error in event listener {listener!r}: {exc!r}")
        return event

    def list(self, since=None, kinds=None, limit=None, where=None, each=None):
        """The events kept, oldest first (filtered like in SPADE)."""
        stores = list(self._store.values())
        if kinds:
            kinds = tuple(kinds)
            families = {k.split(".", 1)[0] for k in kinds}
            stores = [self._store[f] for f in families if f in self._store]

        def select(events):
            if since:
                events = (e for e in events if e.id > since)
            if kinds:
                events = (e for e in events if e.matches(kinds))
            if where is not None:
                events = filter(where, events)
            return events

        if each is not None:
            parts = [list(select(s))[-each:] if each > 0 else [] for s in stores]
            events = heapq.merge(*parts, key=lambda e: e.id)
        else:
            events = select(heapq.merge(*stores, key=lambda e: e.id))
        result = list(events)
        if limit is not None:
            result = result[-limit:] if limit > 0 else []
        return result

    def subscribe(self, kinds=None, maxsize=1000):
        """Follows the new events (of these kinds, or of every kind)."""
        subscription = Subscription(self, kinds, maxsize)
        self._subscriptions.add(subscription)
        return subscription

    def add_listener(self, listener):
        """Runs ``listener(event)`` (a function, not a coroutine) for each new event."""
        self._listeners.append(listener)

    def remove_listener(self, listener):
        self._listeners.remove(listener)

    def close_subscriptions(self):
        for subscription in tuple(self._subscriptions):
            subscription.close()

    def reset(self):
        """Forgets the events kept (and the counts); the ids keep increasing."""
        self._store.clear()
        self.counts.clear()

    def behaviour_event(self, kind, behaviour, **data):
        return self.publish(kind, behaviour=behaviour_ref(behaviour), **data)
