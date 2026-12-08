import asyncio
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class GuardrailAction(Enum):
    PASS = "pass"
    MODIFY = "modify"
    BLOCK = "block"
    WARNING = "warning"


@dataclass
class GuardrailResult:
    action: GuardrailAction
    content: Optional[str] = None
    reason: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    custom_message: Optional[str] = None


class Guardrail:
    def __init__(self, name, enabled=True, blocked_message=None):
        self.name = name
        self.enabled = enabled
        self.blocked_message = blocked_message

    async def check(self, content, context):
        raise NotImplementedError("A guardrail must define check(content, context)")

    async def __call__(self, content, context):
        if not self.enabled:
            return GuardrailResult(action=GuardrailAction.PASS, content=content)
        result = await self.check(content, context)
        if result.action == GuardrailAction.BLOCK and self.blocked_message:
            result.custom_message = self.blocked_message
        return result


class InputGuardrail(Guardrail):
    """Checks a message before it reaches the model."""

    def __init__(self, name, enabled=True, blocked_message=None):
        super().__init__(
            name, enabled, blocked_message or "Your message was blocked by security filters."
        )


class OutputGuardrail(Guardrail):
    """Checks the model's answer before it is sent."""

    def __init__(self, name, enabled=True, blocked_message=None):
        super().__init__(
            name, enabled, blocked_message or "I apologize, but I cannot provide that response."
        )


class CompositeGuardrail(Guardrail):
    def __init__(self, name, guardrails, stop_on_block=True, enabled=True, blocked_message=None):
        super().__init__(name, enabled, blocked_message)
        self.guardrails = guardrails
        self.stop_on_block = stop_on_block

    async def check(self, content, context):
        current = content
        reasons = []
        for guardrail in self.guardrails:
            if not guardrail.enabled:
                continue
            result = await guardrail(current, context)
            if result.action == GuardrailAction.BLOCK:
                if self.stop_on_block:
                    result.custom_message = self.blocked_message or result.custom_message
                    return result
                reasons.append(f"{guardrail.name}: {result.reason}")
            elif result.action == GuardrailAction.MODIFY:
                current = result.content
                reasons.append(f"{guardrail.name}: {result.reason}")
            elif result.action == GuardrailAction.WARNING:
                reasons.append(f"{guardrail.name}: {result.reason}")
        if current != content:
            return GuardrailResult(
                action=GuardrailAction.MODIFY,
                content=current,
                reason="; ".join(reasons) if reasons else None,
            )
        return GuardrailResult(action=GuardrailAction.PASS, content=current)


class KeywordGuardrail(InputGuardrail):
    """Blocks, or rewrites, messages that contain certain words."""

    def __init__(
        self,
        name,
        blocked_keywords,
        action=GuardrailAction.BLOCK,
        replacement="[REDACTED]",
        case_sensitive=False,
        enabled=True,
        blocked_message=None,
    ):
        super().__init__(name, enabled, blocked_message)
        self.blocked_keywords = (
            blocked_keywords if case_sensitive else [kw.lower() for kw in blocked_keywords]
        )
        self.action = action
        self.replacement = replacement
        self.case_sensitive = case_sensitive

    async def check(self, content, context):
        check_content = content if self.case_sensitive else content.lower()
        for keyword in self.blocked_keywords:
            if keyword in check_content:
                if self.action == GuardrailAction.BLOCK:
                    return GuardrailResult(
                        action=GuardrailAction.BLOCK,
                        reason=f"Blocked keyword found: {keyword}",
                        custom_message=self.blocked_message,
                    )
                if self.action == GuardrailAction.MODIFY:
                    if self.case_sensitive:
                        modified = content.replace(keyword, self.replacement)
                    else:
                        modified = re.compile(re.escape(keyword), re.IGNORECASE).sub(
                            self.replacement, content
                        )
                    return GuardrailResult(
                        action=GuardrailAction.MODIFY,
                        content=modified,
                        reason=f"Keyword '{keyword}' replaced",
                    )
        return GuardrailResult(action=GuardrailAction.PASS, content=content)


class RegexGuardrail(InputGuardrail):
    """Blocks or rewrites text that matches regular expressions."""

    def __init__(self, name, patterns, enabled=True, blocked_message=None):
        super().__init__(name, enabled, blocked_message)
        self.patterns = patterns

    async def check(self, content, context):
        modified = content
        changed = False
        for pattern, action_or_replacement in self.patterns.items():
            if re.search(pattern, content):
                if isinstance(action_or_replacement, GuardrailAction):
                    if action_or_replacement == GuardrailAction.BLOCK:
                        return GuardrailResult(
                            action=GuardrailAction.BLOCK,
                            reason=f"Pattern '{pattern}' detected",
                            custom_message=self.blocked_message,
                        )
                else:
                    modified = re.sub(pattern, action_or_replacement, modified)
                    changed = True
        if changed:
            return GuardrailResult(
                action=GuardrailAction.MODIFY, content=modified, reason="Patterns replaced"
            )
        return GuardrailResult(action=GuardrailAction.PASS, content=content)


class CustomFunctionGuardrail(InputGuardrail):
    """Uses your own function as the check."""

    def __init__(self, name, check_function, enabled=True, blocked_message=None):
        super().__init__(name, enabled, blocked_message)
        self.check_function = check_function

    async def check(self, content, context):
        if asyncio.iscoroutinefunction(self.check_function):
            result = await self.check_function(content, context)
        else:
            result = self.check_function(content, context)
        if (
            result.action == GuardrailAction.BLOCK
            and self.blocked_message
            and not result.custom_message
        ):
            result.custom_message = self.blocked_message
        return result


async def apply_input_guardrails(content, message, guardrails, on_trigger=None, send_reply=None):
    """The content to give the model, or None if a guardrail blocked it."""
    context = {
        "message": message,
        "sender": str(message.sender),
        "conversation_id": message.thread or f"{message.sender}_{message.to}",
    }
    current = content
    for guardrail in guardrails:
        result = await guardrail(current, context)
        if result.action == GuardrailAction.BLOCK:
            if on_trigger:
                on_trigger(result)
            if send_reply:
                reply = message.make_reply()
                reply.body = result.custom_message or "Your message was blocked by security filters."
                await send_reply(reply)
            return None
        if result.action == GuardrailAction.MODIFY:
            current = result.content
        if result.action in (GuardrailAction.MODIFY, GuardrailAction.WARNING) and on_trigger:
            on_trigger(result)
    return current


async def apply_output_guardrails(content, original_message, guardrails, on_trigger=None):
    context = {
        "original_message": original_message,
        "conversation_id": original_message.thread
        or f"{original_message.sender}_{original_message.to}",
        "llm_response": content,
    }
    current = content
    for guardrail in guardrails:
        result = await guardrail(current, context)
        if result.action == GuardrailAction.BLOCK:
            if on_trigger:
                on_trigger(result)
            return result.custom_message or "I apologize, but I cannot provide that response."
        if result.action == GuardrailAction.MODIFY:
            current = result.content
        if result.action in (GuardrailAction.MODIFY, GuardrailAction.WARNING) and on_trigger:
            on_trigger(result)
    return current
