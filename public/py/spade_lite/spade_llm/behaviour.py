import asyncio
import json
import math
import sys
import uuid

from spade.behaviour import CyclicBehaviour
from spade.message import Message

from .context import ContextManager
from .multiagent import HANDOFF_FROM, HANDOFF_HISTORY, HANDOFF_NOTE, HANDOFF_REPLY_TO, Handoff, bare
from .guardrails import apply_input_guardrails, apply_output_guardrails
from .routing import RoutingResponse
from .tools import Interrupt, ToolContext, is_approval

_conversation_counter = 0


def generate_conversation_id(msg):
    """The thread if the message has one; otherwise a brand new id."""
    global _conversation_counter
    if msg.thread:
        return msg.thread
    _conversation_counter += 1
    msg.thread = f"{msg.sender.local}_{msg.to.local}_{_conversation_counter}"
    return msg.thread


class Usage:
    """Tokens and LLM calls (the browser model estimates one token per word)."""

    def __init__(self):
        self.llm_calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.total_tokens = 0
        self.cost = 0.0

    def add(self, input_tokens, output_tokens):
        self.llm_calls += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.total_tokens += input_tokens + output_tokens

    def __repr__(self):
        return (f"Usage(llm_calls={self.llm_calls}, input_tokens={self.input_tokens}, "
                f"output_tokens={self.output_tokens}, total_tokens={self.total_tokens}, cost={self.cost})")


class PendingInterrupt:
    """A question of a tool waiting for an answer."""

    def __init__(self, interrupt_id, conversation_id, tool_name, question, to, kind):
        self.interrupt_id = interrupt_id
        self.conversation_id = conversation_id
        self.tool_name = tool_name
        self.question = question
        self.to = to
        self.kind = kind


def _words(text):
    return len(str(text or "").split())


def _as_text(result):
    """Tool results that are not strings reach the model as JSON."""
    return result if isinstance(result, str) else json.dumps(result, default=str)


class LLMBehaviour(CyclicBehaviour):
    """Receives messages, asks the model, runs tools and sends the answer.

    Messages of different conversations are processed at the same time; the
    messages of one conversation, in order.
    """

    def __init__(
        self,
        llm_provider,
        reply_to=None,
        routing_function=None,
        context_manager=None,
        termination_markers=None,
        max_interactions_per_conversation=None,
        on_conversation_end=None,
        tools=None,
        input_guardrails=None,
        output_guardrails=None,
        on_guardrail_trigger=None,
        interaction_memory=None,
        output_schema=None,
        max_tool_iterations=20,
        interrupt_to=None,
        **kwargs,
    ):
        super().__init__()
        self.provider = llm_provider
        self.context = context_manager or ContextManager()
        self.reply_to = reply_to
        self.routing_function = routing_function
        self.termination_markers = termination_markers or ["<TASK_COMPLETE>", "<END>", "<DONE>"]
        self.max_interactions_per_conversation = max_interactions_per_conversation
        self.on_conversation_end = on_conversation_end
        self.tools = tools if tools is not None else []
        self.input_guardrails = input_guardrails if input_guardrails is not None else []
        self.output_guardrails = output_guardrails if output_guardrails is not None else []
        self.on_guardrail_trigger = on_guardrail_trigger
        self.max_tool_iterations = max_tool_iterations
        self.interrupt_to = interrupt_to
        self._active_conversations = {}
        self._locks = {}
        self._tasks = set()
        self._interrupts = {}  # interrupt id -> future for the answer
        self._requests = {}  # (thread, bare jid) -> future for the answer of an agent
        self._states = {}  # conversation id -> ToolContext.state
        self._pending = {}  # interrupt id -> PendingInterrupt
        self.usage = {}  # conversation id -> Usage

    def _emit(self, kind, conversation_id, **data):
        events = getattr(self.agent, "events", None)
        if events is not None:
            events.publish(kind, conversation=conversation_id, **data)

    def get_usage(self, conversation_id=None):
        if conversation_id is not None:
            return self.usage.get(conversation_id, Usage())
        total = Usage()
        for usage in self.usage.values():
            total.llm_calls += usage.llm_calls
            total.input_tokens += usage.input_tokens
            total.output_tokens += usage.output_tokens
            total.total_tokens += usage.total_tokens
        return total

    def get_pending_interrupts(self, conversation_id=None):
        return [p for p in self._pending.values() if conversation_id in (None, p.conversation_id)]

    async def answer_interrupt(self, interrupt_id, answer, via="api"):
        """Answer a pending question on behalf of whoever was asked."""
        future = self._interrupts.pop(interrupt_id, None)
        pending = self._pending.pop(interrupt_id, None)
        if future is None or future.done():
            return False
        self._emit("llm.interrupt.answered", pending.conversation_id,
                      interrupt=interrupt_id, answer=answer, by=pending.to, via=via)
        future.set_result(answer)
        return True

    async def run(self):
        msg = await self.receive(timeout=math.inf)
        if not msg:
            return
        key = (msg.thread, msg.sender.bare)
        if key in self._requests:  # the answer of an agent we asked
            future = self._requests.pop(key)
            if not future.done():
                future.set_result(msg.body)
            return
        if msg.thread in self._interrupts:  # the answer to one of our questions
            pending = self._pending.get(msg.thread)
            if pending is None or msg.sender.bare == pending.to.split("/", 1)[0]:
                await self.answer_interrupt(msg.thread, msg.body, via="xmpp")
            return
        task = asyncio.ensure_future(self._handle(msg))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def on_end(self):
        for task in list(self._tasks):
            task.cancel()

    async def _handle(self, msg):
        conversation_id = generate_conversation_id(msg)
        lock = self._locks.setdefault(conversation_id, asyncio.Lock())
        async with lock:
            try:
                await self._handle_in_order(msg, conversation_id)
            except asyncio.CancelledError:
                pass

    async def _handle_in_order(self, msg, conversation_id):
        self._emit("llm.message", conversation_id, sender=str(msg.sender), body=msg.body)
        if conversation_id not in self._active_conversations:
            self._emit("llm.conversation", conversation_id, state="active", detail=None)
        conversation = self._active_conversations.setdefault(
            conversation_id, {"state": "active", "interaction_count": 0}
        )
        if msg.get_metadata(HANDOFF_REPLY_TO):
            self._take_over(msg, conversation_id, conversation)
        if conversation["state"] == "handed_off":   # it belongs to another agent now
            await self._forward(msg, conversation_id, conversation)
            return
        if conversation["state"] not in ("active", "error"):
            return
        conversation["state"] = "active"  # a conversation goes on after an error
        conversation["interaction_count"] += 1

        limit = self.max_interactions_per_conversation
        if limit and conversation["interaction_count"] > limit:
            self._end_conversation(conversation_id, "max_interactions_reached")
            reply = msg.make_reply()
            reply.body = f"This conversation has reached the maximum limit of {limit} interactions."
            await self.send(reply)
            return

        content = await apply_input_guardrails(
            content=msg.body,
            message=msg,
            guardrails=self.input_guardrails,
            on_trigger=self.on_guardrail_trigger,
            send_reply=self.send,
        )
        if content is None:
            return

        processed = Message(to=str(msg.to), sender=str(msg.sender), thread=msg.thread)
        processed.body = content
        self.context.add_message(processed, conversation_id)

        try:
            await self._process_message_with_llm(processed, conversation_id)
        except Exception as exc:
            print(f"spade_llm: error processing message: {exc}", file=sys.stderr)
            conversation["state"] = "error"
            reply = msg.make_reply()
            reply.body = "Error processing your message. Please try again."
            await self.send(reply)

    async def _process_message_with_llm(self, msg, conversation_id):
        final_response = None
        for iteration in range(1, self.max_tool_iterations + 1):
            prompt = self.context.get_prompt(conversation_id)
            self._emit("llm.model.request", conversation_id, model=getattr(self.provider, "model", None),
                          iteration=iteration, tools=[t.name for t in self.tools], messages=len(prompt))
            response = await self.provider.get_llm_response(self.context, self.tools, conversation_id, None)
            tool_calls = response.get("tool_calls", [])
            input_tokens = sum(_words(m.get("content")) for m in prompt)
            output_tokens = _words(response.get("text"))
            self.usage.setdefault(conversation_id, Usage()).add(input_tokens, output_tokens)
            self._emit("llm.model.response", conversation_id, text=response.get("text"),
                          tool_calls=[{"id": c.get("id"), "name": c.get("name"),
                                       "arguments": json.dumps(c.get("arguments") or {})} for c in tool_calls],
                          input_tokens=input_tokens, output_tokens=output_tokens, cost=0.0, source="provider")
            if not tool_calls:
                final_response = response.get("text")
                break
            self.context.add_message_dict(
                {"role": "assistant", "content": None, "tool_calls": tool_calls}, conversation_id
            )
            handoff = None
            for call in tool_calls:
                name = call.get("name")
                tool = next((t for t in self.tools if t.name == name), None)
                self._emit("llm.tool.call", conversation_id, call=call.get("id"), tool=name,
                              arguments=json.dumps(call.get("arguments") or {}, ensure_ascii=False), iteration=iteration)
                if tool is None:
                    result = {"error": f"Tool {name} not found"}
                else:
                    result = await self._run_tool(tool, call, msg, conversation_id)
                if isinstance(result, Handoff):
                    handoff, result = result, f"Conversation transferred to {result.to}."
                    status = "handoff"
                else:
                    status = "error" if isinstance(result, dict) and "error" in result else "ok"
                self._emit("llm.tool.result", conversation_id, call=call.get("id"), tool=name,
                              status=status, result=_as_text(result))
                self.context.add_tool_result(name, _as_text(result), call.get("id"), conversation_id)
            if handoff is not None:
                await self._hand_off(handoff, msg, conversation_id)
                return

        if not final_response:
            final_response = (
                "I'm sorry, I couldn't complete this request properly. "
                "Please try again or rephrase your query."
            )
        final_response = await apply_output_guardrails(
            content=final_response,
            original_message=msg,
            guardrails=self.output_guardrails,
            on_trigger=self.on_guardrail_trigger,
        )
        self.context.add_assistant_message(final_response, conversation_id)
        if any(marker in final_response for marker in self.termination_markers):
            self._end_conversation(conversation_id, "completed")
        await self._send_response(final_response, msg, conversation_id)

    async def _run_tool(self, tool, call, msg, conversation_id):
        """Run a tool; ask for approval, or answer its questions, when it needs it."""
        arguments = call.get("arguments", {})
        ctx = ToolContext(
            agent=self.agent,
            behaviour=self,
            conversation_id=conversation_id,
            state=self._states.setdefault(conversation_id, {}),
        )
        ctx.tool_call_id, ctx.tool_name = call.get("id", ""), tool.name
        try:
            if tool.needs_approval(arguments):
                question = Interrupt(
                    f"The agent wants to call {tool.name} with {json.dumps(arguments, default=str)}. "
                    "Do you approve?",
                    kind="approval",
                )
                answer = await self._ask_question(question, msg, conversation_id, tool.name)
                if not is_approval(answer):
                    return {"error": f"The call was rejected by a human. Their answer: {answer}"}
            while True:
                try:
                    if tool.accepts_tool_context:
                        return await tool.execute(_tool_context=ctx, **arguments)
                    return await tool.execute(**arguments)
                except Handoff as handoff:
                    return handoff
                except Interrupt as question:  # ctx.interrupt(): ask, then run the tool again
                    ctx.resume_value = await self._ask_question(question, msg, conversation_id, tool.name)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"spade_llm: error executing tool {tool.name}: {exc}", file=sys.stderr)
            return {"error": f"Error executing tool {tool.name}: {exc}"}

    async def _ask_question(self, question, msg, conversation_id=None, tool_name=None):
        """Send a question (an interrupt) and wait until it is answered."""
        interrupt_id = f"interrupt-{uuid.uuid4().hex[:12]}"
        future = asyncio.get_running_loop().create_future()
        self._interrupts[interrupt_id] = future
        to = str(question.to or self.interrupt_to or msg.sender)
        self._pending[interrupt_id] = PendingInterrupt(
            interrupt_id, conversation_id, tool_name, question.question, to, question.kind)
        self._emit("llm.interrupt", conversation_id, interrupt=interrupt_id, tool=tool_name,
                      question=question.question, context=question.context, to=to, type=question.kind)
        out = Message(
            to=to,
            thread=interrupt_id,
            body=question.format_question(),
        )
        out.set_metadata("message_type", "interrupt")
        out.set_metadata("interrupt_id", interrupt_id)
        out.set_metadata("interrupt_kind", question.kind)
        await self.send(out)
        return await future

    async def _hand_off(self, handoff, msg, conversation_id):
        """Send the conversation to another agent, which answers the user from now on."""
        conversation = self._active_conversations[conversation_id]
        history = [
            {"role": m["role"], "content": m["content"]}
            for m in self.context.get_conversation_history(conversation_id)
            if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
        ]
        transfer = Message(to=handoff.to, body=msg.body or "", thread=conversation_id)
        transfer.set_metadata("message_type", "llm")
        transfer.set_metadata(HANDOFF_FROM, bare(self.agent.jid))
        transfer.set_metadata(HANDOFF_REPLY_TO, conversation.get("reply_to") or str(msg.sender))
        transfer.set_metadata(HANDOFF_HISTORY, json.dumps(history[:-1], ensure_ascii=False))
        if handoff.note:
            transfer.set_metadata(HANDOFF_NOTE, handoff.note)
        await self.send(transfer)
        conversation["handed_off_to"] = handoff.to
        self._emit("llm.handoff", conversation_id, to=handoff.to, note=handoff.note)
        self._end_conversation(conversation_id, "handed_off")

    def _take_over(self, msg, conversation_id, conversation):
        """A message transferred by another agent: the answers go to its user."""
        conversation["reply_to"] = msg.get_metadata(HANDOFF_REPLY_TO)
        if msg.get_metadata(HANDOFF_FROM):
            conversation["handoff_from"] = bare(msg.get_metadata(HANDOFF_FROM))
        history = msg.get_metadata(HANDOFF_HISTORY)
        if history is None:
            return
        context = self.context.get_conversation_history(conversation_id)
        context[:0] = json.loads(history)
        note = msg.get_metadata(HANDOFF_NOTE)
        if note:
            self.context.add_message_dict({"role": "system", "content":
                f"The agent {conversation.get('handoff_from')} transferred this conversation to you. Its note: {note}"},
                conversation_id)
        if conversation["state"] == "handed_off":
            conversation["state"] = "active"
            conversation.pop("handed_off_to", None)

    async def _forward(self, msg, conversation_id, conversation):
        target = conversation.get("handed_off_to")
        if not target or bare(msg.sender) == bare(target):
            return
        forward = Message(to=target, body=msg.body or "", thread=conversation_id)
        forward.set_metadata("message_type", "llm")
        forward.set_metadata(HANDOFF_FROM, bare(self.agent.jid))
        forward.set_metadata(HANDOFF_REPLY_TO, msg.get_metadata(HANDOFF_REPLY_TO) or str(msg.sender))
        await self.send(forward)

    async def ask_agent(self, jid, message, conversation_id=None, timeout=60.0):
        """Ask another agent and wait for its answer (None if it does not come in time)."""
        jid = str(jid)
        local = jid.split("@", 1)[0]
        thread = f"{conversation_id}:{local}" if conversation_id else f"req-{uuid.uuid4().hex[:8]}"
        future = asyncio.get_running_loop().create_future()
        key = (thread, jid.split("/", 1)[0])
        self._requests[key] = future
        out = Message(to=jid, body=message, thread=thread)
        out.set_metadata("message_type", "llm")
        out.set_metadata("performative", "request")
        await self.send(out)
        try:
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            self._requests.pop(key, None)
            return None

    async def _send_response(self, response, original_msg, conversation_id):
        conversation = self._active_conversations.get(conversation_id, {})
        recipients = [self.reply_to or conversation.get("reply_to") or str(original_msg.sender)]
        transform = None
        metadata = {}
        if self.routing_function:
            routed = self.routing_function(
                original_msg,
                response,
                {
                    "conversation_id": conversation_id,
                    "state": self._active_conversations.get(conversation_id, {}),
                },
            )
            if isinstance(routed, str):
                recipients = [routed]
            elif isinstance(routed, RoutingResponse):
                recipients = routed.recipients if isinstance(routed.recipients, list) else [routed.recipients]
                transform = routed.transform
                metadata = routed.metadata or {}
        for recipient in recipients:
            reply = Message(to=recipient)
            reply.body = transform(response) if transform else response
            reply.thread = conversation_id
            reply.set_metadata("message_type", "llm")
            if conversation.get("handoff_from"):
                reply.set_metadata(HANDOFF_FROM, conversation["handoff_from"])
            for key, value in metadata.items():
                reply.set_metadata(key, value)
            await self.send(reply)
        self._emit("llm.response", conversation_id, recipients=recipients, text=response)

    def _end_conversation(self, conversation_id, reason):
        if conversation_id in self._active_conversations:
            self._active_conversations[conversation_id]["state"] = reason
            self._emit("llm.conversation", conversation_id, state=reason, detail=None)
            if self.on_conversation_end:
                self.on_conversation_end(conversation_id, reason)

    def reset_conversation(self, conversation_id):
        if conversation_id in self._active_conversations:
            self._active_conversations[conversation_id] = {"state": "active", "interaction_count": 0}
            return True
        return False

    def get_conversation_state(self, conversation_id):
        return self._active_conversations.get(conversation_id)

    def register_tool(self, tool):
        if tool not in self.tools:
            self.tools.append(tool)

    def get_tools(self):
        return self.tools

    def add_input_guardrail(self, guardrail):
        if guardrail not in self.input_guardrails:
            self.input_guardrails.append(guardrail)

    def add_output_guardrail(self, guardrail):
        if guardrail not in self.output_guardrails:
            self.output_guardrails.append(guardrail)
