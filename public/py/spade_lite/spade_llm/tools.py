"""Tools: LLMTool (low level), @tool / FunctionTool and ToolContext."""

import asyncio
import inspect
import re
import typing

APPROVE_WORDS = {"y", "yes", "ok", "approve", "approved", "accept", "si", "sí", "s", "true", "1"}


class Interrupt(Exception):
    """Raised to pause the conversation until a question is answered."""

    def __init__(self, question, kind="input", to=None, context=None):
        super().__init__(question)
        self.question = question
        self.kind = kind
        self.to = to
        self.context = context

    def format_question(self):
        body = self.question
        if self.context:
            body += f"\n\nContext: {self.context}"
        if self.kind == "approval":
            body += "\n\n(Reply 'yes' to approve or anything else to reject)"
        else:
            body += "\n\n(Please reply to this message to provide your answer)"
        return body


def is_approval(answer):
    return str(answer).strip().lower().rstrip(".!") in APPROVE_WORDS


class LLMTool:
    """A function the model can ask the agent to run (low-level: you write the JSON schema)."""

    accepts_tool_context = False

    def __init__(self, name, description, parameters, func, strict=False):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.func = func
        self.strict = strict
        self.requires_approval = False

    def to_dict(self):
        return {"name": self.name, "description": self.description, "parameters": self.parameters}

    def to_openai_tool(self):
        return {"type": "function", "function": {**self.to_dict(), "strict": self.strict}}

    def needs_approval(self, arguments):
        rule = self.requires_approval
        return bool(rule(**arguments)) if callable(rule) else bool(rule)

    async def execute(self, **kwargs):
        result = self.func(**kwargs)
        if inspect.isawaitable(result):
            result = await result
        return result


class ToolContext:
    """Given to a tool parameter typed ToolContext: the conversation, the agent, a state dict."""

    def __init__(self, agent=None, behaviour=None, conversation_id=None, state=None):
        self.agent = agent
        self.behaviour = behaviour
        self.conversation_id = conversation_id
        self.state = state if state is not None else {}
        self.tool_call_id = ""
        self.tool_name = ""
        self.resume_value = None

    def interrupt(self, question, to=None, context=None):
        """Ask someone a question. The tool runs again when the answer arrives."""
        if self.resume_value is not None:
            value, self.resume_value = self.resume_value, None
            return value
        raise Interrupt(question, to=to, context=context)


_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean", dict: "object"}


def _schema(annotation):
    origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        values = list(typing.get_args(annotation))
        return {"type": _JSON_TYPES.get(type(values[0]), "string"), "enum": values}
    if origin in (list, tuple, set):
        args = typing.get_args(annotation)
        return {"type": "array", "items": _schema(args[0]) if args else {}}
    if origin is typing.Union:
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        return _schema(args[0]) if args else {}
    if annotation in _JSON_TYPES:
        return {"type": _JSON_TYPES[annotation]}
    return {}


def _parse_docstring(doc):
    """The description and the arguments of a Google-style docstring."""
    doc = inspect.cleandoc(doc or "")
    parts = re.split(r"\n\s*(?:Args|Arguments|Parameters):\s*\n", doc, maxsplit=1)
    description = re.split(r"\n\s*(?:Returns|Raises|Example|Examples):", parts[0])[0].strip()
    arguments = {}
    if len(parts) > 1:
        section = re.split(r"\n\s*(?:Returns|Raises|Example|Examples):", parts[1])[0]
        for match in re.finditer(r"^\s*(\w+)(?:\s*\([^)]*\))?\s*:\s*(.+)$", section, re.M):
            arguments[match.group(1)] = match.group(2).strip()
    return description, arguments


def _convert(value, annotation):
    try:
        if annotation is int and not isinstance(value, bool):
            return int(value)
        if annotation is float:
            return float(value)
        if annotation is str:
            return str(value)
    except (TypeError, ValueError):
        raise ValueError(f"{value!r} is not a valid {annotation.__name__}")
    return value


class FunctionTool(LLMTool):
    """A tool built from a Python function: its schema comes from the type hints and the docstring."""

    def __init__(self, func, name=None, description=None, strict=False, requires_approval=False):
        hints = typing.get_type_hints(func)
        doc_description, doc_arguments = _parse_docstring(func.__doc__)
        properties, required = {}, []
        self._context_parameter = None
        self._types = {}
        for parameter in inspect.signature(func).parameters.values():
            annotation = hints.get(parameter.name, inspect.Parameter.empty)
            if annotation is ToolContext:
                self._context_parameter = parameter.name
                continue
            prop = _schema(annotation) if annotation is not inspect.Parameter.empty else {}
            if parameter.name in doc_arguments:
                prop["description"] = doc_arguments[parameter.name]
            if parameter.default is inspect.Parameter.empty:
                required.append(parameter.name)
            else:
                prop["default"] = parameter.default
            properties[parameter.name] = prop
            self._types[parameter.name] = annotation
        super().__init__(
            name=name or func.__name__,
            description=description or doc_description or f"The function {func.__name__}",
            parameters={"type": "object", "properties": properties, "required": required},
            func=func,
            strict=strict,
        )
        self.accepts_tool_context = self._context_parameter is not None
        self.requires_approval = requires_approval
        self.__doc__ = func.__doc__

    async def execute(self, _tool_context=None, **kwargs):
        missing = [name for name in self.parameters["required"] if name not in kwargs]
        if missing:
            raise ValueError(f"missing arguments: {', '.join(missing)}")
        arguments = {name: _convert(value, self._types.get(name)) for name, value in kwargs.items()}
        if self._context_parameter:
            arguments[self._context_parameter] = _tool_context or ToolContext()
        return await super().execute(**arguments)

    def __call__(self, *args, **kwargs):
        """The decorated function can still be called as a normal function."""
        return self.func(*args, **kwargs)


def tool(func=None, *, name=None, description=None, strict=False, requires_approval=False):
    """Turn a function into a tool: @tool, or @tool(requires_approval=True)."""

    def decorate(function):
        return FunctionTool(
            function, name=name, description=description, strict=strict, requires_approval=requires_approval
        )

    return decorate(func) if func is not None else decorate


def __getattr__(name):
    if name in {"RetrievalTool", "HumanInTheLoopTool"}:
        from . import extras

        return getattr(extras, name)
    raise AttributeError(f"module 'spade_llm.tools' has no attribute {name!r}")
