"""Phase 6: the HTTP path (our second application-layer protocol).

WebSocket (server/main.py) keeps one connection open and the server PUSHES
messages. This file offers the same chat over plain HTTP, where every action
is one request and one response:

    POST /messages               send a message
    GET  /messages?last_id=N     fetch every stored message with id > N (polling)
    GET  /users                  the other registered users (to start a one-to-one chat)

Both use the same JSON message format as the WebSocket path and the same
stored messages (server/storage.py). A message sent here is also pushed to
all connected WebSocket clients, because we go through the same three steps
under the same lock as the WebSocket route in main.py.

Groups: the body may contain "group" (default "general"), exactly like the
WebSocket path. A user can only post in a group they have joined, and
GET /messages only returns messages of the groups the user is in.

Who is sending? The caller proves it with the token from POST /login:
    Authorization: Bearer <token>
As on the WebSocket path, the server takes the sender name from the token,
not from the "sender" field in the body.
"""

from fastapi import APIRouter, Header, HTTPException, Request

from server import connections, groups, storage, users
from server.messages import FORMAT_ERROR, build_message, parse_client_message

router = APIRouter()


def username_from_header(authorization: str) -> str:
    """Turn the header 'Authorization: Bearer <token>' into a username.

    Raises HTTP 401 if the header is missing, is not a Bearer header,
    or the token is unknown (for example after a server restart).
    """
    scheme, _, token = authorization.partition(" ")
    username = None
    if scheme.lower() == "bearer":
        username = users.username_for(token.strip())
    if username is None:
        raise HTTPException(status_code=401, detail="missing or invalid token")
    return username


@router.post("/messages")
async def send_message(request: Request, authorization: str = Header(default="")):
    """Send one message. Body: {"sender": "...", "text": "...", "group": "..."} (group is optional)."""
    username = username_from_header(authorization)

    # Read the body as raw text so we can reuse parse_client_message(),
    # the exact same validation the WebSocket path uses.
    raw = (await request.body()).decode("utf-8", errors="replace")
    try:
        _, text, group = parse_client_message(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail=FORMAT_ERROR)

    # Same rule as the WebSocket path: you can only post in a group you have joined.
    if not groups.is_member(username, group):
        raise HTTPException(status_code=403, detail=f"join the group '{group}' first")

    # The same three steps, under the same lock, as the WebSocket route.
    # The lock stops two messages from getting mixed ids or order.
    async with connections.lock:
        message = build_message(username, text, group)
        storage.save(message)
        await connections.send_to_members(message)

    return message


@router.get("/users")
async def list_users(authorization: str = Header(default="")):
    """The names of all other registered users. Needs the same Bearer token."""
    me = username_from_header(authorization)
    return [name for name in users.all_usernames() if name != me]


@router.get("/messages")
async def fetch_messages(last_id: int = 0, authorization: str = Header(default="")):
    """Return every stored message with id > last_id, oldest first.

    The caller remembers the highest id it has seen and passes it next time,
    exactly like the ?last_id= value of the WebSocket path.
    This is `async def` on purpose: it then runs on the same thread as the
    rest of the server, so it never reads the message list in the middle of
    a write from another thread.
    """
    username = username_from_header(authorization)
    my_groups = groups.groups_of(username)
    return [m for m in storage.messages_after(last_id) if m["group"] in my_groups]