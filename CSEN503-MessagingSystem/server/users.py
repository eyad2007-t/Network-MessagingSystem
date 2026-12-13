"""User accounts (additional feature: registration and database storage).

POST /register creates an account, POST /login returns a token. The token is
then used by both the WebSocket path and the HTTP path to identify the user.
"""
import hashlib
import secrets

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from server.storage import db

router = APIRouter()

db.execute(
    """CREATE TABLE IF NOT EXISTS users (
           username      TEXT PRIMARY KEY,
           salt          TEXT NOT NULL,
           password_hash TEXT NOT NULL
       )"""
)
db.commit()

# token -> username. Kept in memory only, so a server restart logs everyone out.
tokens: dict[str, str] = {}


# The JSON body expected by /register and /login.
class Credentials(BaseModel):
    username: str
    password: str


# We never store the password itself, only a slow salted hash (PBKDF2).
# The salt makes equal passwords give different hashes; the 100,000
# iterations make guessing passwords expensive.
def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000).hex()


# Returns None if the token is unknown.
def username_for(token: str) -> str | None:
    return tokens.get(token)


def user_exists(username: str) -> bool:
    return db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone() is not None


# Every registered user name, used by the page to list the people you can chat with.
def all_usernames() -> list[str]:
    return [row[0] for row in db.execute("SELECT username FROM users ORDER BY username")]


@router.post("/register")
async def register(data: Credentials):
    username = data.username.strip()
    if username == "" or data.password == "":
        raise HTTPException(status_code=400, detail="username and password must not be empty")
    # The name of a one-to-one chat is built as "dm:<user>:<user>", so ":" would make it ambiguous.
    if ":" in username:
        raise HTTPException(status_code=400, detail="username must not contain ':'")
    # The ? placeholders keep user input separate from the SQL (no SQL injection).
    if db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
        raise HTTPException(status_code=400, detail="username already taken")
    # A new random salt for every user.
    salt = secrets.token_hex(16)
    db.execute(
        "INSERT INTO users (username, salt, password_hash) VALUES (?, ?, ?)",
        (username, salt, hash_password(data.password, salt)),
    )
    db.commit()
    return {"status": "registered", "username": username}


@router.post("/login")
async def login(data: Credentials):
    username = data.username.strip()
    row = db.execute(
        "SELECT salt, password_hash FROM users WHERE username = ?", (username,)
    ).fetchone()
    # Hash the given password with the stored salt and compare the results.
    # Same error for both cases, so it does not reveal which usernames exist at login.
    if row is None or hash_password(data.password, row[0]) != row[1]:
        raise HTTPException(status_code=401, detail="wrong username or password")
    # Random and hard to guess. Each login gets its own token.
    token = secrets.token_hex(16)
    tokens[token] = username
    return {"token": token, "username": username}




