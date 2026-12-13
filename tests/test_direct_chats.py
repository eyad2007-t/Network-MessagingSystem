"""Checks for ONE-TO-ONE chats and for sending text exactly as typed.

HOW TO RUN (the server must already be running):
    python tests/test_direct_chats.py                     # server on this laptop
    python tests/test_direct_chats.py 192.168.1.5:8000    # server on another machine

WHAT IT CHECKS
  1  A one-to-one chat reaches only the two people in it (a third, connected user
     sees nothing), works in both directions, and a "general" message never
     appears in it.
  2  A person who is offline gets the chat and its messages when reconnecting,
     each exactly once, even if the chat was opened while they were offline.
  3  The chat is private: a stranger cannot join it or post in it, and HTTP
     GET /messages does not show it to them.
  4  Text arrives exactly as typed: new lines, leading and trailing spaces, tabs,
     Arabic, quotes, braces, backslashes and a literal \\n.
  5  Wrong requests are refused: unknown user, chatting with yourself, ":" in a name.

The test users and messages stay in chat.db. Delete chat.db before the final demo.
"""
import asyncio
import json
import sys
import time
import urllib.error
import urllib.request

import websockets

HOST = sys.argv[1] if len(sys.argv) > 1 else "localhost:8000"
RUN = str(int(time.time()))


def http(method, path, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(f"http://{HOST}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read())


def make_user(name, tag):
    """Register and log in. `tag` keeps the users of each test separate. Returns (username, token)."""
    name = f"{name}{tag}{RUN}"
    account = {"username": name, "password": "test-password"}
    http("POST", "/register", body=account)
    return name, http("POST", "/login", body=account)["token"]


async def connect(token, last_id=0):
    return await websockets.connect(f"ws://{HOST}/ws?last_id={last_id}&token={token}")


async def drain(ws, wait=0.6):
    """Everything the server sends within `wait` seconds of silence."""
    received = []
    try:
        while True:
            received.append(json.loads(await asyncio.wait_for(ws.recv(), wait)))
    except asyncio.TimeoutError:
        return received


def texts(frames):
    return [f["text"] for f in frames if "text" in f]


async def open_dm(ws, other):
    await ws.send(json.dumps({"action": "dm", "user": other}))


def dm_group(frames):
    """The one-to-one chat name from the last {"groups": [...]} frame."""
    names = [g for f in frames if "groups" in f for g in f["groups"] if g.startswith("dm:")]
    return names[-1] if names else None


async def test_1_delivery():
    (a, ta), (b, tb), (c, tc) = make_user("alice", "1"), make_user("bob", "1"), make_user("carol", "1")
    wa, wb, wc = await connect(ta), await connect(tb), await connect(tc)
    await drain(wa), await drain(wb), await drain(wc)
    problems = []
    await open_dm(wa, b)
    fa, fb, fc = await drain(wa), await drain(wb), await drain(wc)
    group = dm_group(fa)
    if not group or dm_group(fb) != group:
        problems.append("both people must see the new chat at once (bob is online)")
    if dm_group(fc):
        problems.append("carol must not see the chat")
    # one after the other, so the order we expect is well defined
    await wa.send(json.dumps({"sender": a, "text": "hi bob", "group": group}))
    await drain(wa), await drain(wb)
    await wb.send(json.dumps({"sender": b, "text": "hi alice", "group": group}))
    await drain(wa), await drain(wb)
    await wa.send(json.dumps({"sender": a, "text": "to everyone", "group": "general"}))
    await asyncio.sleep(0.3)
    fa, fb, fc = await drain(wa), await drain(wb), await drain(wc)
    if texts(fa) != ["to everyone"] or texts(fb) != ["to everyone"]:
        problems.append(f"alice and bob must get the general message once: alice={texts(fa)} bob={texts(fb)}")
    if texts(fc) != ["to everyone"]:
        problems.append(f"carol may only get the general message, got {texts(fc)}")
    if any(f.get("group") == group for f in fc if "text" in f):
        problems.append("a one-to-one message reached carol")
    for ws in (wa, wb, wc):
        await ws.close()
    return problems, "3 users, alice and bob chat, carol sees nothing"


async def test_2_offline():
    (a, ta), (b, tb), (d, td) = make_user("alice", "2"), make_user("bob", "2"), make_user("dave", "2")
    wa, wb = await connect(ta), await connect(tb)
    await drain(wa), await drain(wb)
    await open_dm(wa, b)
    group = dm_group(await drain(wa))
    await drain(wb)
    await wa.send(json.dumps({"sender": a, "text": "before", "group": group}))
    seen = await drain(wb)
    last = max(f["id"] for f in seen if "id" in f)
    await wb.close()                                   # bob goes offline
    problems = []
    for n in (1, 2, 3):
        await wa.send(json.dumps({"sender": a, "text": f"while away {n}", "group": group}))
    await drain(wa)
    wb = await connect(tb, last)                       # bob is back
    got = await drain(wb)
    if texts(got) != ["while away 1", "while away 2", "while away 3"]:
        problems.append(f"bob must get the 3 missed messages once, got {texts(got)}")
    # the chat is opened while dave is offline
    wd = await connect(td)
    last_d = max([f["id"] for f in await drain(wd) if "id" in f] or [0])
    await wd.close()
    await open_dm(wa, d)
    group_d = dm_group(await drain(wa))
    await wa.send(json.dumps({"sender": a, "text": "hello dave", "group": group_d}))
    await drain(wa)
    wd = await connect(td, last_d)
    got = await drain(wd)
    if dm_group(got) != group_d or texts(got) != ["hello dave"]:
        problems.append(f"dave must get the chat and its message once, got {got}")
    for ws in (wa, wb, wd):
        await ws.close()
    return problems, "offline user gets the missed messages once"


async def test_3_private():
    (a, ta), (b, tb), (c, tc) = make_user("alice", "3"), make_user("bob", "3"), make_user("carol", "3")
    wa, wc = await connect(ta), await connect(tc)
    await drain(wa), await drain(wc)
    await open_dm(wa, b)
    group = dm_group(await drain(wa))
    await wa.send(json.dumps({"sender": a, "text": "secret", "group": group}))
    await drain(wa)
    problems = []
    await wc.send(json.dumps({"action": "join", "group": group}))
    if not any("error" in f for f in await drain(wc)):
        problems.append("carol must not be able to join the chat")
    await wc.send(json.dumps({"sender": c, "text": "intruder", "group": group}))
    if not any("error" in f for f in await drain(wc)):
        problems.append("carol must not be able to post in the chat")
    await wc.send(json.dumps({"action": "join", "group": "DM:x:y"}))
    if not any("error" in f for f in await drain(wc)):
        problems.append('a normal group name starting with "dm:" must be refused')
    if any(m["text"] == "secret" for m in http("GET", "/messages?last_id=0", tc)):
        problems.append("HTTP GET /messages shows the chat to carol")
    if c in http("GET", "/users", tc) or a not in http("GET", "/users", tc):
        problems.append("GET /users must list the other users, not yourself")
    for ws in (wa, wc):
        await ws.close()
    return problems, "a third user cannot join, post or read"


async def test_4_exact_text():
    (a, ta), (b, tb) = make_user("alice", "4"), make_user("bob", "4")
    wa, wb = await connect(ta), await connect(tb)
    await drain(wa), await drain(wb)
    await open_dm(wa, b)
    group = dm_group(await drain(wa))
    await drain(wb)
    samples = [
        "line one\nline two\n\nline four",
        "   leading and trailing   ",
        "two  spaces   and\ttab",
        "مرحبا بالعالم",
        'quote " apostrophe \' brace {} pipe | backslash \\ literal \\n and \\t',
        "last line ends with a new line\n",
    ]
    for text in samples:
        await wa.send(json.dumps({"sender": a, "text": text, "group": group}))
    got = texts(await drain(wb))
    problems = [f"changed: {want!r} became {have!r}" for want, have in zip(samples, got) if want != have]
    if len(got) != len(samples):
        problems.append(f"expected {len(samples)} messages, got {len(got)}")
    for ws in (wa, wb):
        await ws.close()
    return problems, f"{len(samples)} special texts arrive exactly as typed"


async def test_5_refused():
    (a, ta), (b, tb) = make_user("alice", "5"), make_user("bob", "5")
    wa = await connect(ta)
    await drain(wa)
    problems = []
    for target in ("nobody" + RUN, a, "", None):
        await wa.send(json.dumps({"action": "dm", "user": target}))
        if not any("error" in f for f in await drain(wa, 0.4)):
            problems.append(f"a chat with {target!r} must be refused")
    try:
        http("POST", "/register", body={"username": "a:b" + RUN, "password": "x"})
        problems.append('a user name with ":" must be refused')
    except urllib.error.HTTPError as error:
        if error.code != 400:
            problems.append(f"expected HTTP 400, got {error.code}")
    await wa.close()
    return problems, "unknown user, yourself, empty and ':' are refused"


async def main():
    tests = [
        ("1 delivery only to the two people", test_1_delivery),
        ("2 offline user catches up", test_2_offline),
        ("3 the chat is private", test_3_private),
        ("4 text arrives exactly as typed", test_4_exact_text),
        ("5 wrong requests are refused", test_5_refused),
    ]
    failed = 0
    for name, test in tests:
        try:
            problems, info = await test()
        except Exception as error:
            problems, info = [f"test crashed: {error!r}"], ""
        if problems:
            failed += 1
            print(f"FAIL  {name}  ({info})")
            for p in problems:
                print("      -", p)
        else:
            print(f"PASS  {name}  ({info})")
    print()
    print("ALL PASSED" if failed == 0 else f"{failed} TEST(S) FAILED")
    sys.exit(1 if failed else 0)


asyncio.run(main())
