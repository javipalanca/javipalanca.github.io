"""spade_llm-lite: an in-browser stand-in for SPADE-LLM, used by Learn SPADE.

It mirrors the public API of the real package (LLMAgent, LLMProvider, LLMTool,
guardrails, context management) so that course code runs unchanged with
``uv add spade_llm``. The difference is the model: here ``LLMProvider``
does not call a language model. It answers with a small, deterministic,
rule-based *simulated model* (see ``_toy_model.py``).

It follows SPADE-LLM 0.5.0, including the llm.* events of the agent (agent.events),
the usage of tokens (estimated: one per word) and the pending questions of tools. MCP servers and the vector store are simulated
(see mcp.py and rag.py). Handoffs work, and the directory of agents is shared by the agents of the page.
Not implemented: workflows, discovery_tools,
CoordinatorAgent, hooks, persistence, streaming, the web interface, structured output and anything
else that needs a network or a file system.
"""

from .agent import LLMAgent
from .behaviour import LLMBehaviour, PendingInterrupt, Usage
from .context import ContextManager
from .guardrails import (
    CompositeGuardrail,
    CustomFunctionGuardrail,
    Guardrail,
    GuardrailAction,
    GuardrailResult,
    InputGuardrail,
    KeywordGuardrail,
    OutputGuardrail,
    RegexGuardrail,
)
from . import rag
from .agent import ChatAgent
from .extras import AgentTool, HumanInTheLoopTool, RetrievalAgent, RetrievalBehaviour, RetrievalTool
from .providers import LLMProvider, ScriptedProvider, tool_call
from .multiagent import AgentCard, Handoff, HandoffTool
from .routing import RoutingFunction, RoutingResponse
from .tools import FunctionTool, Interrupt, LLMTool, ToolContext, tool

__version__ = "lite"


_NOT_HERE = {
    "CoordinatorAgent", "LLMGuardrail", "AgentInteractionMemory", "AgentMemoryTool",
    "AgentDirectory", "discovery_tools",
    "Workflow", "WorkflowAgent", "AgentStep", "FunctionStep", "HumanStep", "Sequential",
    "Parallel", "Loop", "Route", "AgentHooks", "CallbackContext", "ModelRequest",
    "ConversationStore", "InMemoryConversationStore", "SQLiteConversationStore",
    "RedisConversationStore", "LangChainToolAdapter", "ReadyForStructuredOutputTool",
}


def __getattr__(name):
    if name in _NOT_HERE:
        raise ImportError(
            f"spade_llm.{name} is part of SPADE-LLM but is not available in the "
            "browser version used by this course. Install spade_llm to use it."
        )
    raise AttributeError(f"module 'spade_llm' has no attribute {name!r}")
