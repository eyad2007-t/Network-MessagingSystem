"""Comparison for an additional feature: what does saving messages to the database cost?

Run from the project folder:   python measurements/measure_database.py
You do NOT need to start the server: this script starts its own, and works on a
temporary copy of the project, so your real chat.db is never touched.

Two cases, same server code:
  ON  - normal: every message is written to SQLite before it is sent
  OFF - storage.save is replaced so the message is only kept in memory
Latency = from just before one client sends until a second client receives it.
"""
import asyncio
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1:8765"
ROUNDS = 3       # ON and OFF take turns, so a busy moment on the laptop affects both
MESSAGES = 100   # counted messages per case in each round
WARMUP = 5       # sent first and not counted

# The program that runs the test server
SERVER = """
import sys, uvicorn
from server import storage
if sys.argv[1] == "off":
    storage.save = storage.messages.append    # keep in memory only
from server.main import app
uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")
"""


def post(path, body):
    request = urllib.request.Request(
        f"http://{HOST}{path}", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read())


def wait_for_server():
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://{HOST}/")
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("the test server did not start")


def get_token(username):
    account = {"username": username, "password": "bench"}
    post("/register", account)
    return post("/login", account)["token"]


async def send_and_time():
    sender_url = f"ws://{HOST}/ws?token={get_token('sender')}"
    receiver_url = f"ws://{HOST}/ws?token={get_token('receiver')}"
    times = []
    async with websockets.connect(sender_url) as sender, websockets.connect(receiver_url) as receiver:
        for i in range(WARMUP + MESSAGES):
            start = time.perf_counter()
            await sender.send(json.dumps({"sender": "sender", "text": f"message {i}"}))
            await asyncio.wait_for(receiver.recv(), 5)
            elapsed = (time.perf_counter() - start) * 1000
            await asyncio.wait_for(sender.recv(), 5)    # the sender's own copy
            if i >= WARMUP:
                times.append(elapsed)
    return times


def run_case(mode):
    """Start a fresh server with an empty database, measure, stop it."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for name in ("server", "client"):
            shutil.copytree(ROOT / name, Path(folder) / name)
        server = subprocess.Popen([sys.executable, "-c", SERVER, mode], cwd=folder)
        try:
            wait_for_server()
            return asyncio.run(send_and_time())
        finally:
            server.terminate()
            server.wait()


def row(label, values):
    values = sorted(values)
    p95 = values[int(0.95 * (len(values) - 1))]
    return (f"| {label} | {len(values)} | {statistics.mean(values):.2f} | "
            f"{statistics.median(values):.2f} | {p95:.2f} | {values[-1]:.2f} |")


def main():
    results = {"on": [], "off": []}
    for number in range(1, ROUNDS + 1):
        for mode in ("on", "off"):
            print(f"round {number}: database {mode}")
            results[mode] += run_case(mode)
    text = "\n".join([
        "# Database saving on vs off (milliseconds)",
        "",
        "| case | n | mean | median | p95 | max |",
        "|---|---|---|---|---|---|",
        row("database ON", results["on"]),
        row("database OFF (memory only)", results["off"]),
    ]) + "\n"
    print("\n" + text)
    (ROOT / "measurements" / "results_database.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
