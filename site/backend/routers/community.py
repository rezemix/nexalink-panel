# backend/routers/community.py
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from database import get_db
from routers.auth import get_current_user, decode_token
from routers.cabinet import get_rank, ACHIEVEMENTS_META
from limiter import limiter

router = APIRouter()


def _current_user_id_optional(request: Request) -> int | None:
    """Как get_current_user, но не требует токен — гости тоже должны видеть
    ленту сообщений, писать могут только вошедшие (это проверяется отдельно
    на POST /messages через обычный Depends(get_current_user))."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return None
    try:
        payload = decode_token(auth[7:])
        return int(payload["sub"])
    except HTTPException:
        return None


def _rank_label(unlocked_count: int) -> str:
    """Звание пользователя (то же самое, что в шапке кабинета) — часть ника в чате."""
    rank = get_rank(unlocked_count, len(ACHIEVEMENTS_META))
    return f"{rank['icon']} {rank['title']}"


def _achievement_counts(db, user_ids: list[int]) -> dict:
    if not user_ids:
        return {}
    placeholders = ",".join("?" * len(user_ids))
    rows = db.execute(
        f"SELECT user_id, COUNT(*) c FROM user_achievements WHERE user_id IN ({placeholders}) GROUP BY user_id",
        tuple(user_ids)
    ).fetchall()
    return {r["user_id"]: r["c"] for r in rows}


def _rw_usernames(db, user_ids: list[int]) -> dict:
    """Логин из RemnaWave (последняя подписка пользователя, платная или триал)."""
    if not user_ids:
        return {}
    placeholders = ",".join("?" * len(user_ids))
    rows = db.execute(f"""
        SELECT user_id, rw_username FROM (
            SELECT user_id, rw_username,
                   ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY id DESC) rn
            FROM subscriptions
            WHERE user_id IN ({placeholders}) AND rw_username IS NOT NULL AND rw_username != ''
        ) WHERE rn = 1
    """, tuple(user_ids)).fetchall()
    return {r["user_id"]: r["rw_username"] for r in rows}


def _display_name(chat_nickname: str | None, unlocked_count: int, rw_username: str | None) -> str:
    """Логин RemnaWave — на первом месте (чтобы сразу понятно, кто написал),
    следом — звание или кастомный ник."""
    label = chat_nickname or _rank_label(unlocked_count)
    return f"{rw_username} · {label}" if rw_username else label


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class NicknameIn(BaseModel):
    nickname: str = Field(min_length=1, max_length=30)


@router.get("/messages")
def list_messages(request: Request, after_id: int = 0):
    user_id = _current_user_id_optional(request)
    limit = 50 if after_id == 0 else 200

    with get_db() as db:
        if after_id:
            rows = db.execute("""
                SELECT m.id, m.user_id, m.text, m.created_at, u.chat_nickname
                FROM community_messages m JOIN users u ON u.id = m.user_id
                WHERE m.id > ? AND m.deleted = 0
                ORDER BY m.id ASC LIMIT ?
            """, (after_id, limit)).fetchall()
        else:
            rows = db.execute("""
                SELECT m.id, m.user_id, m.text, m.created_at, u.chat_nickname
                FROM community_messages m JOIN users u ON u.id = m.user_id
                WHERE m.deleted = 0
                ORDER BY m.id DESC LIMIT ?
            """, (limit,)).fetchall()
            rows = list(reversed(rows))

        all_ids  = list({r["user_id"] for r in rows})
        need_rank = list({r["user_id"] for r in rows if not r["chat_nickname"]})
        counts   = _achievement_counts(db, need_rank)
        rw_names = _rw_usernames(db, all_ids)

    return {
        "messages": [
            {
                "id":         r["id"],
                "text":       r["text"],
                "created_at": r["created_at"],
                "nickname":   _display_name(r["chat_nickname"], counts.get(r["user_id"], 0), rw_names.get(r["user_id"])),
                "is_mine":    r["user_id"] == user_id,
            }
            for r in rows
        ]
    }


@router.post("/messages")
@limiter.limit("30/hour")
def post_message(data: MessageIn, request: Request, current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])
    text = data.text.strip()
    if not text:
        raise HTTPException(400, "Сообщение не может быть пустым")

    with get_db() as db:
        db.execute(
            "INSERT INTO community_messages (user_id, text) VALUES (?, ?)",
            (user_id, text)
        )
        msg_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        row = db.execute(
            "SELECT created_at FROM community_messages WHERE id=?", (msg_id,)
        ).fetchone()
        user = db.execute("SELECT chat_nickname FROM users WHERE id=?", (user_id,)).fetchone()
        count = db.execute(
            "SELECT COUNT(*) FROM user_achievements WHERE user_id=?", (user_id,)
        ).fetchone()[0]
        rw_username = _rw_usernames(db, [user_id]).get(user_id)

    return {
        "id":         msg_id,
        "text":       text,
        "created_at": row["created_at"],
        "nickname":   _display_name(user["chat_nickname"], count, rw_username),
        "is_mine":    True,
    }


@router.get("/nickname")
def get_nickname(current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])
    with get_db() as db:
        user = db.execute("SELECT chat_nickname FROM users WHERE id=?", (user_id,)).fetchone()
        count = db.execute(
            "SELECT COUNT(*) FROM user_achievements WHERE user_id=?", (user_id,)
        ).fetchone()[0]
        rw_username = _rw_usernames(db, [user_id]).get(user_id)
    return {
        "nickname":   _display_name(user["chat_nickname"], count, rw_username),
        "is_custom":  bool(user["chat_nickname"]),
    }


@router.patch("/nickname")
@limiter.limit("10/hour")
def set_nickname(data: NicknameIn, request: Request, current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])
    nickname = data.nickname.strip()
    if not nickname:
        raise HTTPException(400, "Никнейм не может быть пустым")

    with get_db() as db:
        db.execute("UPDATE users SET chat_nickname=? WHERE id=?", (nickname, user_id))
        rw_username = _rw_usernames(db, [user_id]).get(user_id)

    return {"nickname": _display_name(nickname, 0, rw_username)}


@router.delete("/nickname")
def reset_nickname(current: dict = Depends(get_current_user)):
    """Сбросить кастомный ник — снова показывать звание (+ логин RemnaWave)."""
    user_id = int(current["sub"])
    with get_db() as db:
        db.execute("UPDATE users SET chat_nickname=NULL WHERE id=?", (user_id,))
        count = db.execute(
            "SELECT COUNT(*) FROM user_achievements WHERE user_id=?", (user_id,)
        ).fetchone()[0]
        rw_username = _rw_usernames(db, [user_id]).get(user_id)
    return {"nickname": _display_name(None, count, rw_username), "is_custom": False}
