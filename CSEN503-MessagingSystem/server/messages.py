"""The message format: checking what clients send and building what the server sends.

Client sends:  {"sender": ..., "text": ..., "group": ...}
Server sends:  {"id": ..., "sender": ..., "text": ..., "time": ..., "group": ...}
"""
import json
from datetime import datetime, timezone

from server import groups, storage

FORMAT_ERROR = (
    'Expected JSON like {"sender": "name", "text": "message", "group": "general"} '
    '("group" is optional)'
)

# Continue numbering after the saved messages, so ids are never reused.
next_id = storage.last_id() + 1


def parse_client_message(raw: str) -> tuple[str, str, str]:
    """Check a message sent by a client. Returns (sender, text, group)."""
    try:
        data = json.loads(raw)
        sender = data["sender"]
        text = data["text"]
    except (ValueError, KeyError, TypeError):
        raise ValueError("invalid message")
    if not isinstance(sender, str) or not isinstance(text, str):
        raise ValueError("sender and text must be text")
    if sender.strip() == "" or text.strip() == "":
        raise ValueError("sender and text must not be empty")
    # "group" is optional. Without it the message goes to the default group.
    group = groups.normalize(data.get("group", groups.GENERAL))
    return sender, text, group


# The server (not the client) sets the id and the time (UTC).
# Must be called while holding connections.lock.
def build_message(sender: str, text: str, group: str = groups.GENERAL) -> dict:
    global next_id
    message = {
        "id": next_id,
        "sender": sender,
        "text": text,
        "time": datetime.now(timezone.utc).isoformat(),
        "group": group,
    }
    next_id += 1
    return message
