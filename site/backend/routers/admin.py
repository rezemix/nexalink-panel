# backend/routers/admin.py
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from database import get_db
from routers.auth import get_current_user
from routers.cabinet import ACHIEVEMENTS_META
from config import ADMIN_EMAILS, PLANS, REVIEW_BONUS_DAYS

router = APIRouter()


def require_admin(current: dict = Depends(get_current_user)) -> dict:
    email = current.get("email", "")
    if email not in ADMIN_EMAILS:
        raise HTTPException(403, "Доступ запрещён")
    return current


# ── Schemas ───────────────────────────────────────────────────────────────

class CreatePromoIn(BaseModel):
    code: str
    discount_pct: int
    uses_left: Optional[int] = None
    expires_at: Optional[str] = None  # ISO date, e.g. "2026-12-31"


# ── Promo codes ───────────────────────────────────────────────────────────

@router.post("/promo")
def create_promo(data: CreatePromoIn, _: dict = Depends(require_admin)):
    code = data.code.strip().upper()
    if not (0 < data.discount_pct <= 100):
        raise HTTPException(400, "Скидка должна быть от 1 до 100")

    with get_db() as db:
        db.execute("""
            INSERT OR REPLACE INTO promo_codes (code, discount_pct, uses_left, expires_at)
            VALUES (?, ?, ?, ?)
        """, (code, data.discount_pct, data.uses_left, data.expires_at))

    return {"message": "Промокод создан", "code": code}


@router.get("/promo")
def list_promos(_: dict = Depends(require_admin)):
    with get_db() as db:
        rows = db.execute("SELECT * FROM promo_codes ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


@router.delete("/promo/{code}")
def delete_promo(code: str, _: dict = Depends(require_admin)):
    with get_db() as db:
        db.execute("DELETE FROM promo_codes WHERE code=?", (code.upper(),))
    return {"message": "Промокод удалён"}


# ── Reviews moderation ───────────────────────────────────────────────────────

@router.get("/reviews")
def list_all_reviews(_: dict = Depends(require_admin)):
    with get_db() as db:
        rows = db.execute("""
            SELECT r.id, r.display_name, r.rating, r.text, r.plan_id, r.status,
                   r.created_at, r.updated_at, u.email
            FROM reviews r
            JOIN users u ON u.id = r.user_id
            ORDER BY
                CASE r.status WHEN 'pending' THEN 0 ELSE 1 END,
                r.updated_at DESC
        """).fetchall()
    return [dict(r) for r in rows]


@router.post("/reviews/{review_id}/approve")
def approve_review(review_id: int, _: dict = Depends(require_admin)):
    with get_db() as db:
        row = db.execute("SELECT user_id, status FROM reviews WHERE id=?", (review_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Отзыв не найден")

        db.execute("UPDATE reviews SET status='approved' WHERE id=?", (review_id,))

        # Бонусные дни за отзыв — только один раз (не начислять повторно,
        # если админ случайно нажмёт "одобрить" ещё раз на уже одобренном).
        if row["status"] != "approved" and REVIEW_BONUS_DAYS > 0:
            db.execute(
                "UPDATE users SET bonus_days = bonus_days + ? WHERE id=?",
                (REVIEW_BONUS_DAYS, row["user_id"])
            )
    return {"message": f"Отзыв опубликован, начислено {REVIEW_BONUS_DAYS} бонусных дней"}


@router.post("/reviews/{review_id}/reject")
def reject_review(review_id: int, _: dict = Depends(require_admin)):
    with get_db() as db:
        db.execute("UPDATE reviews SET status='rejected' WHERE id=?", (review_id,))
    return {"message": "Отзыв отклонён"}


@router.delete("/reviews/{review_id}")
def delete_review(review_id: int, _: dict = Depends(require_admin)):
    with get_db() as db:
        db.execute("DELETE FROM reviews WHERE id=?", (review_id,))
    return {"message": "Отзыв удалён"}


# ── Users & payments lists ───────────────────────────────────────────────────

@router.get("/users")
def list_users(limit: int = 50, _: dict = Depends(require_admin)):
    limit = max(1, min(limit, 200))
    with get_db() as db:
        rows = db.execute("""
            SELECT
                u.id, u.email, u.created_at, u.bonus_days, u.trial_used,
                s.plan_id, s.expires_at, s.active, s.rw_username,
                (SELECT COALESCE(SUM(amount_rub),0) FROM payments
                    WHERE user_id=u.id AND status='paid') AS total_paid
            FROM users u
            LEFT JOIN (
                SELECT user_id, plan_id, expires_at, active, rw_username,
                       ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY id DESC) rn
                FROM subscriptions
            ) s ON s.user_id = u.id AND s.rn = 1
            ORDER BY u.id DESC
            LIMIT ?
        """, (limit,)).fetchall()

    result = []
    for r in rows:
        row = dict(r)
        plan = PLANS.get(row.get("plan_id"), {})
        row["plan_name"] = plan.get("name")
        is_active = False
        if row.get("active") and row.get("expires_at"):
            try:
                is_active = datetime.fromisoformat(row["expires_at"]) > datetime.utcnow()
            except ValueError:
                pass
        row["sub_active"] = is_active
        result.append(row)
    return result


# ── User management ────────────────────────────────────────────────────────────

class AddDaysIn(BaseModel):
    days: int


@router.post("/users/{user_id}/add-days")
async def admin_add_days(user_id: int, data: AddDaysIn, _: dict = Depends(require_admin)):
    """Добавить/убрать дни к подписке пользователя (синхронизация с RemnaWave)."""
    from services.remnawave import extend_rw_user
    from datetime import timedelta

    with get_db() as db:
        sub = db.execute(
            "SELECT * FROM subscriptions WHERE user_id=? AND active=1 ORDER BY id DESC LIMIT 1",
            (user_id,)
        ).fetchone()
        if not sub:
            raise HTTPException(404, "Активная подписка не найдена")

        current_expires = datetime.fromisoformat(sub["expires_at"])
        new_expires = current_expires + timedelta(days=data.days)
        db.execute(
            "UPDATE subscriptions SET expires_at=? WHERE id=?",
            (new_expires.isoformat(), sub["id"])
        )

    if sub["rw_uuid"]:
        try:
            plan = PLANS.get(sub["plan_id"], {})
            await extend_rw_user(sub["rw_uuid"], new_expires,
                                 plan.get("traffic_gb", 100))
        except Exception as e:
            print(f"[ADMIN] Ошибка RemnaWave: {e}")

    return {"ok": True, "new_expires": new_expires.strftime("%d.%m.%Y")}


@router.post("/users/{user_id}/add-bonus-days")
def admin_add_bonus_days(user_id: int, data: AddDaysIn, _: dict = Depends(require_admin)):
    """Добавить бонусные дни (применятся при следующей оплате)."""
    with get_db() as db:
        db.execute(
            "UPDATE users SET bonus_days = bonus_days + ? WHERE id=?",
            (data.days, user_id)
        )
        row = db.execute("SELECT bonus_days FROM users WHERE id=?", (user_id,)).fetchone()
    return {"ok": True, "bonus_days": row["bonus_days"] if row else 0}


@router.post("/users/{user_id}/reset-trial")
def admin_reset_trial(user_id: int, _: dict = Depends(require_admin)):
    """Сбросить триал — пользователь сможет активировать снова."""
    with get_db() as db:
        db.execute("UPDATE users SET trial_used=0 WHERE id=?", (user_id,))
    return {"ok": True}


@router.delete("/users/{user_id}")
async def admin_delete_user(user_id: int, _: dict = Depends(require_admin)):
    """Удалить пользователя и все его данные (с отключением в RemnaWave)."""
    from services.remnawave import disable_rw_user

    with get_db() as db:
        sub = db.execute(
            "SELECT rw_uuid FROM subscriptions WHERE user_id=? ORDER BY id DESC LIMIT 1",
            (user_id,)
        ).fetchone()
        db.execute("DELETE FROM subscriptions WHERE user_id=?",  (user_id,))
        db.execute("DELETE FROM payments WHERE user_id=?",       (user_id,))
        db.execute("DELETE FROM referrals WHERE referrer_id=? OR referred_id=?", (user_id, user_id))
        db.execute("DELETE FROM user_achievements WHERE user_id=?", (user_id,))
        db.execute("DELETE FROM login_log WHERE user_id=?",      (user_id,))
        db.execute("DELETE FROM users WHERE id=?",               (user_id,))

    if sub and sub["rw_uuid"]:
        try:
            await disable_rw_user(sub["rw_uuid"])
        except Exception as e:
            print(f"[ADMIN] Ошибка RemnaWave при удалении: {e}")

    return {"ok": True}


@router.get("/users/{user_id}")
def admin_get_user(user_id: int, _: dict = Depends(require_admin)):
    """Детальная информация о пользователе."""
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not user:
            raise HTTPException(404, "Пользователь не найден")
        sub = db.execute(
            "SELECT * FROM subscriptions WHERE user_id=? AND active=1 ORDER BY id DESC LIMIT 1",
            (user_id,)
        ).fetchone()
        payments = db.execute(
            "SELECT plan_id, amount_rub, status, paid_at FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 5",
            (user_id,)
        ).fetchall()
    result = dict(user)
    result["subscription"] = dict(sub) if sub else None
    result["payments"]     = [dict(p) for p in payments]
    return result


@router.get("/payments")
def list_payments(limit: int = 50, _: dict = Depends(require_admin)):
    limit = max(1, min(limit, 200))
    with get_db() as db:
        rows = db.execute("""
            SELECT p.id, p.user_id, u.email, p.plan_id, p.amount_rub, p.status,
                   p.promo_code, p.discount_pct, p.created_at, p.paid_at
            FROM payments p
            JOIN users u ON u.id = p.user_id
            ORDER BY p.id DESC
            LIMIT ?
        """, (limit,)).fetchall()

    result = []
    for r in rows:
        row = dict(r)
        plan = PLANS.get(row.get("plan_id"), {})
        row["plan_name"] = plan.get("name", row.get("plan_id"))
        result.append(row)
    return result


@router.get("/refunds")
def list_refunds(_: dict = Depends(require_admin)):
    """Список всех запросов на возврат."""
    with get_db() as db:
        rows = db.execute("""
            SELECT p.id, p.user_id, u.email, p.plan_id, p.amount_rub,
                   p.status, p.created_at, p.paid_at, p.enot_order_id
            FROM payments p
            JOIN users u ON u.id = p.user_id
            WHERE p.refund_requested = 1
            ORDER BY p.paid_at DESC
        """).fetchall()
    result = []
    for r in rows:
        row = dict(r)
        plan = PLANS.get(row.get("plan_id"), {})
        row["plan_name"] = plan.get("name", row.get("plan_id", "—"))
        result.append(row)
    return result


@router.post("/refunds/{payment_id}/done")
def mark_refund_done(payment_id: int, _: dict = Depends(require_admin)):
    """Пометить возврат как выполненный (вручную через Lava)."""
    with get_db() as db:
        db.execute(
            "UPDATE payments SET refund_requested=2 WHERE id=?", (payment_id,)
        )
    return {"ok": True}


# ── Stats ─────────────────────────────────────────────────────────────────

@router.get("/stats")
def get_stats(_: dict = Depends(require_admin)):
    with get_db() as db:
        total_users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        active_subs = db.execute(
            "SELECT COUNT(*) FROM subscriptions WHERE active=1 AND expires_at > datetime('now')"
        ).fetchone()[0]
        total_revenue = db.execute(
            "SELECT COALESCE(SUM(amount_rub),0) FROM payments WHERE status='paid'"
        ).fetchone()[0]
        today_revenue = db.execute("""
            SELECT COALESCE(SUM(amount_rub),0) FROM payments
            WHERE status='paid' AND DATE(paid_at)=DATE('now')
        """).fetchone()[0]
        month_revenue = db.execute("""
            SELECT COALESCE(SUM(amount_rub),0) FROM payments
            WHERE status='paid' AND DATE(paid_at) >= DATE('now','start of month')
        """).fetchone()[0]
        today_signups = db.execute(
            "SELECT COUNT(*) FROM users WHERE DATE(created_at)=DATE('now')"
        ).fetchone()[0]
        month_signups = db.execute(
            "SELECT COUNT(*) FROM users WHERE DATE(created_at) >= DATE('now','start of month')"
        ).fetchone()[0]
        total_referrals = db.execute(
            "SELECT COUNT(*) FROM referrals WHERE bonus_given=1"
        ).fetchone()[0]
        pending_reviews = db.execute(
            "SELECT COUNT(*) FROM reviews WHERE status='pending'"
        ).fetchone()[0]
        approved_reviews = db.execute(
            "SELECT COUNT(*) FROM reviews WHERE status='approved'"
        ).fetchone()[0]
        avg_rating = db.execute(
            "SELECT AVG(rating) FROM reviews WHERE status='approved'"
        ).fetchone()[0]
        gifts_sold = db.execute(
            "SELECT COUNT(*) FROM gift_codes WHERE status IN ('paid','redeemed')"
        ).fetchone()[0]
        trial_count = db.execute(
            "SELECT COUNT(*) FROM users WHERE trial_used=1"
        ).fetchone()[0]

        # Выручка и регистрации за последние 30 дней
        revenue_rows = db.execute("""
            SELECT DATE(paid_at) AS day, SUM(amount_rub) AS amount
            FROM payments
            WHERE status='paid' AND paid_at >= DATE('now','-29 days')
            GROUP BY DATE(paid_at)
        """).fetchall()
        revenue_map = {r["day"]: r["amount"] for r in revenue_rows}

        signup_rows = db.execute("""
            SELECT DATE(created_at) AS day, COUNT(*) AS cnt
            FROM users
            WHERE created_at >= DATE('now','-29 days')
            GROUP BY DATE(created_at)
        """).fetchall()
        signup_map = {r["day"]: r["cnt"] for r in signup_rows}

        # Продажи по тарифам (за всё время, оплаченные платежи)
        plan_rows = db.execute("""
            SELECT plan_id, COUNT(*) AS cnt, COALESCE(SUM(amount_rub),0) AS revenue
            FROM payments
            WHERE status='paid'
            GROUP BY plan_id
        """).fetchall()

        # Прогресс по достижениям — сколько пользователей разблокировали
        ach_rows = db.execute("""
            SELECT achievement_id, COUNT(*) AS cnt
            FROM user_achievements
            GROUP BY achievement_id
        """).fetchall()
        ach_map = {r["achievement_id"]: r["cnt"] for r in ach_rows}

    # Заполняем последние 30 дней (включая дни без данных = 0)
    revenue_daily = []
    signups_daily = []
    today = datetime.utcnow().date()
    for i in range(29, -1, -1):
        day = (today - timedelta(days=i)).isoformat()
        revenue_daily.append({"date": day, "amount": revenue_map.get(day, 0)})
        signups_daily.append({"date": day, "count": signup_map.get(day, 0)})

    plan_distribution = []
    for r in plan_rows:
        plan = PLANS.get(r["plan_id"], {})
        plan_distribution.append({
            "plan_id": r["plan_id"],
            "name": plan.get("name", r["plan_id"]),
            "count": r["cnt"],
            "revenue": r["revenue"],
        })
    plan_distribution.sort(key=lambda p: -p["revenue"])

    achievements_distribution = [
        {
            "id": a["id"],
            "icon": a["icon"],
            "title": a["title"],
            "count": ach_map.get(a["id"], 0),
        }
        for a in ACHIEVEMENTS_META
    ]

    return {
        "overview": {
            "total_users":     total_users,
            "active_subs":     active_subs,
            "total_revenue":   total_revenue,
            "today_revenue":   today_revenue,
            "month_revenue":   month_revenue,
            "today_signups":   today_signups,
            "month_signups":   month_signups,
            "total_referrals": total_referrals,
            "pending_reviews": pending_reviews,
            "approved_reviews": approved_reviews,
            "avg_rating":      round(avg_rating, 2) if avg_rating else None,
            "gifts_sold":      gifts_sold,
            "trial_count":     trial_count,
        },
        "revenue_daily": revenue_daily,
        "signups_daily": signups_daily,
        "plan_distribution": plan_distribution,
        "achievements_distribution": achievements_distribution,
    }


# ── Newsletter ─────────────────────────────────────────────────────────────────

class NewsletterIn(BaseModel):
    subject: str
    html_body: str
    audience: str = "all"  # "all" | "active"


@router.post("/newsletter/send")
async def send_newsletter(data: NewsletterIn, _: dict = Depends(require_admin)):
    """Рассылка по всем или только активным пользователям."""
    from services.email import _send, _html

    with get_db() as db:
        if data.audience == "active":
            rows = db.execute("""
                SELECT DISTINCT u.email FROM users u
                JOIN subscriptions s ON s.user_id = u.id
                WHERE s.active = 1
            """).fetchall()
        else:
            rows = db.execute("SELECT email FROM users").fetchall()

    emails = [r["email"] for r in rows]
    if not emails:
        return {"ok": True, "sent": 0, "failed": 0}

    # Оборачиваем тело в общий HTML-шаблон письма
    full_html = _html(data.subject, data.html_body)

    sent = 0
    failed = 0
    for email in emails:
        ok = await _send(email, data.subject, full_html)
        if ok:
            sent += 1
        else:
            failed += 1

    return {"ok": True, "sent": sent, "failed": failed, "total": len(emails)}


@router.get("/newsletter/count")
def newsletter_count(audience: str = "all", _: dict = Depends(require_admin)):
    """Количество получателей для выбранной аудитории."""
    with get_db() as db:
        if audience == "active":
            count = db.execute("""
                SELECT COUNT(DISTINCT u.id) FROM users u
                JOIN subscriptions s ON s.user_id = u.id
                WHERE s.active = 1
            """).fetchone()[0]
        else:
            count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    return {"count": count}


# ── Модерация чата сообщества ───────────────────────────────────────────────

@router.get("/community")
def admin_list_community(limit: int = 100, _: dict = Depends(require_admin)):
    limit = max(1, min(limit, 300))
    with get_db() as db:
        rows = db.execute("""
            SELECT m.id, m.user_id, u.email, u.chat_nickname, m.text, m.deleted, m.created_at,
                   (SELECT rw_username FROM subscriptions
                    WHERE user_id = u.id AND rw_username IS NOT NULL AND rw_username != ''
                    ORDER BY id DESC LIMIT 1) AS rw_username
            FROM community_messages m JOIN users u ON u.id = m.user_id
            ORDER BY m.id DESC LIMIT ?
        """, (limit,)).fetchall()
    return [dict(r) for r in rows]


@router.delete("/community/{message_id}")
def admin_delete_community_message(message_id: int, _: dict = Depends(require_admin)):
    with get_db() as db:
        db.execute("UPDATE community_messages SET deleted=1 WHERE id=?", (message_id,))
    return {"ok": True}


# ── Нагрузка на ноды (CPU/RAM/сеть/юзеры онлайн) ────────────────────────────

@router.get("/nodes-load")
async def admin_nodes_load(_: dict = Depends(require_admin)):
    from services.remnawave import get_nodes_load
    try:
        nodes = await get_nodes_load()
    except Exception as e:
        raise HTTPException(502, f"Не удалось получить данные от RemnaWave: {e}")
    return {"nodes": nodes}
