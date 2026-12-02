"""Select task-page content without changing the producer's rendered text."""


def event_channel(event):
    """Classify by producer metadata; model text containing log prefixes stays a message."""
    if event.get("view") == "raw":
        return None
    source, kind = event.get("source"), event.get("kind")
    if source == "http":
        return "http"
    if event.get("view") == "system":
        return "system"
    # Operation completion notices are not Console output; command responses
    # already appear inline, while streamed command output must remain visible.
    if source == "command" and kind == "result":
        return None
    if kind != "log" and (event.get("message_role") or (source in {"model", "backend", "user", "tool"}
            and kind in {"message", "reasoning", "user_input", "call", "result", "tool_detail"})):
        return "messages"
    return "system"

