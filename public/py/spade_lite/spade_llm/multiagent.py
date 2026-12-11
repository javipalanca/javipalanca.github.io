"""Handoffs and the directory of agents (spade_llm.HandoffTool, AgentCard, find_agents).

The real directory lives in the PubSub service of the XMPP server; here it is a
dictionary shared by the agents of the page.
"""

import json
import re

from .tools import LLMTool

HANDOFF_FROM = "handoff_from"
HANDOFF_REPLY_TO = "handoff_reply_to"
HANDOFF_HISTORY = "handoff_history"
HANDOFF_NOTE = "handoff_note"


class Handoff(Exception):
    """Raised by a tool to transfer the conversation to another agent."""

    def __init__(self, to, note=None):
        super().__init__(f"Transfer to {to}")
        self.to = str(to)
        self.note = note


class HandoffTool(LLMTool):
    """A tool that transfers the conversation to another agent: transfer_to_<agent>(note)."""

    def __init__(self, to, name=None, description=None):
        self.to = str(to)
        local = self.to.split("@", 1)[0]
        text = f"Transfer the conversation to the agent {self.to}, which goes on with it and answers the user."
        if description:
            text = f"{text} Use it for: {description}"

        async def transfer(note=""):
            raise Handoff(self.to, note or None)

        super().__init__(
            name=name or "transfer_to_" + re.sub(r"\W", "_", local),
            description=text,
            parameters={
                "type": "object",
                "properties": {"note": {"type": "string", "description": "What the next agent should know (optional)"}},
                "required": [],
            },
            func=transfer,
        )


def bare(jid):
    return str(jid).split("/", 1)[0] if jid else None


class AgentCard:
    """What an agent does: its JID, name, description, skills and tools."""

    def __init__(self, jid, name="", description="", skills=None, tools=None, metadata=None):
        self.jid = bare(jid)
        self.name = name or self.jid.split("@", 1)[0]
        self.description = description or ""
        self.skills = list(skills or [])
        self.tools = list(tools or [])
        self.metadata = dict(metadata or {})

    def to_json(self):
        return json.dumps(self.__dict__, ensure_ascii=False)

    def matches(self, query=None, skill=None):
        if skill and skill.lower() not in (s.lower() for s in self.skills):
            return False
        if query:
            text = " ".join(
                [self.jid, self.name, self.description, *self.skills]
                + [f"{t.get('name', '')} {t.get('description', '')}" for t in self.tools]
            ).lower()
            return all(word in text for word in query.lower().split())
        return True

    def summary(self):
        parts = [f"{self.jid} ({self.name})"]
        if self.description:
            parts.append(self.description)
        if self.skills:
            parts.append("skills: " + ", ".join(self.skills))
        return " - ".join(parts)

    def __repr__(self):
        return f"AgentCard(jid={self.jid!r}, description={self.description!r}, skills={self.skills!r})"


DIRECTORY = {}  # bare jid -> AgentCard


def find_cards(query=None, skill=None):
    return [card for jid, card in sorted(DIRECTORY.items()) if card.matches(query, skill)]
