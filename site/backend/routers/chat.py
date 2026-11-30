# backend/routers/chat.py
"""
Общий чат на главной странице — без регистрации, имя по желанию.

GET    /api/chat/messages?after=<id>   новые сообщения (без after — последние 50)
POST   /api/chat/messages {name, text} написать (не чаще раза в 10 секунд с IP, без ссылок)
DELETE /api/chat/messages/{id}         скрыть сообщение (только админ)
GET    /api/chat/admin                 200 — если текущий токен админский (показать кнопки удаления)

Автор проекта (почта из ADMIN_EMAILS, вход по токену сайта) пишет с подписью AUTHOR_NAME и отметкой
«author»; ему можно ссылки и нет паузы между сообщениями. Гостям похожие имена запрещены.
"""
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from slowapi.util import get_remote_address

from database import get_db
from limiter import limiter
from routers.admin import require_admin
from routers.auth import decode_token
from config import ADMIN_EMAILS

router = APIRouter()

MAX_TEXT = 500
MAX_NAME = 24
MIN_INTERVAL_SEC = 10
# ссылки и упоминания каналов — главный источник спама
LINK_RE = re.compile(r"(https?://|www\.|t\.me/|@\w{4,}|\b[\w-]+\.(ru|com|net|org|io|me|su|xyz|top|online|site|shop|info)\b)", re.I)
AUTHOR_NAME = "Автор проекта"
# имена, которыми гость мог бы выдать себя за автора или сервис
RESERVED_RE = re.compile(r"(nexa|некса|admin|админ|автор|author|модер|moder|поддерж|support|команд|team|владел|owner|разработ|develop|официал)", re.I)
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮]")


def _ensure_table(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS chat_messages (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT NOT NULL,
            text       TEXT NOT NULL,
            ip         TEXT,
            hidden     INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )""")
    db.execute("CREATE INDEX IF NOT EXISTS chat_messages_ip ON chat_messages(ip, created_at)")
    if "is_author" not in {r[1] for r in db.execute("PRAGMA table_info(chat_messages)")}:
        db.execute("ALTER TABLE chat_messages ADD COLUMN is_author INTEGER DEFAULT 0")


def _is_author(request: Request) -> bool:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return False
    try:
        return decode_token(auth[7:].strip()).get("email", "") in ADMIN_EMAILS
    except HTTPException:
        return False


def _out(r) -> dict:
    return {"id": r["id"], "name": r["name"], "text": r["text"], "createdAt": r["created_at"] + "Z",
            "author": bool(r["is_author"])}


class ChatIn(BaseModel):
    name: str = ""
    text: str


@router.get("/messages")
@limiter.limit("120/minute")
def list_messages(request: Request, after: int = 0):
    with get_db() as db:
        _ensure_table(db)
        if after > 0:
            rows = db.execute("SELECT * FROM chat_messages WHERE id > ? AND hidden = 0 ORDER BY id LIMIT 100",
                              (after,)).fetchall()
        else:
            rows = db.execute("SELECT * FROM (SELECT * FROM chat_messages WHERE hidden = 0 ORDER BY id DESC LIMIT 50) "
                              "ORDER BY id").fetchall()
    return {"messages": [_out(r) for r in rows]}


@router.post("/messages")
@limiter.limit("6/minute")
def post_message(data: ChatIn, request: Request):
    text = CONTROL_RE.sub("", data.text).strip()
    name = CONTROL_RE.sub("", data.name).strip()[:MAX_NAME] or "Гость"
    if not text:
        raise HTTPException(400, "Пустое сообщение")
    if len(text) > MAX_TEXT:
        raise HTTPException(400, f"Не больше {MAX_TEXT} символов")
    author = _is_author(request)
    if author:
        name = AUTHOR_NAME
    else:
        if LINK_RE.search(text) or LINK_RE.search(name):
            raise HTTPException(400, "Ссылки в чате нельзя — так мы защищаемся от спама")
        if RESERVED_RE.search(name) or name.lower() == AUTHOR_NAME.lower():
            raise HTTPException(400, "Это имя занято — выберите другое")
    ip = get_remote_address(request)
    now = datetime.utcnow()
    with get_db() as db:
        _ensure_table(db)
        last = db.execute("SELECT created_at FROM chat_messages WHERE ip = ? ORDER BY id DESC LIMIT 1", (ip,)).fetchone()
        if not author and last and datetime.fromisoformat(last["created_at"]) > now - timedelta(seconds=MIN_INTERVAL_SEC):
            raise HTTPException(429, "Не так быстро — подождите несколько секунд")
        cur = db.execute("INSERT INTO chat_messages(name, text, ip, created_at, is_author) VALUES (?,?,?,?,?)",
                         (name, text, ip, now.isoformat(timespec="seconds"), int(author)))
        row = db.execute("SELECT * FROM chat_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _out(row)


@router.delete("/messages/{msg_id}")
def hide_message(msg_id: int, _admin: dict = Depends(require_admin)):
    with get_db() as db:
        _ensure_table(db)
        db.execute("UPDATE chat_messages SET hidden = 1 WHERE id = ?", (msg_id,))
    return {"ok": True}


@router.get("/admin")
def admin_check(_admin: dict = Depends(require_admin)):
    return {"ok": True}
