# Report section: Member 3 (protocols, measurements, checks)

STATUS: protocol part is final (it describes the code). Numbers are NOT filled in;
copy them from measurements/README.md after the scripts are run.

## Application-layer protocols (both carry the same JSON message)

- Message format (both paths):
  - client sends `{"sender": "...", "text": "..."}`
  - server answers every client with `{"id", "sender", "text", "time"}`; the server adds `id` (counter from 1) and `time` (UTC)
  - a wrong message gets `{"error": "..."}` (WebSocket) or HTTP 400 (HTTP)
- Protocol 1: WebSocket (`/ws?last_id=N&token=T`)
  - one long-lived connection, started with an HTTP upgrade handshake, runs on TCP
  - server PUSHES each new message to all connected clients
  - on connect, the server first sends every stored message with `id > last_id` (offline sync), then adds the client to the live list
  - bad token: connection closed with code 1008
- Protocol 2: HTTP request/response (`POST /messages`, `GET /messages?last_id=N`)
  - stateless: each action is one request and one answer, runs on TCP
  - sending: `POST /messages`, answer is the stored message
  - receiving: the client polls `GET /messages?last_id=N` and keeps the highest `id` it saw
  - identity: header `Authorization: Bearer <token>`; wrong or missing token gives HTTP 401
- Shared design (why there is no loss, no duplication, no wrong order):
  - creating a message, storing it, and sending it to everyone happen under one lock, for both protocols
  - ids are consecutive, so a client can detect a gap or a repeat
  - the client rule "skip any id not bigger than the last shown" removes repeats on reconnect
- Difference between the protocols: push vs poll. Push has no waiting interval; polling adds delay up to the poll interval and sends requests even when nothing is new.

## Performance evaluation (fill the numbers in)

- Metric 1, latency: WebSocket send to WebSocket push = [__] ms mean, HTTP send to WebSocket push = [__] ms mean
- Metric 2, protocol comparison: push vs polling at 0.1 s / 0.5 s / 1.0 s = [__] / [__] / [__] ms mean, and [__] / [__] / [__] GET requests per message
- Metric 3, scalability: time until all clients have a message at 1 / 10 / 100 clients = [__] / [__] / [__] ms mean, lost messages = [__]
- Comparison for additional features: [TO ADD after the team chooses its features]
- Loss / duplication checks: [__] of 4 tests passed
- Method: one script, one clock, warm-up messages not counted; full method in `measurements/README.md`

## Known limits (do not hide)

- Tokens and the message list in memory; a server restart logs users out (messages persist in SQLite)
- The server sends to clients one by one under the lock, so a slow client delays everyone
- Each message is committed to SQLite inside the lock, which adds to latency
- Both protocols use the same JSON, so they differ in transport and interaction style, not in message syntax
