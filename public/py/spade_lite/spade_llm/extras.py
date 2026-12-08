"""RetrievalAgent, RetrievalTool and HumanInTheLoopTool."""

import json

from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, OneShotBehaviour
from spade.message import Message
from spade.template import Template

from .tools import LLMTool

_query_counter = 0


class RetrievalBehaviour(CyclicBehaviour):
    def __init__(self, retriever, reply_to=None, default_k=4, on_retrieval_complete=None):
        super().__init__()
        self.retriever = retriever
        self.reply_to = reply_to
        self.default_k = default_k
        self.on_retrieval_complete = on_retrieval_complete

    async def run(self):
        msg = await self.receive(timeout=10)
        if not msg:
            return
        try:
            data = json.loads(msg.body)
            if not isinstance(data, dict):
                data = {"query": msg.body}
        except (json.JSONDecodeError, ValueError, TypeError):
            data = {"query": msg.body}
        query = data.get("query")
        results = await self.retriever.retrieve(query, data.get("k", self.default_k))
        reply = Message(to=self.reply_to or str(msg.sender))
        reply.thread = msg.thread
        reply.body = json.dumps(
            {"documents": [{"content": d.content, "metadata": d.metadata} for d in results]}, indent=2
        )
        reply.set_metadata("message_type", "retrieval_response")
        reply.set_metadata("query", str(query))
        reply.set_metadata("num_results", str(len(results)))
        await self.send(reply)
        if self.on_retrieval_complete:
            self.on_retrieval_complete(query, results)


class RetrievalAgent(Agent):
    """An agent that owns a knowledge base and answers search queries."""

    def __init__(self, jid, password, retriever, reply_to=None, default_k=4,
                 on_retrieval_complete=None, verify_security=False):
        super().__init__(jid, password, verify_security=verify_security)
        self.retriever = retriever
        self.retrieval_behaviour = RetrievalBehaviour(retriever, reply_to, default_k, on_retrieval_complete)

    async def setup(self):
        template = Template()
        template.set_metadata("message_type", "retrieval")
        self.add_behaviour(self.retrieval_behaviour, template)


class _Ask(OneShotBehaviour):
    def __init__(self, message, timeout):
        super().__init__()
        self.message = message
        self.timeout = timeout
        self.response = None

    async def run(self):
        await self.send(self.message)
        self.response = await self.receive(timeout=self.timeout)


class RetrievalTool(LLMTool):
    """Lets a model search the knowledge base of a RetrievalAgent."""

    def __init__(self, retrieval_agent_jid, agent_instance=None, default_k=4, timeout=30,
                 name="retrieve_documents", description=None):
        if not 1 <= default_k <= 20:
            raise ValueError(f"default_k must be between 1 and 20, but got {default_k}")
        self.retrieval_agent_jid = retrieval_agent_jid
        self.agent_instance = agent_instance
        self.default_k = default_k
        self.timeout = timeout
        super().__init__(
            name=name,
            description=description
            or "Retrieve relevant documents from the knowledge base by querying the Retrieval Agent.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The search query."},
                    "k": {"type": "integer", "description": "Number of documents to retrieve"},
                },
                "required": ["query"],
            },
            func=self._retrieve_documents,
        )

    def set_agent(self, agent_instance):
        self.agent_instance = agent_instance

    async def _retrieve_documents(self, query, k=None, filters=None):
        if not self.agent_instance:
            return json.dumps({"error": "RetrievalTool not properly initialized with agent instance"})
        msg = Message(to=self.retrieval_agent_jid)
        msg.body = json.dumps({"query": query, "k": k if k is not None else self.default_k})
        msg.set_metadata("message_type", "retrieval")
        template = Template()
        template.set_metadata("message_type", "retrieval_response")
        ask = _Ask(msg, self.timeout)
        self.agent_instance.add_behaviour(ask, template)
        await ask.join()
        if ask.response is None:
            return json.dumps(
                {"error": f"Timeout waiting for response from Retrieval Agent (waited {self.timeout}s)"}
            )
        documents = json.loads(ask.response.body).get("documents", [])
        if not documents:
            return json.dumps({"message": "No documents found matching your query."})
        for rank, document in enumerate(documents, 1):
            document["rank"] = rank
        return json.dumps({"documents": documents}, indent=2)


class HumanInTheLoopTool(LLMTool):
    """Lets a model put a question to a person and wait for the answer."""

    def __init__(self, human_expert_jid, timeout=300.0, name="ask_human_expert", description=None, persistent=False):
        self.human_jid = human_expert_jid
        self.timeout = timeout
        self._agent = None
        super().__init__(
            name=name,
            description=description
            or (
                "Ask a human expert for help when you need clarification, additional "
                "information, or human judgment. Use this when you're unsure about "
                "something or need real-world context."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "The specific question to ask the human expert"},
                    "context": {"type": "string", "description": "Additional context"},
                },
                "required": ["question"],
            },
            func=self._ask_human,
        )

    def set_agent(self, agent):
        self._agent = agent

    async def _ask_human(self, question, context=None):
        global _query_counter
        if not self._agent:
            return "Error: This tool is not properly configured. No agent assigned."
        _query_counter += 1
        query_id = f"q{_query_counter}"
        msg = Message(to=self.human_jid)
        msg.body = f"[Query {query_id}] {question}"
        if context:
            msg.body += f"\n\nContext: {context}"
        msg.body += "\n\n(Please reply to this message to provide your answer)"
        msg.thread = query_id
        msg.set_metadata("type", "human_query")
        msg.set_metadata("query_id", query_id)
        template = Template()
        template.thread = query_id
        ask = _Ask(msg, self.timeout)
        self._agent.add_behaviour(ask, template)
        await ask.join()
        if ask.response is not None and ask.response.body:
            return ask.response.body
        return (
            f"Timeout: The human expert did not respond within {self.timeout} seconds. "
            "Please try again later or proceed without human input."
        )


class AgentTool(LLMTool):
    """Another agent as a tool: the model asks it, and its answer is the result."""

    accepts_tool_context = True

    def __init__(self, jid, name=None, description=None, timeout=60.0, keep_context=True):
        self.jid = str(jid)
        self.timeout = timeout
        self.keep_context = keep_context
        local = self.jid.split("@", 1)[0]
        text = f"Ask the agent {self.jid} and get its answer."
        if description:
            text = f"{description} ({text})"
        super().__init__(
            name=name or "ask_" + "".join(c if c.isalnum() else "_" for c in local),
            description=text,
            parameters={
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "The request for the agent, with all the information it needs",
                    }
                },
                "required": ["message"],
            },
            func=self._ask,
        )

    async def _ask(self, message, _tool_context=None):
        behaviour = getattr(_tool_context, "behaviour", None)
        if behaviour is None or not hasattr(behaviour, "ask_agent"):
            return f"Error: {self.name} can only be used by an LLMAgent"
        conversation_id = _tool_context.conversation_id if self.keep_context else None
        answer = await behaviour.ask_agent(self.jid, message, conversation_id=conversation_id, timeout=self.timeout)
        if answer is None:
            return f"Error: {self.jid} did not answer within {self.timeout} seconds"
        return answer

    async def execute(self, _tool_context=None, **kwargs):
        return await self._ask(_tool_context=_tool_context, **kwargs)
