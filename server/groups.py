"""Group membership (additional feature: group chat).

This file only stores WHO is in WHICH group. It does not touch WebSockets,
so it can be imported by any other server file without circular imports.

Rules (team decisions, see README):
- A group is just a name. Joining a group that does not exist creates it.
- Anyone can join any group by name (no invitations).
- "general" is the default group. Everybody is always a member of it.
- A one-to-one chat is a group with exactly two members, named "dm:<user>:<user>"
  (see dm_name). Only the server creates it, so nobody else can join it.
- Memberships are saved in the same SQLite database as users and messages,
  so they survive a server restart.
"""
from server.storage import db

GENERAL = "general"
MAX_GROUP_LENGTH = 30
DM_PREFIX = "dm:"      # names that start like this are one-to-one chats

db.execute(
    """CREATE TABLE IF NOT EXISTS memberships (
           username   TEXT NOT NULL,
           group_name TEXT NOT NULL,
           PRIMARY KEY (username, group_name)
       )"""
)
db.commit()

# group name -> set of usernames. Kept in memory so that checking
# "is this user in this group?" for every message does not hit the database.
members: dict[str, set[str]] = {}
for username, group_name in db.execute("SELECT username, group_name FROM memberships"):
    members.setdefault(group_name, set()).add(username)


def normalize(name) -> str:
    """Return a clean group name, or raise ValueError.

    Names are trimmed and lower-cased, so "Study" and "study " are the same group.
    A one-to-one chat name ("dm:...") is returned exactly as it is, because it
    contains user names and those are case-sensitive.
    """
    if not isinstance(name, str):
        raise ValueError("group name must be text")
    name = name.strip()
    if name.startswith(DM_PREFIX):
        return name
    name = name.lower()
    if name.startswith(DM_PREFIX):
        raise ValueError('group names starting with "dm:" are reserved for one-to-one chats')
    if name == "" or len(name) > MAX_GROUP_LENGTH:
        raise ValueError(f"group name must be 1 to {MAX_GROUP_LENGTH} characters")
    return name


def is_dm(group: str) -> bool:
    return group.startswith(DM_PREFIX)


def dm_name(user_a: str, user_b: str) -> str:
    """The name of the one-to-one chat between two users. The same for (a, b) and (b, a)."""
    return DM_PREFIX + ":".join(sorted([user_a, user_b]))


def is_member(username: str, group: str) -> bool:
    if group == GENERAL:
        return True
    return username in members.get(group, set())


def join(username: str, group: str) -> None:
    """Add the user to the group (creating it if needed). Safe to call twice."""
    if is_member(username, group):
        return
    db.execute(
        "INSERT OR IGNORE INTO memberships (username, group_name) VALUES (?, ?)",
        (username, group),
    )
    db.commit()
    members.setdefault(group, set()).add(username)


def groups_of(username: str) -> list[str]:
    """All groups of the user. "general" first, the rest in alphabetical order."""
    mine = sorted(g for g, users in members.items() if username in users)
    return [GENERAL] + mine
