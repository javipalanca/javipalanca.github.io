"""The gateway agent and the MCP server of SPADE-LLM (spade_llm.protocols).

Here the MCP server only lists its tools: there is no MCP client in the browser.
A2A (spade_llm.protocols.a2a) is not available in the browser.
"""

import asyncio
import math
import re
import uuid
from types import SimpleNamespace

from spade.agent import Agent
from spade.behaviour import CyclicBehaviour
from spade.message import Message

from .multiagent import AgentCard, bare, find_cards

_BROWSER_ONLY = "is part of SPADE-LLM but is not available in the browser version used by this course"


def request_thread(conversation_id, to):
    if conversation_id:
        return f"{conversation_id}:{bare(to)}"
    return f"request-{uuid.uuid4().hex[:12]}"


class GatewayAgent(Agent):
    """The bridge between XMPP agents and clients that do not speak XMPP (MCP, A2A)."""

    def __init__(self, jid, password, timeout=120.0, verify_security=False, **kwargs):
        super().__init__(jid, password, verify_security=verify_security, **kwargs)
        self.timeout = timeout
        self._waiting = {}  # thread -> future of the answer

    class _Receive(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=math.inf)
            if msg:
                future = self.agent._waiting.pop(msg.thread, None)
                if future is not None and not future.done():
                    future.set_result(msg)

    async def setup(self):
        self.add_behaviour(self._Receive())

    async def ask(self, to, body, conversation_id=None, timeout=None):
        """Send a message to an agent and wait for its answer (None if it does not arrive in time)."""
        if not self.is_alive():
            raise RuntimeError("The gateway is not running: start it first")
        thread = request_thread(conversation_id, to)
        future = asyncio.get_running_loop().create_future()
        self._waiting[thread] = future
        msg = Message(to=str(to), body=body, thread=thread)
        msg.set_metadata("message_type", "llm")
        msg.set_metadata("performative", "request")
        await self.send(msg)
        try:
            reply = await asyncio.wait_for(future, self.timeout if timeout is None else timeout)
        except asyncio.TimeoutError:
            self._waiting.pop(thread, None)
            return None
        return reply.body or ""

    async def find_agents(self, query=None, skill=None):
        await asyncio.sleep(0)
        return find_cards(query, skill)


def _tool_description(card):
    text = f"Ask the agent {card.jid} and get its answer."
    if card.description:
        text = f"{card.description} ({text})"
    if card.skills:
        text += " Skills: " + ", ".join(card.skills) + "."
    return text


class _MCPServer:
    def __init__(self, tools):
        self._tools = tools

    async def list_tools(self):
        return list(self._tools)


def create_mcp_server(gateway, agents=None, directory=False, name="spade-llm", timeout=None, instructions=None):
    """An MCP server whose tools are SPADE agents: ask_<agent>(message, conversation_id)."""
    if isinstance(agents, dict):
        cards = [AgentCard(jid, description=description or "") for jid, description in agents.items()]
    else:
        cards = [a if isinstance(a, AgentCard) else AgentCard(a) for a in agents or []]
    schema = {
        "type": "object",
        "properties": {"message": {"type": "string"}, "conversation_id": {"type": "string"}},
        "required": ["message"],
    }
    tools = [
        SimpleNamespace(name="ask_" + re.sub(r"\W", "_", card.jid.split("@", 1)[0]),
                        description=_tool_description(card), inputSchema=schema)
        for card in cards
    ]
    if directory:
        tools += [
            SimpleNamespace(name="find_agents", description="Find agents in the directory.", inputSchema={}),
            SimpleNamespace(name="ask_agent", description="Ask an agent of the directory.", inputSchema={}),
        ]
    return _MCPServer(tools)


async def run_mcp_server(server, transport="stdio", host="127.0.0.1", port=8000):
    raise NotImplementedError(f"run_mcp_server {_BROWSER_ONLY}")
