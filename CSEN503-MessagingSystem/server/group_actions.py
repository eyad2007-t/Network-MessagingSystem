"""Control messages for group chat (additional feature: group chat).

Besides chat messages, a client can send a control message:
    {"action": "join", "group": "study"}
The server then adds the user to the group (creating it if needed) and replies with
    {"groups": [...]}        the user's updated list of groups
    followed by every stored message of that group (the full history).
"""
import json

from fastapi import WebSocket

from server import connections, groups, storage


async def handle_control(websocket: WebSocket, username: str, raw: str) -> bool:
    """Handle a control message. Returns True if `raw` was one (so main.py skips it),
    False if it is a normal chat message."""
    try:
        data = json.loads(raw)
    except ValueError:
        return False
    if not isinstance(data, dict) or "action" not in data:
        return False

    if data["action"] != "join":
        await websocket.send_text(json.dumps({"error": "unknown action"}))
        return True

    try:
        group = groups.normalize(data.get("group"))
    except ValueError as error:
        await websocket.send_text(json.dumps({"error": str(error)}))
        return True

    # Same lock as creating a message: a message in this group is either part of the
    # history we send now, or delivered live afterwards. Never both, never neither.
    async with connections.lock:
        groups.join(username, group)
        await websocket.send_text(json.dumps({"groups": groups.groups_of(username)}))
        for message in storage.messages_in_group(group):
            await websocket.send_text(json.dumps(message))
    return True
