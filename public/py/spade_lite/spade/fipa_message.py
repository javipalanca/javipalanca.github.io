"""FIPA-ACL messages: build them and read them (spade.fipa_message)."""

import json
import uuid
from datetime import datetime, timedelta

from .message import Message

PERFORMATIVES = {
    "inform", "inform-if", "inform-ref", "confirm", "disconfirm", "query-if", "query-ref",
    "subscribe", "request", "request-when", "request-whenever", "agree", "refuse", "failure",
    "not-understood", "cancel", "cfp", "propose", "accept-proposal", "reject-proposal",
    "propagate", "proxy",
}


class PerformativeNotSetError(ValueError):
    pass


class InvalidPerformativeError(ValueError):
    pass


class FIPAMessageBuilder:
    """Builds a FIPA-ACL message: FIPAMessageBuilder(sender, receiver).set_...().build()."""

    PERFORMATIVES = {name: name for name in sorted(PERFORMATIVES)}

    def __init__(self, sender=None, receiver=None):
        self._sender = sender
        self._receiver = receiver
        self._body = ""
        self._performative = None
        self._metadata = {
            "conversation-id": f"conv-{uuid.uuid4().hex[:8]}",
            "reply-with": f"msg-{uuid.uuid4().hex[:8]}",
            "language": "json",
            "encoding": "utf-8",
            "ontology": "fipa-agent-communication",
            "creation-timestamp": datetime.now().isoformat(),
        }

    def set_performative(self, performative):
        if performative not in PERFORMATIVES:
            raise InvalidPerformativeError(f"{performative!r} is not a FIPA-ACL performative")
        self._performative = performative
        return self

    def set_body(self, content, as_json=True):
        if as_json:
            self._body = content if isinstance(content, str) else json.dumps(content)
            self._metadata["language"] = "json"
            self._metadata["content-type"] = "application/json"
        else:
            self._body = str(content)
            self._metadata["language"] = "string"
            self._metadata["content-type"] = "text/plain"
        return self

    def _set(self, key, value):
        self._metadata[key] = str(value)
        return self

    def set_language(self, language):
        return self._set("language", language)

    def set_ontology(self, ontology):
        return self._set("ontology", ontology)

    def set_protocol(self, protocol):
        return self._set("protocol", protocol)

    def set_conversation_id(self, conversation_id):
        return self._set("conversation-id", conversation_id)

    def set_in_reply_to(self, reply_with):
        return self._set("in-reply-to", reply_with)

    def set_reply_by(self, minutes=5):
        return self._set("reply-by", (datetime.now() + timedelta(minutes=minutes)).isoformat())

    def set_custom_metadata(self, key, value):
        return self._set(key, value)

    def build(self):
        if not self._performative:
            raise PerformativeNotSetError("Set the performative with set_performative() before build()")
        msg = Message(to=self._receiver, sender=self._sender, body=self._body)
        msg.set_metadata("performative", self._performative)
        for key, value in self._metadata.items():
            msg.set_metadata(key, value)
        return msg


class FIPAMessageParser:
    """Reads the FIPA-ACL fields of a received message."""

    def __init__(self, message):
        self.message = message

    def _get(self, key, default="unknown"):
        value = self.message.get_metadata(key)
        return default if value is None else value

    def get_performative(self):
        return self._get("performative")

    def get_conversation_id(self):
        return self._get("conversation-id")

    def get_ontology(self):
        return self._get("ontology")

    def get_language(self):
        return self._get("language")

    def get_protocol(self):
        return self._get("protocol")

    def get_reply_with(self):
        return self._get("reply-with", "")

    def get_custom_metadata(self, key, default=None):
        return self._get(key, default)

    def parse_body(self):
        body = self.message.body or ""
        looks_json = body.lstrip()[:1] in ("{", "[")
        if self.get_language() == "json" or looks_json:
            try:
                return json.loads(body)
            except ValueError:
                return body
        return body
