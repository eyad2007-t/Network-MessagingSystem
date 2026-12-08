import json
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from server import connections, http_api, metrics, storage, users
from server.messages import FORMAT_ERROR, build_message, parse_client_message

app = FastAPI()
app.include_router(metrics.router)
app.include_router(users.router)
app.include_router(http_api.router)

TEST_PAGE = Path(__file__).resolve().parent.parent / "client" / "test.html"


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
        await connections.connect(websocket, last_id)
        while True:
            raw = await websocket.receive_text()
            try:
                _, text = parse_client_message(raw)
            except ValueError:
                await websocket.send_text(json.dumps({"error": FORMAT_ERROR}))
                continue
            async with connections.lock:
                message = build_message(username, text)
                storage.save(message)
                await connections.send_to_all(message)
    except WebSocketDisconnect:
        pass
    finally:
        connections.disconnect(websocket)


@app.get("/test", response_class=HTMLResponse)
def test_page():
    return TEST_PAGE.read_text(encoding="utf-8")