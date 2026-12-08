class ContextManagement:
    """Decides which part of a conversation is sent to the model."""

    def apply_context_strategy(self, messages, system_prompt=None):
        raise NotImplementedError

    def get_stats(self, total_messages):
        raise NotImplementedError


class NoContextManagement(ContextManagement):
    def apply_context_strategy(self, messages, system_prompt=None):
        return messages

    def get_stats(self, total_messages):
        return {
            "strategy": "none",
            "total_messages": total_messages,
            "messages_in_context": total_messages,
            "messages_dropped": 0,
        }


class WindowSizeContext(ContextManagement):
    """Keeps only the last ``max_messages`` messages."""

    def __init__(self, max_messages=20):
        if max_messages <= 0:
            raise ValueError("max_messages must be greater than 0")
        self.max_messages = max_messages

    def apply_context_strategy(self, messages, system_prompt=None):
        if len(messages) <= self.max_messages:
            return messages
        return messages[-self.max_messages :]

    def get_stats(self, total_messages):
        return {
            "strategy": "window_size",
            "max_messages": self.max_messages,
            "total_messages": total_messages,
            "messages_in_context": min(total_messages, self.max_messages),
            "messages_dropped": max(0, total_messages - self.max_messages),
        }


class ContextManager:
    """Stores the history of every conversation, keyed by conversation id."""

    def __init__(self, max_tokens=4096, system_prompt=None, context_management=None):
        self.max_tokens = max_tokens
        self._system_prompt = system_prompt
        self._conversations = {}
        self._current_conversation_id = None
        self.context_management = context_management or NoContextManagement()

    def _history(self, conversation_id):
        self._current_conversation_id = conversation_id
        return self._conversations.setdefault(conversation_id, [])

    def add_message_dict(self, message_dict, conversation_id):
        self._history(conversation_id).append(message_dict)

    def add_message(self, message, conversation_id):
        self._history(conversation_id).append(
            {
                "role": "user",
                "content": message.body,
                "sender": str(message.sender),
                "receiver": str(message.to),
                "thread": message.thread,
            }
        )

    def add_assistant_message(self, content, conversation_id=None):
        conv_id = conversation_id or self._current_conversation_id
        if conv_id:
            self._history(conv_id).append({"role": "assistant", "content": content})

    def add_tool_result(self, tool_name, result, tool_call_id, conversation_id=None):
        conv_id = conversation_id or self._current_conversation_id
        if conv_id in self._conversations:
            self._conversations[conv_id].append(
                {
                    "role": "tool",
                    "content": str(result),
                    "tool_call_id": tool_call_id,
                    "tool_name": tool_name,
                }
            )

    def get_prompt(self, conversation_id=None):
        """What the model sees: the system prompt plus the managed history."""
        conv_id = conversation_id or self._current_conversation_id
        prompt = []
        if self._system_prompt:
            prompt.append({"role": "system", "content": self._system_prompt})
        if conv_id in self._conversations:
            managed = self.context_management.apply_context_strategy(
                self._conversations[conv_id], self._system_prompt
            )
            for msg in managed:
                entry = {"role": msg["role"], "content": msg["content"]}
                if msg["role"] == "tool":
                    entry["tool_call_id"] = msg.get("tool_call_id")
                if msg.get("tool_calls"):
                    entry["tool_calls"] = msg["tool_calls"]
                prompt.append(entry)
        return prompt

    def get_conversation_history(self, conversation_id=None):
        conv_id = conversation_id or self._current_conversation_id
        return self._conversations.get(conv_id, [])

    def get_active_conversations(self):
        return list(self._conversations)

    def clear(self, conversation_id=None):
        if conversation_id == "all":
            self._conversations = {}
            self._current_conversation_id = None
        else:
            conv_id = conversation_id or self._current_conversation_id
            if conv_id in self._conversations:
                self._conversations[conv_id] = []

    def get_context_stats(self, conversation_id=None):
        conv_id = conversation_id or self._current_conversation_id
        if conv_id not in self._conversations:
            return {}
        return self.context_management.get_stats(len(self._conversations[conv_id]))

    def update_context_management(self, new_context_management):
        self.context_management = new_context_management
