# backend/routers/reviews.py
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from database import get_db
from routers.auth import get_current_user
from config import PLANS
from limiter import limiter

router = APIRouter()


class ReviewIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    text: str = Field(min_length=10, max_length=600)


def _mask_email(email: str) -> str:
    """Отзыв привязан к оплатившему аккаунту и не может быть переименован
    произвольно — публичное имя формируется из email самого пользователя,
    а не вводится вручную (иначе отзыв можно подписать любым именем)."""
    local, _, domain = email.partition("@")
    prefix = local[:2] if len(local) > 2 else local[:1]
    masked = f"{prefix}***@{domain}" if domain else f"{prefix}***"
    return masked


@router.get("/")
def list_public_reviews():
    """Одобренные отзывы для лендинга."""
    with get_db() as db:
        rows = db.execute("""
            SELECT display_name, rating, text, plan_id, created_at
            FROM reviews
            WHERE status='approved'
            ORDER BY created_at DESC
            LIMIT 12
        """).fetchall()

    result = []
    for r in rows:
        plan = PLANS.get(r["plan_id"], {})
        result.append({
            "display_name": r["display_name"],
            "rating": r["rating"],
            "text": r["text"],
            "plan_name": plan.get("name"),
            "created_at": r["created_at"],
        })
    return {"reviews": result}


@router.get("/me")
def get_my_review(current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])
    with get_db() as db:
        row = db.execute(
            "SELECT rating, text, display_name, status FROM reviews WHERE user_id=?",
            (user_id,)
        ).fetchone()

    if not row:
        # Может ли пользователь оставить отзыв — хотя бы одна подписка когда-либо
        # (оплаченная ИЛИ пробная — тестовые пользователи тоже реально
        # попробовали сервис и могут высказаться, не только оплатившие).
        # Отдельно проверяем payments.status='paid', потому что подписка
        # могла быть выдана вручную (без записи в payments вообще).
        with get_db() as db:
            has_sub = db.execute(
                "SELECT COUNT(*) FROM subscriptions WHERE user_id=?",
                (user_id,)
            ).fetchone()[0]
            paid = db.execute(
                "SELECT COUNT(*) FROM payments WHERE user_id=? AND status='paid'",
                (user_id,)
            ).fetchone()[0]
        return {"review": None, "can_review": has_sub >= 1 or paid >= 1}

    return {"review": dict(row), "can_review": True}


@router.post("/")
@limiter.limit("5/hour")
def submit_review(data: ReviewIn, request: Request, current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])

    with get_db() as db:
        user = db.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()
        # Оплаченная ИЛИ пробная подписка — см. комментарий в get_my_review().
        has_sub = db.execute(
            "SELECT COUNT(*) FROM subscriptions WHERE user_id=?",
            (user_id,)
        ).fetchone()[0]
        paid = db.execute(
            "SELECT COUNT(*) FROM payments WHERE user_id=? AND status='paid'",
            (user_id,)
        ).fetchone()[0]
        if has_sub < 1 and paid < 1:
            raise HTTPException(403, "Отзыв можно оставить после подключения подписки")

        # Текущий тариф пользователя (для отображения "тариф «...»")
        sub = db.execute(
            "SELECT plan_id FROM subscriptions WHERE user_id=? ORDER BY id DESC LIMIT 1",
            (user_id,)
        ).fetchone()
        plan_id = sub["plan_id"] if sub else None

        text = data.text.strip()
        if not text:
            raise HTTPException(400, "Заполните текст отзыва")
        display_name = _mask_email(user["email"])

        db.execute("""
            INSERT INTO reviews (user_id, display_name, rating, text, plan_id, status, updated_at)
            VALUES (?, ?, ?, ?, ?, 'pending', datetime('now'))
            ON CONFLICT(user_id) DO UPDATE SET
                display_name=excluded.display_name,
                rating=excluded.rating,
                text=excluded.text,
                plan_id=excluded.plan_id,
                status='pending',
                updated_at=datetime('now')
        """, (user_id, display_name, data.rating, text, plan_id))

    return {"message": "Спасибо! Отзыв отправлен на проверку."}
