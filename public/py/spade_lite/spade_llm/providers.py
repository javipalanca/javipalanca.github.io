import asyncio

from . import _toy_model
from .rag import simple_embeddings


class BaseLLMProvider:
    """The interface every provider implements."""

    async def get_llm_response(self, context, tools=None, conversation_id=None, output_schema=None):
        raise NotImplementedError

    async def get_response(self, context, tools=None):
        return (await self.get_llm_response(context, tools)).get("text")

    async def get_tool_calls(self, context, tools=None):
        return (await self.get_llm_response(context, tools)).get("tool_calls", [])


class LLMProvider(BaseLLMProvider):
    """In the browser: a simulated model. With spade_llm installed: a real one."""

    def __init__(
        self,
        model,
        api_key=None,
        base_url=None,
        temperature=1.0,
        timeout=600.0,
        max_tokens=None,
        num_retries=0,
        **kwargs,
    ):
        if not isinstance(model, str) or not model:
            raise ValueError("LLMProvider needs a model name, such as 'ollama/llama3.1:8b'")
        self.model = model
        self.api_key = api_key
        self.base_url = base_url
        self.temperature = temperature
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.num_retries = num_retries
        self.kwargs = kwargs
        self._calls = 0

    async def get_llm_response(self, context, tools=None, conversation_id=None, output_schema=None):
        if output_schema is not None:
            raise NotImplementedError("Structured output is not available in the browser version")
        await asyncio.sleep(0)
        self._calls += 1
        return _toy_model.respond(context.get_prompt(conversation_id), tools, self._calls)

    async def get_embeddings(self, texts):
        """Word-count vectors: texts are similar when they share words."""
        return await simple_embeddings(texts)


_call_ids = iter(range(1, 1_000_000))


def tool_call(name, arguments=None, /, *, call_id=None, **kwargs):
    """A tool call for ScriptedProvider: tool_call("get_weather", city="Valencia")."""
    return {"id": call_id or f"call_{next(_call_ids)}", "name": name, "arguments": {**(arguments or {}), **kwargs}}


class ScriptedProvider(BaseLLMProvider):
    """Predefined answers instead of a model, for tests and examples.

    Each call takes the next response of the script: a string (the answer), a
    tool_call() or a list of them, or a function (messages, tools) -> response.
    When the script runs out, `default` is used.
    """

    def __init__(self, responses=(), default="OK", stream_delay=0.0):
        self._script = list(responses)
        self.default = default
        self.model = "scripted"
        self.calls = []

    def add_responses(self, *responses):
        self._script.extend(responses)

    async def get_llm_response(self, context, tools=None, conversation_id=None, output_schema=None):
        await asyncio.sleep(0)
        messages = context.get_prompt(conversation_id)
        self.calls.append({"messages": messages, "tools": tools, "conversation_id": conversation_id})
        response = self._script.pop(0) if self._script else self.default
        if callable(response):
            response = response(messages, tools)
            if asyncio.iscoroutine(response):
                response = await response
        if isinstance(response, dict) and "name" in response and "arguments" in response:
            response = [response]
        if isinstance(response, list):
            return {"text": None, "tool_calls": response, "structured": None}
        if isinstance(response, dict):
            return {"text": None, "tool_calls": [], "structured": None, **response}
        return {"text": "" if response is None else str(response), "tool_calls": [], "structured": None}
