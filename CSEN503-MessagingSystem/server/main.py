"""Entry point of the server. Creates the app, plugs in the other modules,
and handles the WebSocket protocol (our first application-layer protocol).
"""
import json
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from server import connections, group_actions, groups, http_api, metrics, storage, users
from server.messages import FORMAT_ERROR, build_message, parse_client_message

# Each feature lives in its own file and registers its HTTP routes here.
app = FastAPI()
app.include_router(metrics.router)
app.include_router(users.router)
app.include_router(http_api.router)

CHAT_PAGE = Path(__file__).resolve().parent.parent / "client" / "index.html"


# Simple check that a phone can reach the laptop over the network.
@app.get("/")
def root():
    return {"status": "server is reachable"}


# One copy of this function runs for each connected client.
# last_id = newest message the client already has; token = proof of login.
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, last_id: int = 0, token: str = ""):
    # Reject unknown tokens. 1008 is the WebSocket code for "policy violation".
    username = users.username_for(token)
    if username is None:
        await websocket.close(code=1008)
        return
    try:
        # Accept the socket, send missed messages, then add it to the live list.
        await connections.connect(websocket, last_id, username)
        while True:
            # Wait for this client's next frame. Other clients are served meanwhile.
            raw = await websocket.receive_text()
            # "join group" requests are handled separately from chat messages.
            if await group_actions.handle_control(websocket, username, raw):
                continue
            try:
                # The client's "sender" field is ignored: the name comes from the login.
                _, text, group = parse_client_message(raw)
            except ValueError:
                await websocket.send_text(json.dumps({"error": FORMAT_ERROR}))
                continue
            # Only members may post in a group.
            if not groups.is_member(username, group):
                await websocket.send_text(json.dumps({"error": f"join the group '{group}' first"}))
                continue
            # Create, save and send as one unit, so ids reach clients in order
            # and a client that is connecting cannot miss this message.
            async with connections.lock:
                message = build_message(username, text, group)
                storage.save(message)
                await connections.send_to_members(message)
    # The client closed the connection. This is normal, not an error.
    except WebSocketDisconnect:
        pass
    # Always remove the socket, so the other clients are not affected.
    finally:
        connections.disconnect(websocket)


# Serves the chat web page that the phones open.
@app.get("/app", response_class=HTMLResponse)
def chat_page():
    return CHAT_PAGE.read_text(encoding="utf-8")