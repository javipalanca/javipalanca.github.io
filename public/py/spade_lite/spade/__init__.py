"""spade-lite: an in-browser stand-in for SPADE, used by the Learn SPADE course.

It mirrors the public API of the real framework (agents, behaviours, messages,
templates, the event bus) so that course code runs unchanged with ``uv add spade``
(SPADE 4.3). The difference is underneath: there is no XMPP server and no
network. Agents live in one event loop and messages are delivered through an
in-memory bus.

Not implemented: the web interface and anything that needs a real XMPP
connection.
"""

from . import agent, barrier, behaviour, events, container, web, fipa_message, message, presence, template  # noqa: F401
from ._runtime import _execute, run, start_agents, wait_until_finished  # noqa: F401
from .barrier import AgentBarrier, Barrier, BarrierBroken, BarrierError, BarrierPass, BarrierTimeout  # noqa: F401

__version__ = "lite"
