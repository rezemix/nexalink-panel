# backend/routers/payments.py
import hashlib, hmac, uuid
from datetime import datetime, timedelta

import httpx
from fastapi import APIRouter, HTTPException, Depends, Request
from pydantic import BaseModel
from typing import Optional

from database import get_db, trial_already_used, record_trial_fingerprint, track_event
from config import (
    LAVA_API_KEY, LAVA_WEBHOOK_SECRET, LAVA_API_URL, LAVA_PRODUCTS,
    SITE_URL, PLANS, REFERRAL_BONUS_DAYS, MONEY_BACK_DAYS
)
from routers.auth import get_current_user
from limiter import limiter
from services.remnawave import (
    create_rw_user, disable_rw_user, extend_rw_user, reset_rw_user_traffic,
    list_servers as rw_list_servers, get_user_traffic,
)

router = APIRouter()


# ── Lava.top helpers ───────────────────────────────────────────────────────

def verify_lava_webhook(request_api_key: str) -> bool:
    """
    Lava.top передаёт X-Api-Key заголовок — наш собственный ключ,
    который мы указали при настройке вебхука в ЛК lava.top.
    Сравниваем через hmac.compare_digest для защиты от timing-атак.
    """
    if not LAVA_WEBHOOK_SECRET:
        return False
    return hmac.compare_digest(request_api_key, LAVA_WEBHOOK_SECRET)


# ── Schemas ───────────────────────────────────────────────────────────────

class CreatePaymentIn(BaseModel):
    plan_id: str
    promo_code: str | None = None
    payment_method: str | None = None  # None = обычная, "SBP" = СБП
    promo_code: Optional[str] = None

class PromoCheckIn(BaseModel):
    code: str

class PromoRedeemIn(BaseModel):
    code: str


# ── Promo check ──────────────────────────────────────────────────────────

@router.post("/promo/check")
@limiter.limit("20/minute")
def check_promo(data: PromoCheckIn, request: Request, current: dict = Depends(get_current_user)):
    code = data.code.strip().upper()
    with get_db() as db:
        promo = db.execute("SELECT * FROM promo_codes WHERE code=?", (code,)).fetchone()

    if not promo:
        raise HTTPException(404, "Промокод не найден")

    if promo["expires_at"]:
        if datetime.fromisoformat(promo["expires_at"]) < datetime.utcnow():
            raise HTTPException(400, "Промокод истёк")

    if promo["uses_left"] is not None and promo["uses_left"] <= 0:
        raise HTTPException(400, "Промокод больше не действует")

    return {"code": code, "discount_pct": promo["discount_pct"]}


# ── Redeem promo → бонусные дни ─────────────────────────────────────────────
# Lava.top не поддерживает произвольную сумму счёта (цена жёстко привязана к
# offerId в личном кабинете), поэтому проценты скидки на реальную оплату не
# влияют. Для акций используем бонусные дни — начисляются сразу на аккаунт и
# применяются при следующей оплате (так же, как реферальные/ачивочные бонусы).
@router.post("/promo/redeem")
@limiter.limit("10/hour")
def redeem_promo(data: PromoRedeemIn, request: Request, current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])
    code = data.code.strip().upper()

    with get_db() as db:
        promo = db.execute("SELECT * FROM promo_codes WHERE code=?", (code,)).fetchone()
        if not promo:
            raise HTTPException(404, "Промокод не найден")

        if promo["expires_at"] and datetime.fromisoformat(promo["expires_at"]) < datetime.utcnow():
            raise HTTPException(400, "Промокод истёк")

        if promo["uses_left"] is not None and promo["uses_left"] <= 0:
            raise HTTPException(400, "Промокод больше не действует")

        if not promo["bonus_days"]:
            raise HTTPException(
                400,
                "Этот промокод даёт скидку при оплате — введите его на странице выбора тарифа, а не здесь"
            )

        already = db.execute(
            "SELECT 1 FROM promo_redemptions WHERE user_id=? AND code=?", (user_id, code)
        ).fetchone()
        if already:
            raise HTTPException(400, "Вы уже активировали этот промокод")

        db.execute(
            "INSERT INTO promo_redemptions (user_id, code) VALUES (?, ?)", (user_id, code)
        )
        db.execute(
            "UPDATE users SET bonus_days = bonus_days + ? WHERE id=?",
            (promo["bonus_days"], user_id)
        )
        if promo["uses_left"] is not None:
            db.execute("UPDATE promo_codes SET uses_left = uses_left - 1 WHERE code=?", (code,))

    return {
        "message": f"Начислено {promo['bonus_days']} бонусных дней — применятся при следующей оплате",
        "bonus_days": promo["bonus_days"],
    }


# ── Create invoice ────────────────────────────────────────────────────────

@router.post("/create")
@limiter.limit("10/minute")
async def create_payment(data: CreatePaymentIn, request: Request,
                         current: dict = Depends(get_current_user)):
    plan = PLANS.get(data.plan_id)
    if not plan or plan.get("is_trial"):
        raise HTTPException(400, "Тариф не найден")

    # Lava.top требует product_id, созданный в ЛК
    product_id = LAVA_PRODUCTS.get(data.plan_id)
    if not product_id:
        raise HTTPException(503, "Оплата временно недоступна — обратитесь в поддержку")

    user_id  = int(current["sub"])
    order_id = str(uuid.uuid4())
    amount   = float(plan["price_rub"])

    # Применяем промокод
    discount_pct = 0
    promo_code   = None
    if data.promo_code:
        promo_code = data.promo_code.strip().upper()
        with get_db() as db:
            promo = db.execute("SELECT * FROM promo_codes WHERE code=?", (promo_code,)).fetchone()
        if not promo:
            raise HTTPException(404, "Промокод не найден")
        if promo["expires_at"] and datetime.fromisoformat(promo["expires_at"]) < datetime.utcnow():
            raise HTTPException(400, "Промокод истёк")
        if promo["uses_left"] is not None and promo["uses_left"] <= 0:
            raise HTTPException(400, "Промокод больше не действует")
        discount_pct = promo["discount_pct"]
        amount = round(amount * (1 - discount_pct / 100), 2)

    # Минимальная сумма — 1 рубль
    amount = max(amount, 1.0)

    # Получаем email пользователя для Lava.top
    with get_db() as db:
        user = db.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()
        buyer_email = user["email"]

    # Сохраняем pending-платёж (используем order_id как наш внутренний ID,
    # contractId от Lava.top сохраним при обработке webhook)
    with get_db() as db:
        db.execute("""
            INSERT INTO payments (user_id, plan_id, amount_rub, enot_order_id, status, promo_code, discount_pct)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
        """, (user_id, data.plan_id, amount, order_id, promo_code, discount_pct))

    # Создаём инвойс в Lava.top
    # POST https://gate.lava.top/api/v2/invoice
    payload = {
        "email":      buyer_email,
        "offerId":    product_id,
        "currency":   "RUB",
        "successUrl": f"{SITE_URL}/cabinet?payment=success",
        "failUrl":    f"{SITE_URL}/cabinet?payment=fail",
    }

    # СБП через PAY2ME провайдер
    if data.payment_method == "SBP":
        payload["paymentMethod"] = "PAY2ME"

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{LAVA_API_URL}/api/v2/invoice",
            json=payload,
            headers={
                "X-Api-Key": LAVA_API_KEY,
                "Content-Type": "application/json",
            },
            timeout=10,
        )

    if resp.status_code not in (200, 201):
        raise HTTPException(502, "Ошибка создания платежа")

    result = resp.json()
    # Lava.top возвращает {"id": "...", "paymentUrl": "..."}
    pay_url     = result.get("paymentUrl") or result.get("url")
    contract_id = result.get("id") or result.get("contractId")

    if not pay_url:
        raise HTTPException(502, "Не получили ссылку на оплату")

    # Сохраняем contractId от lava.top, чтобы сопоставить с webhook
    if contract_id:
        with get_db() as db:
            db.execute(
                "UPDATE payments SET enot_order_id=? WHERE enot_order_id=?",
                (contract_id, order_id)
            )
        order_id = contract_id

    return {"payment_url": pay_url, "order_id": order_id}


# ── Trial ─────────────────────────────────────────────────────────────────

class TrialIn(BaseModel):
    fingerprint: Optional[str] = None


def _client_ip(request: Request) -> str:
    """
    Реальный IP клиента.

    ВАЖНО: не парсим X-Forwarded-For вручную. nginx дописывает настоящий IP
    в КОНЕЦ этого заголовка (proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for),
    а первое значение в цепочке полностью подконтрольно клиенту — бот может
    прислать любой X-Forwarded-For сам, и наивный fwd.split(',')[0] возьмёт
    именно поддельное значение. uvicorn запущен за доверенным прокси (nginx на
    127.0.0.1) и его встроенный ProxyHeadersMiddleware уже правильно
    разворачивает request.client.host в реальный IP — используем его напрямую.
    """
    return request.client.host if request.client else "unknown"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@router.post("/trial")
@limiter.limit("5/hour")
async def activate_trial(data: TrialIn, request: Request,
                         current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])

    ip_hash     = _hash(_client_ip(request))
    device_hash = _hash(data.fingerprint) if data.fingerprint else None

    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if user["trial_used"]:
            raise HTTPException(400, "Пробный период уже использован")

        active_sub = db.execute(
            "SELECT id FROM subscriptions WHERE user_id=? AND active=1", (user_id,)
        ).fetchone()
        if active_sub:
            raise HTTPException(400, "У вас уже есть активная подписка")

    # Проверка на повторную активацию с того же устройства / массовый абуз с IP
    if trial_already_used(ip_hash, device_hash):
        # НЕ помечаем trial_used=1 — блокировка "мягкая": если это семья за одним
        # роутером и лимит ещё не достигнут, пользователь сможет активировать позже.
        # Постоянную пометку ставим только при реальной выдаче триала ниже.
        raise HTTPException(
            400,
            "С этого устройства уже активировали пробный период. "
            "Если вы в одной сети с другим пользователем — выберите платный тариф, "
            "либо напишите в поддержку, мы поможем."
        )

    plan  = PLANS["trial"]
    expires = datetime.utcnow() + timedelta(days=plan["days"])
    rw_user = await create_rw_user(user_id, plan["days"], plan["traffic_gb"],
                                    device_limit=plan.get("device_limit", 1))

    with get_db() as db:
        db.execute("UPDATE users SET trial_used=1 WHERE id=?", (user_id,))
        db.execute("""
            INSERT INTO subscriptions (user_id, plan_id, expires_at, rw_uuid, rw_username, sub_url, device_limit)
            VALUES (?, 'trial', ?, ?, ?, ?, ?)
        """, (user_id, expires.isoformat(), rw_user["uuid"],
              rw_user["username"], rw_user["subscription_url"], plan.get("device_limit", 1)))

    record_trial_fingerprint(ip_hash, device_hash, user_id)

    try:
        track_event("trial_activated", meta=f"user:{user_id}")
    except Exception:
        pass

    return {"message": "Пробный период активирован", "expires_at": expires.isoformat(),
            "sub_url": rw_user["subscription_url"]}


# ── Webhook от Lava.top ───────────────────────────────────────────────────

@router.post("/webhook")
async def webhook(request: Request):
    # Lava.top аутентифицирует вебхук через X-Api-Key заголовок
    api_key = request.headers.get("X-Api-Key", "")
    if not verify_lava_webhook(api_key):
        raise HTTPException(400, "Invalid webhook key")

    data = await request.json()

    # Lava.top webhook payload:
    # { "eventType": "payment.success", "contractId": "...",
    #   "buyer": {"email": "..."}, "amount": 199, "currency": "RUB",
    #   "product": {"id": "...", "title": "..."}, "status": "completed" }
    event_type  = data.get("eventType", "")
    contract_id = data.get("contractId", "")
    status      = data.get("status", "")

    # Обрабатываем только успешные платежи
    if event_type != "payment.success" or status != "completed":
        return {"ok": True}

    if not contract_id:
        return {"ok": True}

    with get_db() as db:
        payment = db.execute(
            "SELECT * FROM payments WHERE enot_order_id=? AND status='pending'",
            (contract_id,)
        ).fetchone()
        if not payment:
            return {"ok": True}  # уже обработан или не найден

        plan    = PLANS.get(payment["plan_id"])
        user_id = payment["user_id"]

        # Учитываем бонусные дни пользователя.
        # Пересчитываем из user_achievements — на случай если пользователь
        # оплатил не заходя в кабинет (где бонусы обычно начисляются).
        user = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        # users.bonus_days уже содержит все бонусы: реферальные + достижения.
        # Просто берём его напрямую — без сложной логики с SUM(user_achievements),
        # которая приводила к задвоению при повторных оплатах.
        bonus_days = int(user["bonus_days"] or 0)
        total_days = plan["days"] + bonus_days

        expires = datetime.utcnow() + timedelta(days=total_days)

        # Существующая подписка
        existing = db.execute(
            "SELECT * FROM subscriptions WHERE user_id=? AND active=1", (user_id,)
        ).fetchone()

        # Это первая оплата пользователя?
        prior_paid = db.execute(
            "SELECT COUNT(*) FROM payments WHERE user_id=? AND status='paid'", (user_id,)
        ).fetchone()[0]
        is_first_payment = (prior_paid == 0)

    # Создаём/продлеваем пользователя в RemnaWave
    device_limit = plan.get("device_limit", 1)

    if existing and existing["rw_uuid"]:
        await extend_rw_user(existing["rw_uuid"], expires, plan["traffic_gb"], device_limit=device_limit)
        # Сбрасываем трафик при первой оплате — пользователь переходит с триала
        # на платный тариф, трафик триала не должен учитываться
        if is_first_payment:
            await reset_rw_user_traffic(existing["rw_uuid"])
        rw_data = {
            "uuid":             existing["rw_uuid"],
            "username":         existing["rw_username"],
            "subscription_url": existing["sub_url"],
        }
    else:
        rw_data = await create_rw_user(user_id, total_days, plan["traffic_gb"],
                                       device_limit=device_limit)

    with get_db() as db:
        # Деактивируем старую подписку
        db.execute("UPDATE subscriptions SET active=0 WHERE user_id=?", (user_id,))
        # Создаём новую
        db.execute("""
            INSERT INTO subscriptions
                (user_id, plan_id, expires_at, rw_uuid, rw_username, sub_url, active, device_limit)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
        """, (user_id, payment["plan_id"], expires.isoformat(),
              rw_data["uuid"], rw_data["username"], rw_data["subscription_url"],
              device_limit))

        # Помечаем платёж как оплаченный
        db.execute("""
            UPDATE payments SET status='paid', paid_at=datetime('now')
            WHERE enot_order_id=?
        """, (contract_id,))

        # Списываем использованные бонусные дни
        if bonus_days:
            db.execute("UPDATE users SET bonus_days=0 WHERE id=?", (user_id,))

        # Уменьшаем счётчик использований промокода
        if payment["promo_code"]:
            db.execute("""
                UPDATE promo_codes
                SET uses_left = CASE WHEN uses_left IS NOT NULL THEN uses_left-1 ELSE NULL END
                WHERE code=?
            """, (payment["promo_code"],))

        # Реферальный бонус — только за первую оплату приглашённого
        if is_first_payment:
            ref_row = db.execute(
                "SELECT referrer_id, bonus_given FROM referrals WHERE referred_id=?",
                (user_id,)
            ).fetchone()
            if ref_row and not ref_row["bonus_given"]:
                referrer_id = ref_row["referrer_id"]
                db.execute(
                    "UPDATE users SET bonus_days = bonus_days + ? WHERE id=?",
                    (REFERRAL_BONUS_DAYS, referrer_id)
                )
                db.execute(
                    "UPDATE referrals SET bonus_given=1 WHERE referred_id=?",
                    (user_id,)
                )

    try:
        track_event("payment_success",
                    meta=f"user:{user_id};plan:{payment['plan_id']};amount:{payment['amount_rub']}")
    except Exception:
        pass

    return {"ok": True}


# ── Refund request ──────────────────────────────────────────────────────

@router.post("/refund-request")
@limiter.limit("5/hour")
def request_refund(request: Request, current: dict = Depends(get_current_user)):
    """
    Пользователь запрашивает возврат по гарантии (MONEY_BACK_DAYS).
    Помечает последний оплаченный платёж как запрошенный к возврату —
    фактический возврат делает администратор через Enot.io.
    """
    user_id = int(current["sub"])
    with get_db() as db:
        payment = db.execute("""
            SELECT * FROM payments
            WHERE user_id=? AND status='paid'
            ORDER BY paid_at DESC LIMIT 1
        """, (user_id,)).fetchone()

        if not payment:
            raise HTTPException(404, "Оплаченных подписок не найдено")

        if payment["refund_requested"]:
            raise HTTPException(400, "Запрос на возврат уже отправлен")

        paid_at = datetime.fromisoformat(payment["paid_at"])
        days_since = (datetime.utcnow() - paid_at).days
        if days_since > MONEY_BACK_DAYS:
            raise HTTPException(
                400,
                f"Гарантия возврата действует {MONEY_BACK_DAYS} дней с момента оплаты. "
                f"Прошло {days_since} дней."
            )

        db.execute("UPDATE payments SET refund_requested=1 WHERE id=?", (payment["id"],))

    return {"message": "Запрос на возврат принят. Мы свяжемся с вами в течение 24 часов."}


@router.get("/refund-eligibility")
def refund_eligibility(current: dict = Depends(get_current_user)):
    """Проверяет, доступна ли гарантия возврата для последнего платежа."""
    user_id = int(current["sub"])
    with get_db() as db:
        payment = db.execute("""
            SELECT * FROM payments
            WHERE user_id=? AND status='paid'
            ORDER BY paid_at DESC LIMIT 1
        """, (user_id,)).fetchone()

    if not payment:
        return {"eligible": False, "reason": "no_payment"}

    # Возврат выполнен администратором
    if payment["refund_requested"] == 2:
        return {"eligible": False, "reason": "refund_done", "paid_at": payment["paid_at"]}

    # Запрос уже отправлен — ждём выполнения
    if payment["refund_requested"] == 1:
        return {"eligible": False, "reason": "already_requested", "paid_at": payment["paid_at"]}

    paid_at = datetime.fromisoformat(payment["paid_at"])
    days_since = (datetime.utcnow() - paid_at).days
    days_left  = MONEY_BACK_DAYS - days_since

    if days_left <= 0:
        return {"eligible": False, "reason": "expired"}

    return {"eligible": True, "days_left": days_left, "money_back_days": MONEY_BACK_DAYS}


# ── Servers list (информационно, из RemnaWave) ───────────────────────────

@router.get("/servers")
async def get_servers_list():
    try:
        servers = await rw_list_servers()
    except Exception:
        return []
    return servers
