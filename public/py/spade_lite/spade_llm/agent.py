import asyncio
import math
import sys
import uuid

from spade.agent import Agent
from spade.behaviour import CyclicBehaviour
from spade.message import Message
from spade.template import Template

from .behaviour import LLMBehaviour
from .context import ContextManager
from .mcp import get_all_mcp_tools
from .multiagent import DIRECTORY, HANDOFF_FROM, AgentCard, bare, find_cards
from .providers import BaseLLMProvider
from .tools import LLMTool

_BROWSER_ONLY = "is part of SPADE-LLM but is not available in the browser version used by this course"


class LLMAgent(Agent):
    """A SPADE agent that answers its messages with a language model."""

    def __init__(
        self,
        jid,
        password,
        provider,
        reply_to=None,
        routing_function=None,
        system_prompt=None,
        context_management=None,
        mcp_servers=None,
        tools=None,
        termination_markers=None,
        max_interactions_per_conversation=None,
        on_conversation_end=None,
        input_guardrails=None,
        output_guardrails=None,
        on_guardrail_trigger=None,
        interaction_memory=False,
        agent_base_memory=False,
        output_schema=None,
        max_tool_iterations=20,
        interrupt_to=None,
        description=None,
        skills=None,
        directory=False,
        verify_security=False,
        **kwargs,
    ):
        agent_kwargs = {k: kwargs.pop(k) for k in ("port",) if k in kwargs}
        super().__init__(jid, password, verify_security=verify_security, **agent_kwargs)
        self.description = description
        self.skills = skills or []
        self.directory = directory
        if not isinstance(provider, BaseLLMProvider):
            raise TypeError("provider must be an LLMProvider, as in LLMProvider(model=...)")
        for name, value in (
            ("interaction_memory", interaction_memory),
            ("agent_base_memory", agent_base_memory),
            ("output_schema", output_schema),
        ):
            if value:
                raise NotImplementedError(f"{name} {_BROWSER_ONLY}")
        for tool in tools or []:
            if not isinstance(tool, LLMTool):
                raise TypeError("tools must be a list of LLMTool objects")

        self.mcp_servers = list(mcp_servers or [])
        self.provider = provider
        self.context = ContextManager(
            system_prompt=system_prompt, context_management=context_management
        )
        self.context_management = context_management
        self.reply_to = reply_to
        self.routing_function = routing_function
        self.tools = list(tools or [])
        for tool in self.tools:
            self._bind(tool)
        self.input_guardrails = list(input_guardrails or [])
        self.output_guardrails = list(output_guardrails or [])
        self.on_guardrail_trigger = on_guardrail_trigger

        self.llm_behaviour = LLMBehaviour(
            llm_provider=provider,
            reply_to=reply_to,
            routing_function=routing_function,
            context_manager=self.context,
            termination_markers=termination_markers,
            max_interactions_per_conversation=max_interactions_per_conversation,
            on_conversation_end=on_conversation_end,
            tools=self.tools,
            input_guardrails=self.input_guardrails,
            output_guardrails=self.output_guardrails,
            on_guardrail_trigger=on_guardrail_trigger,
            max_tool_iterations=max_tool_iterations,
            interrupt_to=interrupt_to,
        )

    def _bind(self, tool):
        if callable(getattr(tool, "set_agent", None)):
            tool.set_agent(self)

    async def setup(self):
        if self.mcp_servers:
            try:
                for tool in await get_all_mcp_tools(self.mcp_servers):
                    self.add_tool(tool)
            except Exception as exc:
                print(f"Error setting up MCP tools: {exc}", file=sys.stderr)
        # Only messages labelled for the model reach the LLM behaviour.
        template = Template()
        template.set_metadata("message_type", "llm")
        self.add_behaviour(self.llm_behaviour, template)
        if self.directory:
            await self.publish_card()

    def card(self):
        """The card of the agent: its JID, description, skills and tools."""
        return AgentCard(
            jid=bare(self.jid),
            description=self.description,
            skills=list(self.skills),
            tools=[{"name": tool.name, "description": tool.description} for tool in self.tools],
        )

    async def publish_card(self):
        """Publish (or update) the card of the agent in the directory of agents."""
        DIRECTORY[bare(self.jid)] = self.card()
        return True

    async def find_agents(self, query=None, skill=None):
        """The cards of the directory that match a search: all the words of query, or a skill."""
        await asyncio.sleep(0)
        return find_cards(query, skill)

    async def stop(self, timeout=5.0):
        if self.directory:
            DIRECTORY.pop(bare(self.jid), None)
        await super().stop(timeout=timeout)

    def add_tool(self, tool):
        self._bind(tool)
        self.llm_behaviour.register_tool(tool)

    def get_tools(self):
        return self.tools

    def add_input_guardrail(self, guardrail):
        self.llm_behaviour.add_input_guardrail(guardrail)

    def add_output_guardrail(self, guardrail):
        self.llm_behaviour.add_output_guardrail(guardrail)

    def reset_conversation(self, conversation_id):
        return self.llm_behaviour.reset_conversation(conversation_id)

    def get_conversation_state(self, conversation_id):
        return self.llm_behaviour.get_conversation_state(conversation_id)

    async def ask_agent(self, jid, message, timeout=60.0):
        """Ask another agent from code and wait for its answer (None if it does not come)."""
        return await self.llm_behaviour.ask_agent(jid, message, timeout=timeout)

    def get_usage(self, conversation_id=None):
        return self.llm_behaviour.get_usage(conversation_id)

    def get_pending_interrupts(self, conversation_id=None):
        return self.llm_behaviour.get_pending_interrupts(conversation_id)

    def get_context_stats(self, conversation_id=None):
        return self.context.get_context_stats(conversation_id)

    def update_context_management(self, new_context_management):
        self.context_management = new_context_management
        self.context.update_context_management(new_context_management)


def _new_thread():
    return f"chat-{uuid.uuid4().hex[:12]}"


class ChatAgent(Agent):
    """An agent for a person: it sends what they write to an LLM agent and shows the answers.

    All the messages of a session belong to one conversation (one thread), so the
    agent it talks to remembers what was said. new_conversation() starts another.
    """

    def __init__(
        self,
        jid,
        password,
        target_agent_jid,
        display_callback=None,
        on_message_sent=None,
        on_message_received=None,
        on_stream_chunk=None,
        verbose=False,
        thread=None,
        verify_security=False,
        **kwargs,
    ):
        super().__init__(jid, password, verify_security=verify_security, **kwargs)
        self.target_agent_jid = target_agent_jid
        self.display_callback = display_callback
        self.on_message_sent = on_message_sent
        self.on_message_received = on_message_received
        self.verbose = verbose
        self.thread = thread or _new_thread()
        self.last_response = None
        self.pending_question = None  # (sender, thread) of a question waiting for an answer
        self._response_event = asyncio.Event()
        self._response_event.set()

    class ReceiveBehaviour(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=math.inf)
            if msg:
                self.agent._handle_response(msg)

    async def setup(self):
        self.add_behaviour(self.ReceiveBehaviour())

    def new_conversation(self, thread=None):
        """Start a new conversation with the target agent: it forgets the previous one."""
        self.thread = thread or _new_thread()
        self.pending_question = None
        return self.thread

    def _build_message(self, text):
        if self.pending_question:
            to, thread = self.pending_question
            self.pending_question = None
        else:
            to, thread = self.target_agent_jid, self.thread
        msg = Message(to=str(to), body=text, thread=thread)
        msg.set_metadata("performative", "request")
        msg.set_metadata("message_type", "llm")
        return msg

    async def send_message_async(self, message):
        self._response_event.clear()
        msg = self._build_message(message)
        await self.send(msg)
        if self.on_message_sent:
            self.on_message_sent(message, str(msg.to))

    def send_message(self, message):
        self._response_event.clear()
        task = asyncio.ensure_future(self.send_message_async(message))
        return task

    async def ask(self, message, timeout=120.0):
        """Send a message and wait for the answer (or for a question of the agent)."""
        await self.send_message_async(message)
        if not await self.wait_for_response(timeout):
            return None
        return self.last_response.body if self.last_response else None

    async def wait_for_response(self, timeout=120.0):
        try:
            await asyncio.wait_for(self._response_event.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def is_waiting_response(self):
        return not self._response_event.is_set()

    def _handle_response(self, msg):
        sender = str(msg.sender)
        message_type = msg.get_metadata("message_type")
        if msg.get_metadata(HANDOFF_FROM) and msg.thread == self.thread:
            self.target_agent_jid = bare(sender)   # the conversation was transferred
        if message_type == "interrupt":
            self.pending_question = (sender, msg.thread)
        if self.display_callback:
            self.display_callback(msg.body, sender)
        elif message_type == "interrupt":
            print(f"\nQuestion from {msg.sender}: {msg.body}")
        else:
            print(f"\nResponse from {msg.sender}: '{msg.body}'")
        self.last_response = msg
        self._response_event.set()
        if self.on_message_received:
            self.on_message_received(msg.body, sender)
