# Real-Time Client-Server Messaging System

**CSEN 503 (Introduction to Communication Networks), GUC, Winter 2026. Instructor: Amr Saber**

- **Team:** Eyad Tarek (64-21253), Aly Hany (65-33312), Omar Wael (64-2861), Eslam Sherif (64-1728)
- **GitHub:** https://github.com/eyad2007-t/Network-MessagingSystem

## 1. Overview and how to run

- One laptop is the server. Each phone is a client that opens a web page on the same Wi-Fi. Built with Python, FastAPI, uvicorn, SQLite and plain HTML/JavaScript.
- Run (Windows):

```
git clone https://github.com/eyad2007-t/Network-MessagingSystem.git
cd Network-MessagingSystem\CSEN503-MessagingSystem
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m uvicorn server.main:app --host 0.0.0.0 --port 8000 --ws-ping-interval 4 --ws-ping-timeout 4
```

- The `--ws-ping` options make the server notice a dead phone (airplane mode) within about 10 seconds instead of about 38.
- Chat page: `http://<laptop-ip>:8000/app` (the IP comes from `ipconfig`). Metrics page: `http://<laptop-ip>:8000/metrics/page`.
- Tests (server running): `python tests/test_no_loss_no_duplication.py` and `python tests/test_direct_chats.py`.
- Code: `server/` (main, connections, messages, storage, users, groups, group_actions, http_api, metrics), `client/index.html`, `tests/`, `measurements/`.

## 2. Design decisions by network layer

- **Link:** Wi-Fi (IEEE 802.11). All devices are on one local network.
- **Network:** IP on the local network. The server listens on all interfaces (`0.0.0.0`). Clients type the laptop's local IP by hand (no automatic discovery).
- **Transport:** TCP on port 8000 for both protocols, chosen for reliable, ordered delivery. The server handles many clients at once.
- **Application:** two protocols (Section 3) that share one message format.
- **Core behaviour:**
  - Every message goes to all online members of its group, including the sender.
  - A client that was offline sends `last_id` when it reconnects and receives what it missed, with no refresh.
  - One client closing its socket does not affect the others: a closed or failed socket is removed from the list.

## 3. The two application-layer protocols

- **Shared message format** (server to client): `{"id", "sender", "text", "time", "group"}`.
  - `id`: number of the message, set by the server, starts at 1 and only increases. `sender`: username. `text`: the message. `time`: UTC time set by the server. `group`: the chat the message belongs to.
  - The server sets `id` (a counter that always increases) and `time` (UTC).
  - `sender` comes from the login, not from what the client typed.
  - The client sends `{"sender", "text", "group"}`; `group` is optional (default `general`).

**Protocol 1: JSON over WebSocket (server push)**

- One long-lived connection: `ws://<host>:8000/ws?last_id=N&token=T`.
- On connect the server sends `{"groups": [...]}`, then the missed messages (`id > N`) of the user's groups, then live messages.
- A client sends a chat message, a join request `{"action": "join", "group": "..."}`, or a one-to-one chat request `{"action": "dm", "user": "..."}`.
- Errors come as `{"error": "..."}`. An invalid token is refused (the server closes with code 1008).

**Protocol 2: HTTP request/response (polling)**

- `POST /messages` sends a message and returns the stored message.
- `GET /messages?last_id=N` returns newer messages of the user's groups. `GET /users` lists the other registered users.
- Header `Authorization: Bearer <token>`. Errors: 400 bad format, 401 bad token, 403 not in the group.
- An HTTP message is also pushed to WebSocket clients.
- The chat page uses **WebSocket only** (HTTP is used for register and login). The HTTP message path is used by our tests and measurement scripts. Joining a group is possible only over WebSocket.

**How the two protocols differ**

- **Connection:** WebSocket keeps one open connection. HTTP opens a new request for every send and every fetch.
- **Who starts delivery:** WebSocket: the server pushes a message the moment it exists. HTTP: the client must ask (poll) with `last_id`, so a message waits until the next poll.
- **Cost and delay:** push has no waiting time and no requests while idle; polling delay is about half the interval and costs one request per interval (Section 5). HTTP is simpler (plain request and response) but cannot join groups.

**Why there is no loss, duplication or wrong order**

- Creating, saving and sending a message happen under one lock. Client connection and group joining use the same lock.
- Ids only increase. On reconnect the client sends `last_id`.
- The page shows each id only once, in id order, and reconnects automatically after 2 seconds.
- Automated tests: 4 for loss and duplication (concurrent senders over WebSocket and HTTP, reconnect catch-up, HTTP polling, a client's socket closing abruptly) and 5 for one-to-one chats and special characters. All passed in our run on the laptop.

## 4. Additional features and metrics

**A. User registration and persistent database storage**

- `POST /register` and `POST /login` take `{"username", "password"}`. Login returns a random token that both protocols use.
- Passwords are stored as salted PBKDF2-SHA256 hashes (100,000 iterations), never as plain text.
- SQLite file `chat.db` holds users, messages and group memberships. Logging in on any device retrieves the full history.
- Limits: tokens are kept in memory, so a server restart logs everyone out; passwords and tokens cross the Wi-Fi as plain text (no TLS).

**B. Group chat and one-to-one chats**

- A group is a name (trimmed, lower-case, 1 to 30 characters). Joining a new name creates it. Anyone can join; there are no invitations.
- Everyone is always in `general`. Only members can post in a group and receive its messages.
- Joining sends the group's full history to all of that user's connected devices.
- The page has a separate chat log per group and per user, with unread counts. Enter sends, Shift+Enter adds a new line.
- One-to-one chat: a private group of exactly two users named `dm:<user>:<user>`, created only by the server when a user taps another user (list from `GET /users`). Both become members at once, even if one is offline, who then receives it on the next connect. Only the two members can join, post or read it (HTTP too). Usernames cannot contain `:`.
- Limits: anyone can join any normal group; there is no accept step for a one-to-one chat; joining is possible only over WebSocket; the full history is sent on every join.

**Server metrics (core requirement)**

- `/metrics` (JSON) and `/metrics/page` (refreshes every second) show: active connections, total stored messages, messages per second and bytes per second over the last 10 seconds, and uptime.

## 5. Performance evaluation

- Setup: **one laptop** (server and test clients together), so results **do not include Wi-Fi delay**. Messages are short plain text (about 10 to 22 characters). Times are in milliseconds.

**Metric 1: latency** (send until the receiver has the message; 100 counted messages; warm-up not counted)

| scenario | mean | median | p95 | max | lost |
|---|---|---|---|---|---|
| A: WebSocket send, WebSocket push | 10.59 | 10.51 | 12.98 | 29.44 | 0 |
| B: HTTP send, WebSocket push | 11.77 | 11.76 | 13.58 | 16.30 | 0 |

- Sending over HTTP costs about 1 ms more for the receiver. Until the sender is confirmed: 10.88 ms (WebSocket echo) against 14.54 ms (HTTP response), mean.

**Metric 2: protocol comparison** (WebSocket push against HTTP polling; 50 counted messages per row)

| receiver | mean | median | p95 | max | GET requests per second |
|---|---|---|---|---|---|
| WebSocket push (B above) | 11.77 | 11.76 | 13.58 | 16.30 | none |
| HTTP polling every 0.1 s | 56.68 | 50.63 | 97.44 | 126.78 | 6.9 |
| HTTP polling every 0.5 s | 285.75 | 314.53 | 470.68 | 501.12 | 1.8 |
| HTTP polling every 1.0 s | 507.02 | 577.91 | 955.36 | 1018.50 | 1.0 |

- Polling delay is about half of the poll interval (mean divided by interval: 0.57, 0.57, 0.51). Push has no waiting time.
- A polling client makes about one request per interval whether or not anything is new. Push makes no requests while nothing is sent. In a quiet chat almost every poll would be empty.

**Metric 3: scalability** (WebSocket; 50 counted messages per row; all clients receive every message)

| clients | first mean | last mean | last median | last p95 | last max | lost |
|---|---|---|---|---|---|---|
| 1 | 6.1 | 6.1 | 5.8 | 7.2 | 7.9 | 0 |
| 5 | 6.2 | 6.4 | 5.9 | 7.4 | 12.6 | 0 |
| 10 | 6.3 | 6.9 | 6.4 | 8.3 | 10.3 | 0 |
| 25 | 6.0 | 7.2 | 6.9 | 8.3 | 10.2 | 0 |

- "first" = until the first client has the message; "last" = until all clients have it. Only 1 to 25 clients were tested, so we claim nothing above 25.
- The time until all clients have the message grows slowly with the client count (6.1 ms to 7.2 ms mean), because the server sends to clients one after another.

**Additional-feature comparison: database saving ON against OFF (memory only)**

- Method: 3 alternating rounds, 100 counted messages per case per round (n = 300), fresh temporary database, everything else identical. Script: `measurements/measure_database.py`.

| case | n | mean | median | p95 | max |
|---|---|---|---|---|---|
| database ON | 300 | 5.52 | 5.42 | 7.08 | 12.97 |
| database OFF (memory only) | 300 | 0.30 | 0.25 | 0.51 | 2.10 |

- Persistence costs about 5.2 ms more per message on average (5.52 ms against 0.30 ms), because every message is written to SQLite before it is sent.

## 6. Known limits (whole system)

- No encryption: passwords, tokens and messages cross the Wi-Fi as plain text. A server restart logs everyone out (messages and accounts remain).
- No send confirmation with retry: a message typed just as the connection drops could be lost.
- The server sends to clients one by one under the lock, so a very slow client can delay the others.
