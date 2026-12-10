"""Step 3: checks for NO MESSAGE LOSS and NO MESSAGE DUPLICATION.

HOW TO RUN (the server must already be running, and nobody else should chat
while the test runs):
    python tests/test_no_loss_no_duplication.py                    # server on this laptop
    python tests/test_no_loss_no_duplication.py 192.168.1.5:8000   # server on another machine

WHAT "LOSS" AND "DUPLICATION" MEAN HERE
The server gives every message an id (1, 2, 3, ...) with no gaps. So a client
has the complete, correct history exactly when the ids it received are
consecutive: start+1, start+2, ... with no id missing (loss), no id twice
(duplication) and none out of order. We also check that every text we sent
is among the received ones.

TESTS
  1  Concurrent senders, many receivers: 3 WebSocket senders and 3 HTTP senders
     send at the same time; 4 WebSocket receivers must each get every message once.
  2  Reconnect catch-up: a client goes offline, messages are sent meanwhile, it
     reconnects with ?last_id= and must get exactly the missed ones once.
  3  HTTP polling: a client that polls GET /messages?last_id= must see every
     message once while the senders keep sending.
  4  Closed socket: one client closes abruptly in the middle of sending; all
     the others must still receive everything.

Our messages have text "TEST-<run>-..." and stay in chat.db. Stop the server
and delete chat.db before the final demo.
"""

import asyncio
import json
import sys
import time
import urllib.error
import urllib.request

import websockets

HOST = sys.argv[1] if len(sys.argv) > 1 else "localhost:8000"
RUN = str(int(time.time()))          # makes our texts unique in every run
PER_SENDER = 20                      # messages each sender sends
SETTLE_TIMEOUT = 10                  # seconds to wait for the last messages


# ---------- small helpers (same idea as measurements/measure_latency.py) ----------

def http(method, path, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"http://{HOST}{path}", data=data, headers=headers, method=method
    )
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read())


def get_token(username):
    password = "test-password"
    try:
        http("POST", "/register", body={"username": username, "password": password})
    except urllib.error.HTTPError:
        pass  # already registered by an earlier run
    return http("POST", "/login", body={"username": username, "password": password})["token"]


def latest_id(token):
    """The id to start counting from.

    We post one marker message and use ITS id. We cannot read the newest id
    from GET /messages any more, because that only returns the groups this
    user is in, so a newer message in another group would give a wrong start.
    """
    marker = http("POST", "/messages", token, {"sender": "t", "text": f"TEST-{RUN}-marker"})
    return marker["id"]


def open_ws(token, last_id):
    return websockets.connect(f"ws://{HOST}/ws?last_id={last_id}&token={token}")


class Collector:
    """A WebSocket client that keeps reading and stores every message it gets.

    It MUST keep reading: the server sends to everyone while holding its lock,
    so a client that never reads could stall the whole server.
    """

    def __init__(self, token, last_id):
        self.token = token
        self.last_id = last_id
        self.received = []        # every message, in arrival order
        self.ws = None
        self.task = None

    async def start(self):
        self.ws = await open_ws(self.token, self.last_id)
        self.task = asyncio.create_task(self._read())

    async def _read(self):
        try:
            async for raw in self.ws:
                data = json.loads(raw)
                if "id" in data:
                    self.received.append(data)
        except websockets.ConnectionClosed:
            pass

    async def stop(self):
        await self.ws.close()
        await self.task


def check_history(name, messages, start_id, expected_texts):
    """Return a list of problems (empty list = this client's history is correct)."""
    problems = []
    ids = [m["id"] for m in messages]
    if len(ids) != len(set(ids)):
        problems.append(f"{name}: DUPLICATION, an id arrived more than once")
    if ids != sorted(ids):
        problems.append(f"{name}: wrong ORDER, ids did not arrive in increasing order")
    wanted = list(range(start_id + 1, start_id + 1 + len(set(ids))))
    if sorted(set(ids)) != wanted:
        problems.append(f"{name}: LOSS, ids are not consecutive after {start_id}")
    got_texts = {m["text"] for m in messages}
    missing = expected_texts - got_texts
    if missing:
        problems.append(f"{name}: LOSS, {len(missing)} of our messages never arrived")
    return problems


async def wait_until(condition, timeout=SETTLE_TIMEOUT):
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.05)
    return condition()


async def send_ws(token, start_id, tag, n):
    """One WebSocket sender: sends n messages, reading its own echoes meanwhile."""
    me = Collector(token, start_id)
    await me.start()
    for i in range(n):
        await me.ws.send(json.dumps({"sender": "t", "text": f"TEST-{RUN}-{tag}-{i}"}))
        await asyncio.sleep(0)
    await asyncio.sleep(0.5)       # let our own echoes arrive before closing
    await me.stop()


async def send_http(token, tag, n):
    for i in range(n):
        body = {"sender": "t", "text": f"TEST-{RUN}-{tag}-{i}"}
        await asyncio.to_thread(http, "POST", "/messages", token, body)


def texts_for(tags):
    return {f"TEST-{RUN}-{tag}-{i}" for tag in tags for i in range(PER_SENDER)}


# ---------- the tests ----------

async def test_1_concurrent():
    token = get_token("test_user")
    start_id = latest_id(token)
    receivers = [Collector(token, start_id) for _ in range(4)]
    for r in receivers:
        await r.start()
    ws_tags = ["ws1", "ws2", "ws3"]
    http_tags = ["http1", "http2", "http3"]
    await asyncio.gather(
        *[send_ws(token, start_id, t, PER_SENDER) for t in ws_tags],
        *[send_http(token, t, PER_SENDER) for t in http_tags],
    )
    expected = texts_for(ws_tags + http_tags)
    await wait_until(lambda: all(len(expected - {m["text"] for m in r.received}) == 0
                                 for r in receivers))
    problems = []
    for index, r in enumerate(receivers):
        problems += check_history(f"receiver {index}", r.received, start_id, expected)
    for r in receivers:
        await r.stop()
    return problems, f"{len(expected)} messages sent by 6 senders to 4 receivers"


async def test_2_reconnect():
    token = get_token("test_user")
    start_id = latest_id(token)
    client = Collector(token, start_id)
    await client.start()
    await asyncio.to_thread(http, "POST", "/messages", token,
                            {"sender": "t", "text": f"TEST-{RUN}-before-0"})
    await wait_until(lambda: len(client.received) >= 1)
    last_seen = client.received[-1]["id"]
    await client.stop()                                  # the client goes offline

    for i in range(10):                                  # sent while it is offline
        await asyncio.to_thread(http, "POST", "/messages", token,
                                {"sender": "t", "text": f"TEST-{RUN}-offline-{i}"})

    back = Collector(token, last_seen)                   # reconnects with last_id
    await back.start()
    expected = {f"TEST-{RUN}-offline-{i}" for i in range(10)}
    await wait_until(lambda: expected <= {m["text"] for m in back.received})
    problems = check_history("reconnected client", back.received, last_seen, expected)
    if len(back.received) != 10:
        problems.append(f"reconnected client: expected exactly 10 messages, got {len(back.received)}")
    await back.stop()
    return problems, "10 messages sent while offline, received after reconnect"


async def test_3_polling():
    token = get_token("test_user")
    start_id = latest_id(token)
    seen = []                                            # every message the poller got
    done = False

    async def poller():
        last_id = start_id
        while not done:
            messages = await asyncio.to_thread(http, "GET", f"/messages?last_id={last_id}", token)
            for m in messages:
                last_id = max(last_id, m["id"])
                seen.append(m)
            await asyncio.sleep(0.2)

    task = asyncio.create_task(poller())
    tags = ["poll1", "poll2"]
    await asyncio.gather(*[send_http(token, t, PER_SENDER) for t in tags])
    expected = texts_for(tags)
    await wait_until(lambda: expected <= {m["text"] for m in seen})
    done = True
    await task
    return check_history("poller", seen, start_id, expected), \
        f"{len(expected)} messages, poll every 0.2 s"


async def test_4_closed_socket():
    token = get_token("test_user")
    start_id = latest_id(token)
    survivors = [Collector(token, start_id) for _ in range(3)]
    victim = Collector(token, start_id)
    for c in survivors + [victim]:
        await c.start()

    async def kill_victim():
        await asyncio.sleep(0.3)
        victim.ws.transport.abort()    # close the TCP connection without a proper goodbye

    tags = ["kill1", "kill2"]
    await asyncio.gather(kill_victim(), *[send_http(token, t, PER_SENDER) for t in tags])
    expected = texts_for(tags)
    await wait_until(lambda: all(expected <= {m["text"] for m in s.received} for s in survivors))
    problems = []
    for index, s in enumerate(survivors):
        problems += check_history(f"survivor {index}", s.received, start_id, expected)
    for s in survivors:
        await s.stop()
    return problems, "one client aborted mid-run, 3 others must get everything"


async def main():
    tests = [
        ("1 concurrent senders", test_1_concurrent),
        ("2 reconnect catch-up", test_2_reconnect),
        ("3 HTTP polling", test_3_polling),
        ("4 closed socket", test_4_closed_socket),
    ]
    failed = 0
    for name, test in tests:
        try:
            problems, info = await test()
        except Exception as error:               # a crash is a failure, never a pass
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
