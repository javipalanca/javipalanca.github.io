"""The simulated model behind LLMProvider in the browser.

It is NOT a language model. It is a handful of fixed rules, chosen so that the
course's examples behave the way a real model typically would:

1. Tools. If the last user message shares a word with a tool's name or
   description, it asks for that tool, filling the parameters with the numbers,
   quoted texts and capitalised names it finds in the message. If it cannot
   fill a required parameter it does not call the tool. Once the tool has run,
   it answers with the tool's result (for a document search: the best match).
2. Memory. "My X is Y" is remembered only as part of the conversation it is
   shown: "What is my X?" is answered from earlier messages in the prompt.
3. Persona. "Who are you?" is answered from a "You are ..." system prompt.
4. Style. A system prompt that asks for uppercase gets uppercase, and one that
   asks to rewrite, repeat or forward the message gets the message itself.
5. Otherwise it repeats what it was told: "You said: ...".
"""

import json
import re

_STOP = {
    "a", "an", "the", "of", "for", "to", "and", "or", "in", "on", "at", "is", "are",
    "it", "be", "by", "with", "from", "get", "set", "this", "that", "given", "two",
    "tool", "use", "used", "return", "returns", "current", "some", "any", "what",
    "how", "you", "your", "can", "please", "me", "my",
}


# String parameters that a model would fill with the user's whole request.
_WHOLE_MESSAGE = {"question", "query", "text", "message", "prompt", "request"}


def _words(text):
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z]+", text.lower())]


def _keywords(tool):
    words = _words(tool.name.replace("_", " ")) + _words(tool.description or "")
    return {w for w in words if w not in _STOP and len(w) > 2}


def _names(text):
    """Capitalised words that do not simply start a sentence."""
    found = []
    for match in re.finditer(r"[A-Z][\w-]*(?: [A-Z][\w-]*)*", text):
        before = text[: match.start()].rstrip()
        if before and before[-1] not in ".!?":
            found.append(match.group())
    return found


def _arguments(tool, text):
    schema = tool.parameters or {}
    properties = schema.get("properties", {})
    numbers = re.findall(r"-?\d+(?:\.\d+)?", text)
    quoted = [a or b for a, b in re.findall(r'"([^"]+)"|\'([^\']+)\'', text)]
    names = _names(text)
    args = {}
    for name, spec in properties.items():
        kind = spec.get("type", "string")
        if kind in ("number", "integer"):
            if numbers:
                raw = numbers.pop(0)
                args[name] = float(raw) if "." in raw and kind == "number" else int(float(raw))
        elif "enum" in spec:
            for option in spec["enum"]:
                if str(option).lower() in text.lower():
                    args[name] = option
                    break
        elif kind == "string":
            if quoted:
                args[name] = quoted.pop(0)
            elif name in _WHOLE_MESSAGE:
                args[name] = text
            elif names:
                args[name] = names.pop(0)
    return args


def _pick_tool(text, tools):
    said = set(_words(text))
    best, best_score = None, 0
    for tool in tools:
        score = len(_keywords(tool) & said)
        if score > best_score:
            best, best_score = tool, score
    return best


def _text_answer(user, earlier, system):
    lower = user.lower().strip()

    if re.search(r"\b(rewrite|repeat|forward|pass on)\b", system, re.IGNORECASE):
        return user

    recall = re.search(r"\bwhat(?:'s| is| was) my ([a-z ]+?)\s*\??$", lower)
    if recall:
        key = recall.group(1)
        for content in reversed(earlier):
            told = re.search(rf"\bmy {re.escape(key)} is ([^.!?\n]+)", content, re.IGNORECASE)
            if told:
                return f"Your {key} is {told.group(1).strip()}."
        return f"I don't know your {key}."

    told = re.search(r"\bmy ([a-z ]+?) is ([^.!?\n]+)", user, re.IGNORECASE)
    if told:
        return f"Got it: your {told.group(1).lower()} is {told.group(2).strip()}."

    if re.search(r"\bwho are you\b|\bwhat are you\b|\bwhat(?:'s| is) your name\b", lower):
        persona = re.search(r"\byou are ([^.\n]+)", system, re.IGNORECASE)
        return f"I am {persona.group(1).strip()}." if persona else "I am a simulated language model."

    if re.fullmatch(r"(hello|hi|hey)\b.*", lower):
        return "Hello! How can I help you?"

    return f"You said: {user}"


def _style(text, system):
    if re.search(r"upper ?case|capital letters|all caps", system, re.IGNORECASE):
        return text.upper()
    return text


def _read(tool_result):
    """How the model words a tool result: retrieved documents become an answer."""
    try:
        data = json.loads(tool_result)
    except ValueError:
        return tool_result
    if isinstance(data, dict) and data.get("documents"):
        return data["documents"][0]["content"]
    if isinstance(data, dict) and "message" in data:
        return "I could not find that in my documents."
    if isinstance(data, dict) and "error" in data:
        return f"I could not do it: {data['error']}"
    return tool_result


def respond(messages, tools=None, counter=0):
    """One model turn: either text, or a request to call a tool."""
    system = " ".join(m["content"] or "" for m in messages if m["role"] == "system")
    result = {"text": None, "tool_calls": [], "structured": None}

    tool_results = []
    for message in reversed(messages):
        if message["role"] != "tool":
            break
        tool_results.insert(0, message["content"] or "")
    if tool_results:
        result["text"] = _style(" ".join(_read(r) for r in tool_results), system)
        return result

    users = [m["content"] or "" for m in messages if m["role"] == "user"]
    if not users:
        result["text"] = _style("Hello! How can I help you?", system)
        return result
    user = users[-1]

    tool = _pick_tool(user, tools) if tools else None
    if tool:
        arguments = _arguments(tool, user)
        required = (tool.parameters or {}).get("required", [])
        if all(name in arguments for name in required):
            result["tool_calls"] = [
                {"id": f"call_{counter}", "name": tool.name, "arguments": arguments}
            ]
            return result

    result["text"] = _style(_text_answer(user, users[:-1], system), system)
    return result
