"""Stores chat messages (additional feature: persistent database storage).

Every message is written to SQLite (survives a restart) and also kept in a
list in memory (fast to read when a client reconnects).
"""
import sqlite3
from pathlib import Path

DB_FILE = Path(__file__).resolve().parent.parent / "chat.db"

# One shared connection, also used by users.py and groups.py.
db = sqlite3.connect(DB_FILE, check_same_thread=False)

db.execute(
    """CREATE TABLE IF NOT EXISTS messages (
           id     INTEGER PRIMARY KEY,
           sender TEXT NOT NULL,
           text   TEXT NOT NULL,
           time   TEXT NOT NULL
       )"""
)

# Group chat: every message belongs to one group. A chat.db created before group chat
# has no such column, so we add it. Old messages get the default group "general".
columns = [row[1] for row in db.execute("PRAGMA table_info(messages)")]
if "group_name" not in columns:
    db.execute("ALTER TABLE messages ADD COLUMN group_name TEXT NOT NULL DEFAULT 'general'")
db.commit()

# When the server starts, load the saved history into memory.
messages: list[dict] = [
    {"id": row[0], "sender": row[1], "text": row[2], "time": row[3], "group": row[4]}
    for row in db.execute("SELECT id, sender, text, time, group_name FROM messages ORDER BY id")
]


# Id of the newest message, or 0 if there are none.
def last_id() -> int:
    return messages[-1]["id"] if messages else 0


# Write to the database first, then add to memory.
def save(message: dict) -> None:
    db.execute(
        "INSERT INTO messages (id, sender, text, time, group_name) VALUES (?, ?, ?, ?, ?)",
        (message["id"], message["sender"], message["text"], message["time"], message["group"]),
    )
    db.commit()
    messages.append(message)


# Used for offline sync: everything newer than what the client has.
def messages_after(last_id: int) -> list[dict]:
    return [message for message in messages if message["id"] > last_id]


def messages_in_group(group: str) -> list[dict]:
    """The full history of one group, oldest first."""
    return [message for message in messages if message["group"] == group]
