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

    @classmethod
    def create_inform_message(cls, sender, receiver, content, ontology="general"):
        """An inform with content (as JSON), the given ontology and the protocol fipa-subscribe."""
        return (
            cls(sender, receiver)
            .set_performative("inform")
            .set_body(content)
            .set_ontology(ontology)
            .set_protocol("fipa-subscribe")
            .build()
        )

    @classmethod
    def create_request_message(cls, sender, receiver, action, parameters=None):
        """A request to perform an action, in the fipa-request protocol, to answer in 10 minutes."""
        content = {
            "action": action,
            "parameters": parameters or {},
            "timestamp": datetime.now().isoformat(),
        }
        return (
            cls(sender, receiver)
            .set_performative("request")
            .set_body(content)
            .set_ontology("action-request")
            .set_protocol("fipa-request")
            .set_reply_by(10)
            .build()
        )

    @classmethod
    def create_response_message(cls, original_msg, content, performative="confirm"):
        """The answer to a message: from its receiver to its sender, in the same conversation,
        with its reply-with as in-reply-to."""
        meta = original_msg.metadata
        return (
            cls(sender=str(original_msg.to), receiver=str(original_msg.sender))
            .set_performative(performative)
            .set_body(content)
            .set_ontology(meta.get("ontology", "response"))
            .set_conversation_id(meta.get("conversation-id", "unknown"))
            .set_in_reply_to(meta.get("reply-with", ""))
            .set_protocol(meta.get("protocol", "fipa-request"))
            .build()
        )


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

    def validate_fipa_message(self):
        """(is_valid, error): a valid performative, a conversation-id, and JSON if the language is json."""
        meta = self.message.metadata
        if "performative" not in meta:
            return False, "Missing 'performative' field"
        if meta["performative"] not in PERFORMATIVES:
            return False, f"Performative '{meta['performative']}' is not valid"
        if "conversation-id" not in meta:
            return False, "Missing 'conversation-id' field"
        if self.get_language() == "json":
            try:
                json.loads(self.message.body)
            except (TypeError, ValueError):
                return False, "Message body is not valid JSON"
        return True, ""

    def is_valid_fipa_message(self):
        return self.validate_fipa_message()[0]
