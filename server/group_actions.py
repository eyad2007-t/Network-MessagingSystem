"""Control messages for group chat (additional feature: group chat).

Besides chat messages, a client can send a control message:
    {"action": "join", "group": "study"}
    {"action": "dm", "user": "bob"}        (open a one-to-one chat with bob)
For "join", the server then adds the user to the group (creating it if needed) and sends,
to EVERY open connection of that user (phone, laptop, ...):
    {"groups": [...]}        the user's updated list of groups
    followed by every stored message of that group (the full history).

Why every connection and not only the one that asked: a user can be logged in
on two devices. If only the asking device got the history, the other device
would receive the group's NEW messages live (it is now a member) but never the
older ones. The client skips ids it already shows, so receiving the history
twice never creates duplicates.
"""
import json

from fastapi import WebSocket

from server import connections, groups, storage, users


async def handle_control(websocket: WebSocket, username: str, raw: str) -> bool:
    """Handle a control message. Returns True if `raw` was one (so main.py skips it),
    False if it is a normal chat message."""
    try:
        data = json.loads(raw)
    except ValueError:
        return False
    if not isinstance(data, dict) or "action" not in data:
        return False

    if data["action"] == "dm":
        await open_direct_chat(websocket, username, data.get("user"))
        return True

    if data["action"] != "join":
        await websocket.send_text(json.dumps({"error": "unknown action"}))
        return True

    try:
        group = groups.normalize(data.get("group"))
    except ValueError as error:
        await websocket.send_text(json.dumps({"error": str(error)}))
        return True

    # A one-to-one chat is private: you can only "join" one you are already in
    # (the page does that on a reconnect to ask for its history).
    if groups.is_dm(group) and not groups.is_member(username, group):
        await websocket.send_text(json.dumps({"error": "that chat is private"}))
        return True

    # Same lock as creating a message: a message in this group is either part of the
    # history we send now, or delivered live afterwards. Never both, never neither.
    async with connections.lock:
        groups.join(username, group)
        await send_group_to_user(username, group)
    return True


async def open_direct_chat(websocket: WebSocket, username: str, other) -> None:
    """Open (or re-open) the one-to-one chat between `username` and `other`.

    Both users become members at once, even if `other` is offline: their phone then
    receives the chat the next time it connects. If `other` is online, the new chat
    appears on their screen immediately.
    """
    other = other.strip() if isinstance(other, str) else ""
    if not users.user_exists(other):
        await websocket.send_text(json.dumps({"error": "no such user"}))
        return
    if other == username:
        await websocket.send_text(json.dumps({"error": "you cannot chat with yourself"}))
        return
    group = groups.dm_name(username, other)
    async with connections.lock:
        groups.join(username, group)
        groups.join(other, group)
        await send_group_to_user(username, group)
        await send_group_to_user(other, group)


async def send_group_to_user(username: str, group: str) -> None:
    """Send the user's group list and the full history of `group` to every open
    connection of this user. Must be called while holding connections.lock."""
    group_list = json.dumps({"groups": groups.groups_of(username)})
    history = [json.dumps(message) for message in storage.messages_in_group(group)]
    for client in list(connections.connected_clients):
        if connections.client_names.get(client) != username:
            continue
        try:
            await client.send_text(group_list)
            for data in history:
                await client.send_text(data)
        except Exception:
            # Same handling as send_to_members: a broken connection is removed,
            # the other connections keep working.
            connections._drop_dead_client(client)