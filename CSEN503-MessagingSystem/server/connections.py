"""Keeps track of the connected WebSocket clients and sends messages to them.
"""
import asyncio
import json

from fastapi import WebSocket

from server import groups, storage

# Every client that is currently online.
connected_clients: list[WebSocket] = []

# Which logged-in user owns each connection. Needed to decide who receives a group message.
client_names: dict[WebSocket, str] = {}

# Only one task at a time may create/send a message or add a new client.
# This prevents lost messages, duplicates and wrong order.
lock = asyncio.Lock()


async def connect(websocket: WebSocket, last_id: int = 0, username: str = "") -> None:
    # Finish the WebSocket handshake.
    await websocket.accept()
    async with lock:
        my_groups = groups.groups_of(username)
        # First tell the client which groups it is in, then send the messages it missed
        # (only from those groups), then add it to the live list. All under the lock.
        await websocket.send_text(json.dumps({"groups": my_groups}))
        for message in storage.messages_after(last_id):
            if message["group"] in my_groups:
                await websocket.send_text(json.dumps(message))
        connected_clients.append(websocket)
        client_names[websocket] = username
    print(f"Client connected. Total: {len(connected_clients)}")


# Called when a client's session ends. Safe to call twice.
def disconnect(websocket: WebSocket) -> None:
    if websocket in connected_clients:
        connected_clients.remove(websocket)
    client_names.pop(websocket, None)
    print(f"Client disconnected. Total: {len(connected_clients)}")


# Called when sending to a client fails.
def _drop_dead_client(client: WebSocket) -> None:
    if client in connected_clients:
        connected_clients.remove(client)
    client_names.pop(client, None)
    print(f"Removed a dead client. Total: {len(connected_clients)}")


async def send_to_all(message: dict) -> None:
    """Send to EVERY connected client, ignoring groups.
    Do not use this for chat messages: use send_to_members, or group privacy breaks."""
    data = json.dumps(message)
    for client in list(connected_clients):
        try:
            await client.send_text(data)
        except Exception:
            _drop_dead_client(client)


async def send_to_members(message: dict) -> None:
    """Send a chat message only to the connected clients that are members of its group."""
    data = json.dumps(message)
    group = message["group"]
    # Loop over a copy, because dead clients are removed during the loop.
    for client in list(connected_clients):
        if not groups.is_member(client_names.get(client, ""), group):
            continue
        try:
            await client.send_text(data)
        except Exception:
            _drop_dead_client(client)
