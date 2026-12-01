"""Plain message bodies shared by model history, summaries and output rendering."""

from langchain_core.messages import AIMessage, RemoveMessage, ToolMessage

from ucagent.util.functions import get_ai_message_tool_call


def content_text(content, *, include_reasoning_fields=False):
    """Extract text leaves without serializing provider envelopes or tool-call blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(content_text(block, include_reasoning_fields=include_reasoning_fields) for block in content)
    if not isinstance(content, dict):
        return ""
    block_type = content.get("type")
    if block_type in {"function_call", "tool_call", "tool_use"}:
        return ""
    if include_reasoning_fields and block_type in {"thinking", "reasoning", "reasoning_content"}:
        for field in ("thinking", "reasoning", "reasoning_content"):
            if isinstance(text := content.get(field), str) and text:
                return text
    if isinstance(content.get("text"), str):
        return content["text"]
    # Only traverse content containers, never arbitrary metadata or arguments.
    return "".join(content_text(content[key], include_reasoning_fields=include_reasoning_fields)
                   for key in ("summary", "content") if key in content)


def message_display_text(message):
    """Resolve the visible body of a live or normalized message."""
    text = message.response_metadata.get("ucagent_display_text")
    if text is not None:
        return text
    return content_text(message.content, include_reasoning_fields=isinstance(message, AIMessage))


def text_message(message):
    """Copy a block-based body to text while retaining call linkage and usage statistics."""
    if isinstance(message, RemoveMessage) or isinstance(message.content, str):
        return message
    text = content_text(message.content)
    updates = {"content": text}
    if isinstance(message, AIMessage) and (display := message_display_text(message)) != text:
        updates["response_metadata"] = {**message.response_metadata, "ucagent_display_text": display}
    return message.model_copy(update=updates)


def format_message(message, *, body=None, sender=None):
    """Render one complete message, with tool invocations shown once outside its body."""
    title = "AI" if isinstance(message, AIMessage) else message.type.title()
    attribution = f" · {sender}" if sender else ""
    parts = [f" {title} Message{attribution} ".center(80, "=")]
    if isinstance(message, ToolMessage) and message.name:
        parts.append(f"Name: {message.name}")
    text = body if body is not None else message_display_text(message)
    if text:
        parts.append(text)
    if isinstance(message, AIMessage):
        calls = get_ai_message_tool_call(message)
        if calls:
            parts.append(calls)
    if isinstance(message, AIMessage) and len(parts) == 1:
        return ""
    return "\n" + "\n\n".join(parts)


def new_messages(messages, seen):
    """Yield each new graph message once, including batches of parallel tool results."""
    if not seen:
        seen.update(message.id or id(message) for message in messages[:-1])
    for message in messages:
        key = message.id or id(message)
        if key not in seen:
            seen.add(key)
            yield message
