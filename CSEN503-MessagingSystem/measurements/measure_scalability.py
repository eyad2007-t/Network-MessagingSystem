"""Step 4: scalability = how does message delivery time change with the number
of connected clients?

HOW TO RUN (the server must already be running):
    python measurements/measure_scalability.py                      # server on this laptop
    python measurements/measure_scalability.py 192.168.1.5:8000     # server on another machine

METHOD
- For each client count N in CLIENT_COUNTS, open N WebSocket connections.
  Connection 0 is the sender; all N connections (sender included) receive
  every message, because the server sends each message to everyone.
- The sender sends MESSAGES messages, one at a time. For each one we measure
  two times with ONE clock (time.perf_counter), so there is no clock-sync problem:
    first  = until the FIRST client has the message
    last   = until ALL N clients have it  (the number that grows with N)
- The first WARMUP messages of each N are sent but not counted.
- If some client has not received a message after TIMEOUT seconds, that
  message is counted as LOST (it should stay 0).
- Why it grows with N: the server sends to clients one after another while
  holding its lock (server/connections.py), so the last client waits for all
  the earlier ones.
- All N connections use one login token (one benchmark user); the server
  allows many connections per token.

LIMITS (say these in the report)
- On one laptop the load generator and the server share the same CPU, so
  large N partly measures the test script itself. Run the script from a
  second machine on the Wi-Fi for a cleaner picture.
- Our messages stay in chat.db. Stop the server and delete chat.db before the
  final demo.
"""

import asyncio
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import websockets

HOST = sys.argv[1] if len(sys.argv) > 1 else "localhost:8000"
CLIENT_COUNTS = [1, 5, 10, 25, 50, 100]
WARMUP = 5
MESSAGES = 50            # counted messages for each N
TIMEOUT = 5              # seconds to wait for all clients before calling a message lost
RESULTS_FILE = Path(__file__).resolve().parent / "results_scalability.md"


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
    password = "bench-password"
    try:
        http("POST", "/register", body={"username": username, "password": password})
    except urllib.error.HTTPError:
        pass
    return http("POST", "/login", body={"username": username, "password": password})["token"]


def latest_id(token):
    """Post one marker message and return its id, so the clients start after it.
    (GET /messages only shows the user's own groups, so it cannot tell us the newest id.)"""
    return http("POST", "/messages", token, {"sender": "bench", "text": "SCALE-marker"})["id"]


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


async def run_for(n_clients, token):
    """Measure with n_clients connected. Returns (first_ms list, last_ms list, lost)."""
    start_id = latest_id(token)
    sent_at = {}       # text -> time just before sending
    first_at = {}      # text -> time the first client got it
    count = {}         # text -> how many clients have it so far
    all_there = {}     # text -> asyncio.Event, set when all n_clients have it
    last_at = {}       # text -> time the last client got it

    async def reader(ws):
        async for raw in ws:
            text = json.loads(raw).get("text")
            if text in sent_at:
                now = time.perf_counter()
                first_at.setdefault(text, now)
                count[text] = count.get(text, 0) + 1
                if count[text] == n_clients:
                    last_at[text] = now
                    all_there[text].set()

    sockets = []
    tasks = []
    try:
        for _ in range(n_clients):
            ws = await websockets.connect(f"ws://{HOST}/ws?last_id={start_id}&token={token}")
            sockets.append(ws)
            tasks.append(asyncio.create_task(reader(ws)))
        sender = sockets[0]

        first_ms, last_ms, lost = [], [], 0
        for i in range(-WARMUP, MESSAGES):
            text = f"SCALE-{n_clients}-{i}"
            all_there[text] = asyncio.Event()
            sent_at[text] = time.perf_counter()
            await sender.send(json.dumps({"sender": "bench", "text": text}))
            try:
                await asyncio.wait_for(all_there[text].wait(), TIMEOUT)
            except asyncio.TimeoutError:
                if i >= 0:
                    lost += 1
                continue
            if i >= 0:
                first_ms.append((first_at[text] - sent_at[text]) * 1000)
                last_ms.append((last_at[text] - sent_at[text]) * 1000)
        return first_ms, last_ms, lost
    finally:
        for t in tasks:
            t.cancel()
        for ws in sockets:
            await ws.close()


async def main():
    token = get_token("bench_scale")
    rows = []
    for n in CLIENT_COUNTS:
        print(f"running: {n} clients")
        try:
            first_ms, last_ms, lost = await run_for(n, token)
        except Exception as error:      # for example the OS refuses more sockets
            print(f"  stopped at {n} clients: {error!r}")
            break
        rows.append((n, summarize(first_ms), summarize(last_ms), lost))

    lines = [
        "# Scalability results (milliseconds)",
        "",
        f"- date: {datetime.now().isoformat(timespec='seconds')}",
        f"- server: {HOST}",
        f"- counted messages per row: {MESSAGES} (first {WARMUP} of each row are warm-up)",
        "- first = until the first client has the message; last = until ALL clients have it",
        "- lost = messages not received by every client within the timeout",
        "",
        "| clients | n | first mean | last mean | last median | last p95 | last max | lost |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for n, first, last, lost in rows:
        if last is None:
            lines.append(f"| {n} | 0 | no data | | | | | {lost} |")
            continue
        lines.append(
            f"| {n} | {last['n']} | {first['mean']:.1f} | {last['mean']:.1f} | "
            f"{last['median']:.1f} | {last['p95']:.1f} | {last['max']:.1f} | {lost} |"
        )
    text = "\n".join(lines) + "\n"
    print()
    print(text)
    RESULTS_FILE.write_text(text, encoding="utf-8")
    print("saved to", RESULTS_FILE)


asyncio.run(main())
