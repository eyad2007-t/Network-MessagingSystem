import json
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from server import connections, group_actions, groups, metrics, storage, users
from server.messages import FORMAT_ERROR, build_message, parse_client_message

app = FastAPI()
app.include_router(metrics.router)
app.include_router(users.router)

TEST_PAGE = Path(__file__).resolve().parent.parent / "client" / "test.html"
CHAT_PAGE = Path(__file__).resolve().parent.parent / "client" / "index.html"


@app.get("/")
def root():
    return {"status": "server is reachable"}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, last_id: int = 0, token: str = ""):
    username = users.username_for(token)
    if username is None:
        await websocket.close(code=1008)
        return
    try:
        await connections.connect(websocket, last_id, username)
        while True:
            raw = await websocket.receive_text()
            # Group chat: control messages such as {"action": "join"} are handled here.
            if await group_actions.handle_control(websocket, username, raw):
                continue
            try:
                _, text, group = parse_client_message(raw)
            except ValueError:
                await websocket.send_text(json.dumps({"error": FORMAT_ERROR}))
                continue
            # Group chat: a user can only post in a group they have joined.
            if not groups.is_member(username, group):
                await websocket.send_text(json.dumps({"error": f"join the group '{group}' first"}))
                continue
            async with connections.lock:
                message = build_message(username, text, group)
                storage.save(message)
                await connections.send_to_members(message)
    except WebSocketDisconnect:
        pass
    finally:
        connections.disconnect(websocket)


@app.get("/test", response_class=HTMLResponse)
def test_page():
    return TEST_PAGE.read_text(encoding="utf-8")


@app.get("/app", response_class=HTMLResponse)
def chat_page():
    return CHAT_PAGE.read_text(encoding="utf-8")
