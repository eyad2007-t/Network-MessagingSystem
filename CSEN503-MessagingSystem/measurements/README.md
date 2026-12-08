# Measurements and tests (Member 3)

STATUS: method written. Results sections are EMPTY until the scripts are run
on the team's own setup. Do not fill them from memory.

## 1. Second application-layer protocol: HTTP (`server/http_api.py`)

- Same JSON message format and same stored messages as the WebSocket path.
- WebSocket (`/ws`): one connection stays open, the server PUSHES each message.
- HTTP: one request = one response, the server can never push.
  - `POST /messages` sends a message. The answer is the stored message (with `id`, `time`).
  - `GET /messages?last_id=N` returns every message with `id > N` (client polls).
- Identity: `Authorization: Bearer <token>` from `POST /login`. The server takes
  the sender name from the token, not from the request body.
- Same three steps under the same lock as WebSocket (`build_message`, `save`,
  `send_to_all`), so an HTTP message also reaches WebSocket clients, with no
  mixed ids and no wrong order.
- Known limit: tokens are kept in memory, so a server restart logs everyone out.

## 2. Metric 1: latency, and Metric 2: protocol comparison (`measure_latency.py`)

- Method: one script is sender and receiver, one clock (`time.perf_counter`),
  so there is no clock-sync problem. Latency = just before send until the receiver has the message.
- Scenarios: A = WebSocket send, WebSocket push. B = HTTP send, WebSocket push.
  C = HTTP send, HTTP polling at 0.1 s, 0.5 s, 1.0 s.
- 100 counted messages for A and B, 50 for each C, first 5 of each are warm-up.
- Also reported: HTTP GET requests made per message (cost of polling).
- Expectation to CONFIRM with the real numbers (not a result): with polling,
  the average wait should be about half the poll interval, because a message
  arrives at a random moment inside a poll cycle. Push should not depend on an interval.

Results (paste `measurements/results_latency.md` here):

[PASTE RESULTS: laptop only]

[PASTE RESULTS: from a phone or second machine on the Wi-Fi]

Reading the results (write after the numbers exist):
- [ ] WebSocket vs HTTP send cost
- [ ] push vs polling, and what the poll interval trades off (delay vs number of requests)

## 3. Metric 3: scalability (`measure_scalability.py`)

- Method: open N WebSocket clients (N = 1, 5, 10, 25, 50, 100), send 50 messages,
  measure the time until the first client and until ALL clients have each one.
- Why the "last client" time should grow with N (design reason, from
  `server/connections.py`): the server sends to clients one after another
  while holding the lock.
- Lost messages are counted and should be 0.
- Limit: on one laptop the test script and the server share the CPU.

Results (paste `measurements/results_scalability.md` here):

[PASTE RESULTS]

Reading the results:
- [ ] how the time grows with N, and the largest N that still had 0 lost

## 4. No loss, no duplication (`tests/test_no_loss_no_duplication.py`)

- Idea: ids are consecutive (1, 2, 3, ...). A client history is correct only if
  ids are consecutive, none repeats, and they arrive in order.
- Tests: (1) 3 WebSocket + 3 HTTP senders at once to 4 receivers, (2) offline client
  reconnects with `last_id`, (3) HTTP polling, (4) one client aborted mid-run.
- Result: [PASTE the PASS/FAIL output]

## 5. Comparison for the additional features

- NOT DONE. Depends on which two additional features the team chooses.
  Candidate comparisons from the description: encrypted vs unencrypted, UDP vs TCP,
  P2P vs client-server, web vs native.

## 6. How to run (server must be running; delete `chat.db` before the final demo)

    python measurements/measure_latency.py [host:port]
    python measurements/measure_scalability.py [host:port]
    python tests/test_no_loss_no_duplication.py [host:port]
