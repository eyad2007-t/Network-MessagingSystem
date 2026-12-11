"""Metric 1 (latency) and Metric 2 (protocol comparison): push vs polling.

HOW TO RUN (the server must already be running, and nobody else should chat):
    python measurements/measure_latency.py                       # script and server on this laptop
    python measurements/measure_latency.py 192.168.1.5:8000      # server on another machine
    python measurements/measure_latency.py 192.168.1.5:8000 phone   # same, results go to results_latency_phone.md

WHAT IS MEASURED
Latency = the time from just before a message is sent until the receiver has it.
One script is both sender and receiver and uses ONE clock (time.perf_counter),
so there is no clock-sync problem between two machines.

  A  WebSocket send  -> WebSocket push   (receiver holds a WebSocket open)
  B  HTTP send       -> WebSocket push   (POST /messages, receiver holds a WebSocket)
  C  HTTP send       -> HTTP polling     (POST /messages, receiver asks GET /messages
                                          every 0.1 s, 0.5 s and 1.0 s)

Also reported:
  - send cost: until the SENDER gets its confirmation (A: the WebSocket echo,
    B: the HTTP response),
  - the cost of polling: how many GET requests were made per second, and how many
    of them came back empty (nothing new).

METHOD
- 100 counted messages for A and B, 50 for each polling interval in C.
  The first WARMUP messages of every scenario are sent but not counted.
- Messages are sent one at a time. Each one waits until the receiver has it
  (or TIMEOUT seconds, then it counts as lost).
- In C the next message is sent after a RANDOM pause between 0 and one poll
  interval. Without it, every send would start right after a poll and the
  result would not show the real average wait.
- HTTP uses one keep-alive connection per client (as a browser does), so the
  numbers do not include a new TCP handshake for every request.
- Setup (register, login, one marker message) is not timed.

LIMITS (say these in the report)
- The HTTP calls run in worker threads, so each timing includes a thread
  hand-off of a small fraction of a millisecond.
- If the script runs on the same laptop as the server, they share the CPU.
- On Windows, sleep timing can be coarse (about 15 ms), which affects the
  short poll interval slightly.
- Our messages stay in chat.db. Stop the server and delete chat.db before the demo.
"""

import asyncio
import http.client
import json
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import websockets

HOST = sys.argv[1] if len(sys.argv) > 1 else "localhost:8000"
LABEL = sys.argv[2] if len(sys.argv) > 2 else ""
WARMUP = 5
MESSAGES_PUSH = 100      # counted messages for A and for B
MESSAGES_POLL = 50       # counted messages for each polling interval in C
POLL_INTERVALS = [0.1, 0.5, 1.0]   # seconds
TIMEOUT = 5              # seconds to wait for one message before calling it lost
RUN = str(int(time.time()))        # makes the test texts unique for every run
RESULTS_FILE = Path(__file__).resolve().parent / (
    f"results_latency_{LABEL}.md" if LABEL else "results_latency.md"
)


# ---------- setup helpers (not timed) ----------

def api(method, path, token=None, body=None):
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
    password = "bench-password"
    try:
        api("POST", "/register", body={"username": username, "password": password})
    except urllib.error.HTTPError:
        pass   # already registered
    return api("POST", "/login", body={"username": username, "password": password})["token"]


def marker_id(token):
    """Post one marker message and return its id, so the receiver starts after it.
    (GET /messages only shows the user's own groups, so it cannot tell us the newest id.)"""
    return api("POST", "/messages", token, {"sender": "bench", "text": f"LAT-{RUN}-marker"})["id"]


def summarize(values):
    if not values:
        return None
    values = sorted(values)
    return {
        "n": len(values),
        "mean": statistics.mean(values),
        "median": statistics.median(values),
        "p95": values[int(0.95 * (len(values) - 1))],
        "max": values[-1],
    }


# ---------- timed pieces ----------

class HttpClient:
    """One keep-alive HTTP connection, used from a worker thread."""

    def __init__(self, token):
        self.token = token
        self.requests = 0
        self.conn = http.client.HTTPConnection(HOST, timeout=10)

    def call(self, method, path, body=None):
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + self.token}
        data = json.dumps(body) if body is not None else None
        for attempt in (1, 2):
            try:
                self.requests += 1
                self.conn.request(method, path, body=data, headers=headers)
                response = self.conn.getresponse()
                payload = response.read()
                break
            except (http.client.HTTPException, OSError):
                # the server closed an idle connection: open a new one and try once more
                self.conn.close()
                self.conn = http.client.HTTPConnection(HOST, timeout=10)
                if attempt == 2:
                    raise
        if response.status != 200:
            raise RuntimeError(f"{method} {path} -> HTTP {response.status}: {payload[:100]!r}")
        return json.loads(payload)


def post_and_stamp(client, text):
    """Send one message over HTTP. Returns the time the HTTP response arrived."""
    client.call("POST", "/messages", {"sender": "bench", "text": text})
    return time.perf_counter()


def poll_once(client, last_id):
    """One GET /messages. Returns the messages and the time the response arrived."""
    messages = client.call("GET", f"/messages?last_id={last_id}")
    return messages, time.perf_counter()


class Arrivals:
    """Remembers when each test message reached one receiver."""

    def __init__(self):
        self.times = {}
        self.events = {}

    def expect(self, text):
        self.events[text] = asyncio.Event()

    def got(self, text, when=None):
        if text in self.events and text not in self.times:
            self.times[text] = when if when is not None else time.perf_counter()
            self.events[text].set()

    async def wait(self, text):
        await asyncio.wait_for(self.events[text].wait(), TIMEOUT)
        return self.times[text]


async def read_ws(ws, arrivals):
    async for raw in ws:
        text = json.loads(raw).get("text")
        if text is not None:
            arrivals.got(text)


# ---------- scenarios ----------

async def run_push(mode, n_messages):
    """A (mode 'ws') or B (mode 'http'): the receiver gets the message by WebSocket push.
    Returns (delivery_ms, confirm_ms, lost)."""
    send_token = get_token("bench_lat_send")
    recv_token = get_token("bench_lat_recv")
    start_id = marker_id(send_token)

    delivered, confirmed = Arrivals(), Arrivals()
    recv_ws = await websockets.connect(f"ws://{HOST}/ws?last_id={start_id}&token={recv_token}")
    tasks = [asyncio.create_task(read_ws(recv_ws, delivered))]
    send_ws, client = None, None
    if mode == "ws":
        send_ws = await websockets.connect(f"ws://{HOST}/ws?last_id={start_id}&token={send_token}")
        tasks.append(asyncio.create_task(read_ws(send_ws, confirmed)))   # the echo is the confirmation
    else:
        client = HttpClient(send_token)

    delivery_ms, confirm_ms, lost = [], [], 0
    try:
        for i in range(-WARMUP, n_messages):
            text = f"LAT-{RUN}-{mode}-{i}"
            delivered.expect(text)
            confirmed.expect(text)
            t0 = time.perf_counter()
            if mode == "ws":
                await send_ws.send(json.dumps({"sender": "bench", "text": text}))
                post = None
            else:
                post = asyncio.create_task(asyncio.to_thread(post_and_stamp, client, text))
            try:
                t_delivered = await delivered.wait(text)
                if mode == "ws":
                    t_confirmed = await confirmed.wait(text)
                else:
                    t_confirmed = await asyncio.wait_for(post, TIMEOUT)
            except asyncio.TimeoutError:
                if i >= 0:
                    lost += 1
                continue
            if i >= 0:
                delivery_ms.append((t_delivered - t0) * 1000)
                confirm_ms.append((t_confirmed - t0) * 1000)
            await asyncio.sleep(random.uniform(0, 0.05))
        return delivery_ms, confirm_ms, lost
    finally:
        for task in tasks:
            task.cancel()
        await recv_ws.close()
        if send_ws:
            await send_ws.close()


async def run_poll(interval, n_messages):
    """C: HTTP send, the receiver polls GET /messages every `interval` seconds.
    Returns (delivery_ms, lost, get_requests, empty_get_requests, seconds)."""
    send_token = get_token("bench_lat_send")
    recv_token = get_token("bench_lat_recv")
    start_id = marker_id(send_token)

    arrivals = Arrivals()
    sender = HttpClient(send_token)
    poller = HttpClient(recv_token)

    empty = [0]   # GET requests that returned nothing new

    async def poll_loop():
        last_id = start_id
        while True:
            messages, when = await asyncio.to_thread(poll_once, poller, last_id)
            if not messages:
                empty[0] += 1
            for message in messages:
                last_id = max(last_id, message["id"])
                arrivals.got(message["text"], when)
            await asyncio.sleep(interval)

    poll_task = asyncio.create_task(poll_loop())
    delivery_ms, lost = [], 0
    started = time.perf_counter()
    try:
        for i in range(-WARMUP, n_messages):
            text = f"LAT-{RUN}-poll{interval}-{i}"
            arrivals.expect(text)
            t0 = time.perf_counter()
            await asyncio.to_thread(post_and_stamp, sender, text)
            try:
                t_delivered = await arrivals.wait(text)
            except asyncio.TimeoutError:
                if i >= 0:
                    lost += 1
                continue
            if i >= 0:
                delivery_ms.append((t_delivered - t0) * 1000)
            # random pause, so sending is not locked to the polling cycle
            await asyncio.sleep(random.uniform(0, interval))
        return delivery_ms, lost, poller.requests, empty[0], time.perf_counter() - started
    finally:
        poll_task.cancel()


# ---------- report ----------

def row(label, s, lost, extra=""):
    if s is None:
        return f"| {label} | 0 | no data | | | | {lost} | {extra} |"
    return (f"| {label} | {s['n']} | {s['mean']:.2f} | {s['median']:.2f} | "
            f"{s['p95']:.2f} | {s['max']:.2f} | {lost} | {extra} |")


async def main():
    print(f"server: {HOST}   (about 2 minutes)")
    print("A: WebSocket send -> WebSocket push")
    a_deliver, a_confirm, a_lost = await run_push("ws", MESSAGES_PUSH)
    print("B: HTTP send -> WebSocket push")
    b_deliver, b_confirm, b_lost = await run_push("http", MESSAGES_PUSH)
    polls = []
    for interval in POLL_INTERVALS:
        print(f"C: HTTP send -> HTTP polling every {interval} s")
        deliver, lost, gets, empty, seconds = await run_poll(interval, MESSAGES_POLL)
        polls.append((interval, deliver, lost, gets, empty, seconds))

    lines = [
        "# Latency results (milliseconds)",
        "",
        f"- date: {datetime.now().isoformat(timespec='seconds')}",
        f"- server: {HOST}",
        f"- label: {LABEL or 'none'}",
        f"- counted messages: {MESSAGES_PUSH} for A and B, {MESSAGES_POLL} for each polling interval in C "
        f"(the first {WARMUP} of each are warm-up)",
        "- latency = from just before sending until the receiver has the message (one clock)",
        "- lost = message not received within the timeout",
        "",
        "## Delivery latency (Metric 1, and Metric 2 for push vs polling)",
        "",
        "| scenario | n | mean | median | p95 | max | lost | mean / poll interval |",
        "|---|---|---|---|---|---|---|---|",
        row("A: WebSocket send, WebSocket push", summarize(a_deliver), a_lost),
        row("B: HTTP send, WebSocket push", summarize(b_deliver), b_lost),
    ]
    for interval, deliver, lost, gets, empty, seconds in polls:
        s = summarize(deliver)
        ratio = f"{s['mean'] / (interval * 1000):.2f}" if s else ""
        lines.append(row(f"C: HTTP send, HTTP polling every {interval} s", s, lost, ratio))
    lines += [
        "",
        "## Send cost (until the sender is confirmed)",
        "",
        "| scenario | n | mean | median | p95 | max | lost | |",
        "|---|---|---|---|---|---|---|---|",
        row("A: WebSocket echo to the sender", summarize(a_confirm), a_lost),
        row("B: HTTP response to the sender", summarize(b_confirm), b_lost),
        "",
        "## Polling cost",
        "",
        "| poll interval (s) | run time (s) | GET requests | empty GET requests | GET requests per second |",
        "|---|---|---|---|---|",
    ]
    for interval, deliver, lost, gets, empty, seconds in polls:
        lines.append(f"| {interval} | {seconds:.1f} | {gets} | {empty} | {gets / seconds:.1f} |")
    lines += [
        "",
        "A client that polls makes about one request per interval whether or not anything",
        "is new, so the number of requests per second is set by the interval, not by how",
        "much is said. WebSocket push makes no requests while nothing is sent.",
        "Few requests come back empty here because we send messages all the time;",
        "in a quiet chat almost every poll would be empty.",
    ]
    text = "\n".join(lines) + "\n"
    print()
    print(text)
    RESULTS_FILE.write_text(text, encoding="utf-8")
    print("saved to", RESULTS_FILE)


asyncio.run(main())
