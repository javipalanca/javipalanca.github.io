"""spade_bdi-lite: BDI agents for the Learn SPADE course.

Mirrors the spade_bdi plugin (BDIAgent and ``agent.bdi``). The AgentSpeak
interpreter underneath is a small teaching subset written for the browser,
not the full interpreter that the real plugin uses.
"""

from .bdi import BDIAgent

__all__ = ["BDIAgent"]
__version__ = "lite"
