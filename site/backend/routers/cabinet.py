# backend/routers/cabinet.py
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException
from database import get_db
from routers.auth import get_current_user
from config import PLANS, SITE_URL, REFERRAL_BONUS_DAYS
from services.remnawave import get_user_traffic, disable_rw_user

router = APIRouter()

# Бонусные дни за разовое открытие достижения (выдаются один раз через user_achievements).
# Суммарно при разблокировке всех 10 — 24 дня. "launch" — без бонуса (защита от
# фейковых регистраций), остальное привязано к платящим/удерживающим действиям.
ACHIEVEMENT_BONUS_DAYS = {
    "launch":         0,
    "orbit":          1,
    "first_payment":  2,
    "long_flight":    3,
    "year_in_space":  5,
    "commander":      2,
    "fleet":          5,
    "gift_giver":     2,
    "week_streak":    1,
    "month_streak":   3,
}


# Статичные данные о достижениях (id, иконка, название, описание) —
# используются и в кабинете, и в админ-аналитике.
ACHIEVEMENTS_META = [
    {"id": "launch",        "icon": "🚀", "title": "Старт миссии",
     "description": "Зарегистрировались в NEXALINK"},
    {"id": "orbit",         "icon": "🛰️", "title": "Выход на орбиту",
     "description": "Активировали тестовый период или подписку"},
    {"id": "first_payment", "icon": "🪙", "title": "Первый шаг в космос",
     "description": "Оплатили первую подписку"},
    {"id": "long_flight",   "icon": "🌍", "title": "Долгий полёт",
     "description": "С нами уже больше 30 дней"},
    {"id": "year_in_space", "icon": "🪐", "title": "Год в космосе",
     "description": "Оформили годовую подписку"},
    {"id": "commander",     "icon": "👨‍🚀", "title": "Командир экипажа",
     "description": "Пригласили друга, который оплатил подписку"},
    {"id": "fleet",         "icon": "🌌", "title": "Флот растёт",
     "description": "Привели 5 друзей, оплативших подписку"},
    {"id": "gift_giver",    "icon": "🎁", "title": "Дарите космос",
     "description": "Подарили подписку другу"},
    {"id": "week_streak",   "icon": "📡", "title": "Неделя на орбите",
     "description": "Заходили в кабинет 7 дней подряд"},
    {"id": "month_streak",  "icon": "🌠", "title": "Месяц в полёте",
     "description": "Заходили в кабинет 30 дней подряд"},
]


# Звания — косметическая прогрессия по количеству разблокированных достижений.
# Не даёт бонусов, только статус рядом с email в кабинете.
RANKS = [
    {"min": 1,  "icon": "🧑‍🚀", "title": "Кандидат в отряд"},
    {"min": 3,  "icon": "👨‍🚀", "title": "Космонавт-стажёр"},
    {"min": 5,  "icon": "🛸", "title": "Пилот корабля"},
    {"min": 7,  "icon": "🎖️", "title": "Командир экипажа"},
    {"min": 10, "icon": "⭐", "title": "Генерал космофлота"},
]


def get_rank(unlocked_count, total_count):
    rank = RANKS[0]
    for r in RANKS:
        if unlocked_count >= r["min"]:
            rank = r

    next_rank = next((r for r in RANKS if r["min"] > unlocked_count), None)
    return {
        "icon": rank["icon"],
        "title": rank["title"],
        "unlocked_count": unlocked_count,
        "total_count": total_count,
        "next_title": next_rank["title"] if next_rank else None,
        "next_at": next_rank["min"] if next_rank else None,
    }


def build_achievements(user, sub_data, paid_count, ref_count, had_year_plan, gifts_bought,
                        streak, granted_ids):
    account_age_days = (datetime.utcnow() - datetime.fromisoformat(user["created_at"])).days
    has_any_sub = sub_data is not None or user["trial_used"]

    unlocked_map = {
        "launch":        True,
        "orbit":         has_any_sub,
        "first_payment": paid_count >= 1,
        "long_flight":   account_age_days >= 30,
        "year_in_space": had_year_plan >= 1,
        "commander":     ref_count >= 1,
        "fleet":         ref_count >= 5,
        "gift_giver":    gifts_bought >= 1,
        "week_streak":   streak >= 7,
        "month_streak":  streak >= 30,
    }

    achievements = []
    for meta in ACHIEVEMENTS_META:
        a = dict(meta)
        # "sticky": если бонус уже был выдан ранее — достижение остаётся
        # разблокированным навсегда, даже если текущее состояние (например,
        # стрик) больше не удовлетворяет условию.
        a["unlocked"] = unlocked_map.get(a["id"], False) or a["id"] in granted_ids
        a["bonus_days"] = ACHIEVEMENT_BONUS_DAYS.get(a["id"], 0)
        achievements.append(a)

    return achievements


def grant_achievement_bonuses(db, user_id, achievements):
    """
    Для каждого разблокированного достижения, которое ещё не было выдано —
    начисляет бонусные дни и помечает как выданное. Возвращает список
    новых достижений (для приветственного тоста на фронтенде).
    """
    newly_unlocked = []
    for a in achievements:
        if not a["unlocked"] or a["bonus_days"] <= 0:
            continue
        cur = db.execute(
            "INSERT OR IGNORE INTO user_achievements (user_id, achievement_id, bonus_days) VALUES (?, ?, ?)",
            (user_id, a["id"], a["bonus_days"]),
        )
        if cur.rowcount > 0:
            db.execute(
                "UPDATE users SET bonus_days = bonus_days + ? WHERE id=?",
                (a["bonus_days"], user_id),
            )
            newly_unlocked.append(a)
    return newly_unlocked


def record_login_and_get_streak(db, user_id):
    """
    Отмечает сегодняшний вход в журнал, считает текущий стрик (число дней
    подряд, включая сегодня) и обновляет максимальный стрик пользователя.
    Возвращает {current_streak, longest_streak, calendar} — calendar — список
    последних 30 дней с флагом активности (для визуализации).
    """
    today = datetime.utcnow().date()
    db.execute(
        "INSERT OR IGNORE INTO login_log (user_id, date) VALUES (?, ?)",
        (user_id, today.isoformat()),
    )

    rows = db.execute(
        "SELECT date FROM login_log WHERE user_id=? AND date >= ? ORDER BY date",
        (user_id, (today - timedelta(days=59)).isoformat()),
    ).fetchall()
    active_dates = {r["date"] for r in rows}

    # Текущий стрик: считаем от сегодня назад, пока даты есть в журнале
    current_streak = 0
    d = today
    while d.isoformat() in active_dates:
        current_streak += 1
        d -= timedelta(days=1)

    longest = db.execute(
        "SELECT longest_streak FROM users WHERE id=?", (user_id,)
    ).fetchone()[0] or 0
    if current_streak > longest:
        db.execute("UPDATE users SET longest_streak=? WHERE id=?", (current_streak, user_id))
        longest = current_streak

    calendar = []
    for i in range(29, -1, -1):
        day = today - timedelta(days=i)
        calendar.append({"date": day.isoformat(), "active": day.isoformat() in active_dates})

    return {"current_streak": current_streak, "longest_streak": longest, "calendar": calendar}


@router.get("/")
async def get_cabinet(current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])
    with get_db() as db:
        user = db.execute(
            "SELECT id, email, trial_used, bonus_days, ref_code, created_at FROM users WHERE id=?",
            (user_id,)
        ).fetchone()
        sub = db.execute(
            "SELECT * FROM subscriptions WHERE user_id=? AND active=1 ORDER BY id DESC LIMIT 1",
            (user_id,)
        ).fetchone()
        last_sub = db.execute(
            "SELECT * FROM subscriptions WHERE user_id=? ORDER BY id DESC LIMIT 1",
            (user_id,)
        ).fetchone()
        payments = db.execute(
            "SELECT plan_id, amount_rub, status, promo_code, discount_pct, paid_at, created_at FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 10",
            (user_id,)
        ).fetchall()
        ref_count = db.execute(
            "SELECT COUNT(*) FROM referrals WHERE referrer_id=? AND bonus_given=1",
            (user_id,)
        ).fetchone()[0]
        ref_pending = db.execute(
            "SELECT COUNT(*) FROM referrals WHERE referrer_id=? AND bonus_given=0",
            (user_id,)
        ).fetchone()[0]
        paid_count = db.execute(
            "SELECT COUNT(*) FROM payments WHERE user_id=? AND status='paid'",
            (user_id,)
        ).fetchone()[0]
        had_year_plan = db.execute(
            "SELECT COUNT(*) FROM payments WHERE user_id=? AND plan_id='1y' AND status='paid'",
            (user_id,)
        ).fetchone()[0]
        gifts_bought = db.execute(
            "SELECT COUNT(*) FROM gift_codes WHERE buyer_user_id=? AND status IN ('paid','redeemed')",
            (user_id,)
        ).fetchone()[0]
        granted_ids = {
            r["achievement_id"] for r in db.execute(
                "SELECT achievement_id FROM user_achievements WHERE user_id=?",
                (user_id,)
            ).fetchall()
        }
        login_journal = record_login_and_get_streak(db, user_id)

    sub_data = None
    if sub:
        exp  = datetime.fromisoformat(sub["expires_at"])
        # Округляем ВВЕРХ: остаток 2 дня 23 часа должен показываться как 3 дня,
        # иначе сразу после активации триала на 3 дня видно «осталось 2 дня».
        delta = exp - datetime.utcnow()
        left = max(0, -(-delta.total_seconds() // 86400)) if delta.total_seconds() > 0 else 0
        left = int(left)
        plan = PLANS.get(sub["plan_id"], {})

        # Проверяем реальное использование трафика из RemnaWave
        traffic_used_bytes  = None
        traffic_limit_bytes = None
        traffic_exceeded    = False

        if sub["rw_uuid"]:
            try:
                traffic = await get_user_traffic(sub["rw_uuid"])
                traffic_used_bytes  = traffic["used_bytes"]
                traffic_limit_bytes = traffic["limit_bytes"]
                if traffic_limit_bytes and traffic_used_bytes >= traffic_limit_bytes:
                    traffic_exceeded = True
            except Exception:
                pass

        is_active = left > 0 and not traffic_exceeded

        # Если лимит превышен — отключаем в RemnaWave и помечаем неактивной
        if traffic_exceeded and sub["active"]:
            try:
                await disable_rw_user(sub["rw_uuid"])
            except Exception:
                pass
            with get_db() as db:
                db.execute("UPDATE subscriptions SET active=0 WHERE id=?", (sub["id"],))

        traffic_pct = None
        if traffic_limit_bytes:
            traffic_pct = min(100, round(traffic_used_bytes / traffic_limit_bytes * 100))

        sub_data = {
            "plan_id":    sub["plan_id"],
            "plan_name":  plan.get("name", sub["plan_id"]),
            "expires_at": exp.strftime("%d.%m.%Y"),
            "days_left":  left,
            "sub_url":    sub["sub_url"],
            "rw_username": sub["rw_username"],
            "is_active":  is_active,
            "device_limit": sub["device_limit"] or plan.get("device_limit", 1),
            "traffic_used_gb":  round(traffic_used_bytes / 1024**3, 2) if traffic_used_bytes is not None else None,
            "traffic_limit_gb": round(traffic_limit_bytes / 1024**3, 2) if traffic_limit_bytes else plan.get("traffic_gb"),
            "traffic_pct": traffic_pct,
            "traffic_exceeded": traffic_exceeded,
        }

    # Информация о завершённом пробном периоде (если нет активной подписки)
    trial_ended = None
    if not sub_data and user["trial_used"] and last_sub and last_sub["plan_id"] == "trial":
        exp = datetime.fromisoformat(last_sub["expires_at"])
        time_expired = exp <= datetime.utcnow()

        traffic_exhausted = False
        if last_sub["rw_uuid"]:
            try:
                traffic = await get_user_traffic(last_sub["rw_uuid"])
                if traffic["limit_bytes"] and traffic["used_bytes"] >= traffic["limit_bytes"]:
                    traffic_exhausted = True
            except Exception:
                pass

        if traffic_exhausted and not time_expired:
            reason = "traffic"
        elif time_expired and not traffic_exhausted:
            reason = "time"
        else:
            reason = "both"

        trial_ended = {"reason": reason}

    achievements = build_achievements(
        user, sub_data, paid_count, ref_count, had_year_plan, gifts_bought,
        login_journal["current_streak"], granted_ids,
    )

    # Выдаём бонусные дни за впервые разблокированные достижения
    with get_db() as db:
        newly_unlocked = grant_achievement_bonuses(db, user_id, achievements)
        # Разбивка бонусных дней для отображения в кабинете
        achievement_bonus = db.execute(
            "SELECT COALESCE(SUM(bonus_days),0) FROM user_achievements WHERE user_id=?",
            (user_id,)
        ).fetchone()[0] or 0
        referral_bonus = ref_count * REFERRAL_BONUS_DAYS

    # Текущий накопленный остаток (ещё не применён)
    current_bonus = int(user["bonus_days"] or 0) + sum(a["bonus_days"] for a in newly_unlocked)
    bonus_days_total = current_bonus

    unlocked_count = sum(1 for a in achievements if a["unlocked"])
    rank = get_rank(unlocked_count, len(achievements))

    return {
        "user": dict(user),
        "subscription": sub_data,
        "trial_ended": trial_ended,
        "achievements": achievements,
        "newly_unlocked_achievements": newly_unlocked,
        "rank": rank,
        "login_journal": login_journal,
        "payments": [dict(p) for p in payments],
        "referral": {
            "code":              user["ref_code"],
            "link":              f"{SITE_URL}/?ref={user['ref_code']}",
            "bonus_days":        bonus_days_total,
            "bonus_pending":     current_bonus,
            "bonus_achievement": int(achievement_bonus),
            "bonus_referral":    int(referral_bonus),
            "invited_paid":      ref_count,
            "invited_pending":   ref_pending,
            "bonus_per_referral": REFERRAL_BONUS_DAYS,
        },
    }
