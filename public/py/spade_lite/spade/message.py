from .jid import JID


class MessageBase:
    def __init__(self, to=None, sender=None, body=None, thread=None, metadata=None):
        self._to = self._sender = self._body = self._thread = None
        self.to = to
        self.sender = sender
        self.body = body
        self.thread = thread
        self.metadata = dict(metadata) if metadata else {}

    @property
    def to(self):
        return self._to

    @to.setter
    def to(self, jid):
        if jid is not None and not isinstance(jid, (str, JID)):
            raise TypeError("'to' MUST be a valid JID, str or None")
        self._to = JID(jid) if jid is not None else None

    @property
    def sender(self):
        return self._sender

    @sender.setter
    def sender(self, jid):
        if jid is not None and not isinstance(jid, (str, JID)):
            raise TypeError("'sender' MUST be a valid JID, str or None")
        self._sender = JID(jid) if jid is not None else None

    @property
    def body(self):
        return self._body

    @body.setter
    def body(self, body):
        if body is not None and not isinstance(body, str):
            raise TypeError("'body' MUST be a string")
        self._body = body

    @property
    def thread(self):
        return self._thread

    @thread.setter
    def thread(self, value):
        if value is not None and not isinstance(value, str):
            raise TypeError("'thread' MUST be a string")
        self._thread = value

    def set_metadata(self, key, value):
        if not isinstance(key, str) or not isinstance(value, str):
            raise TypeError("'key' and 'value' of metadata MUST be strings")
        self.metadata[key] = value

    def get_metadata(self, key):
        return self.metadata.get(key)

    def match(self, message):
        """True if `message` has every field that is set on this object."""
        if self.to and message.to != self.to:
            return False
        if self.sender and message.sender != self.sender:
            return False
        if self.body and message.body != self.body:
            return False
        if self.thread and message.thread != self.thread:
            return False
        for key, value in self.metadata.items():
            if message.get_metadata(key) != value:
                return False
        return True

    def __eq__(self, other):
        if not isinstance(other, MessageBase):
            return NotImplemented
        return self.match(other) and other.match(self)

    __hash__ = object.__hash__


class Message(MessageBase):
    def __init__(self, to=None, sender=None, body=None, thread=None, metadata=None):
        # SPADE 4.2: a message without a body has an empty one, as received through XMPP
        super().__init__(to, sender, "" if body is None else body, thread, metadata)

    @property
    def id(self):
        return id(self)

    def make_reply(self):
        """A new message to the sender of this one, keeping thread and metadata."""
        return Message(
            to=self.sender,
            sender=self.to,
            body=self.body,
            thread=self.thread,
            metadata=self.metadata,
        )

    def _copy(self):
        return Message(
            to=str(self.to) if self.to else None,
            sender=str(self.sender) if self.sender else None,
            body=self.body,
            thread=self.thread,
            metadata=self.metadata,
        )

    def __str__(self):
        text = (
            f'<message to="{self.to}" from="{self.sender}" '
            f'thread="{self.thread}" metadata={self.metadata}>'
        )
        if self.body:
            text += "\n" + self.body + "\n"
        return text + "</message>"
