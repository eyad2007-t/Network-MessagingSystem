import hashlib
import secrets
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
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

tokens: dict[str, str] = {}


class Credentials(BaseModel):
    username: str
    password: str


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000).hex()


def username_for(token: str) -> str | None:
    return tokens.get(token)


@router.post("/register")
async def register(data: Credentials):
    username = data.username.strip()
    if username == "" or data.password == "":
        raise HTTPException(status_code=400, detail="username and password must not be empty")
    if db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
        raise HTTPException(status_code=400, detail="username already taken")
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
    if row is None or hash_password(data.password, row[0]) != row[1]:
        raise HTTPException(status_code=401, detail="wrong username or password")
    token = secrets.token_hex(16)
    tokens[token] = username
    return {"token": token, "username": username}


LOGIN_TEST_PAGE = Path(__file__).resolve().parent.parent / "client" / "login_test.html"


@router.get("/login-test", response_class=HTMLResponse)
def login_test_page():
    return LOGIN_TEST_PAGE.read_text(encoding="utf-8")