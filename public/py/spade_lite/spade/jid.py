class JID:
    """A Jabber ID: ``local@domain`` with an optional ``/resource``."""

    def __init__(self, value):
        text = str(value)
        bare, _, resource = text.partition("/")
        local, at, domain = bare.partition("@")
        if not at or not local or not domain:
            raise ValueError(
                f"{text!r} is not a valid JID: expected something like 'name@server'"
            )
        self.local = local
        self.domain = domain
        self.resource = resource

    # Aliases used by the XMPP libraries SPADE has been built on.
    user = username = node = localpart = property(lambda self: self.local)
    server = host = property(lambda self: self.domain)

    @property
    def bare(self):
        return f"{self.local}@{self.domain}"

    @property
    def full(self):
        return f"{self.bare}/{self.resource}" if self.resource else self.bare

    def __str__(self):
        return self.full

    def __repr__(self):
        return f"JID({self.full!r})"

    def __eq__(self, other):
        if isinstance(other, (JID, str)):
            return str(self) == str(other)
        return NotImplemented

    def __hash__(self):
        return hash(str(self))
