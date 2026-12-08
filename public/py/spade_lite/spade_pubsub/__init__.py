"""spade_pubsub-lite: publish-subscribe for the Learn SPADE course.

Mirrors the spade_pubsub plugin (PubSubMixin and ``agent.pubsub``). The pubsub
service that an XMPP server would provide is simulated in memory.
"""

from .pubsub import PubSubMixin

__all__ = ["PubSubMixin"]
__version__ = "lite"
