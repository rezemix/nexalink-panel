# backend/routers/gifts.py
import hmac, secrets, uuid
from datetime import datetime, timedelta

import httpx
from fastapi import APIRouter, HTTPException, Depends, Request
from pydantic import BaseModel
from typing import Optional

from database import get_db
from config import LAVA_API_KEY, LAVA_WEBHOOK_SECRET, LAVA_API_URL, LAVA_PRODUCTS, SITE_URL, PLANS
from routers.auth import get_current_user
from limiter import limiter
from services.remnawave import create_rw_user

router = APIRouter()


def verify_lava_webhook(request_api_key: str) -> bool:
    if not LAVA_WEBHOOK_SECRET:
        return False
    return hmac.compare_digest(request_api_key, LAVA_WEBHOOK_SECRET)


class BuyGiftIn(BaseModel):
    plan_id: str

class RedeemGiftIn(BaseModel):
    code: str


# ── Buy gift ─────────────────────────────────────────────────────────────

@router.post("/buy")
@limiter.limit("10/minute")
async def buy_gift(data: BuyGiftIn, request: Request, current: dict = Depends(get_current_user)):
    plan = PLANS.get(data.plan_id)
    if not plan or plan.get("is_trial"):
        raise HTTPException(400, "Тариф не найден")

    product_id = LAVA_PRODUCTS.get(data.plan_id)
    if not product_id:
        raise HTTPException(503, "Оплата временно недоступна — обратитесь в поддержку")

    user_id   = int(current["sub"])
    order_id  = str(uuid.uuid4())
    gift_code = secrets.token_urlsafe(8).upper()

    # Получаем email покупателя
    with get_db() as db:
        user = db.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()
        buyer_email = user["email"]

    with get_db() as db:
        db.execute("""
            INSERT INTO gift_codes
                (code, plan_id, buyer_user_id, enot_order_id, status, created_at)
            VALUES (?, ?, ?, ?, 'pending', datetime('now'))
        """, (gift_code, data.plan_id, user_id, order_id))

    # Создаём инвойс в Lava.top
    payload = {
        "email":      buyer_email,
        "offerId":    product_id,
        "currency":   "RUB",
        "successUrl": f"{SITE_URL}/cabinet?gift=success",
        "failUrl":    f"{SITE_URL}/cabinet?gift=fail",
    }

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{LAVA_API_URL}/api/v2/invoice",
            json=payload,
            headers={"X-Api-Key": LAVA_API_KEY, "Content-Type": "application/json"},
            timeout=10,
        )

    if resp.status_code not in (200, 201):
        raise HTTPException(502, "Ошибка создания платежа")

    result      = resp.json()
    pay_url     = result.get("url") or result.get("paymentUrl")
    contract_id = result.get("contractId")

    if not pay_url:
        raise HTTPException(502, "Не получили ссылку на оплату")

    # Сохраняем contractId от lava.top
    if contract_id:
        with get_db() as db:
            db.execute(
                "UPDATE gift_codes SET enot_order_id=? WHERE enot_order_id=?",
                (contract_id, order_id)
            )
        order_id = contract_id

    return {"payment_url": pay_url, "order_id": order_id, "gift_code": gift_code}


# ── Webhook ───────────────────────────────────────────────────────────────

@router.post("/webhook")
async def gift_webhook(request: Request):
    api_key = request.headers.get("X-Api-Key", "")
    if not verify_lava_webhook(api_key):
        raise HTTPException(400, "Invalid webhook key")

    data = await request.json()

    event_type  = data.get("eventType", "")
    contract_id = data.get("contractId", "")
    status      = data.get("status", "")

    if event_type != "payment.success" or status != "completed":
        return {"ok": True}

    if not contract_id:
        return {"ok": True}

    with get_db() as db:
        gift = db.execute(
            "SELECT * FROM gift_codes WHERE enot_order_id=? AND status='pending'",
            (contract_id,)
        ).fetchone()
        if not gift:
            return {"ok": True}

        db.execute(
            "UPDATE gift_codes SET status='paid', paid_at=datetime('now') WHERE enot_order_id=?",
            (contract_id,)
        )

    return {"ok": True}


# ── Redeem gift ───────────────────────────────────────────────────────────

@router.post("/redeem")
@limiter.limit("10/minute")
async def redeem_gift(data: RedeemGiftIn, request: Request, current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])
    code    = data.code.strip().upper()

    with get_db() as db:
        gift = db.execute(
            "SELECT * FROM gift_codes WHERE code=?", (code,)
        ).fetchone()

        if not gift:
            raise HTTPException(404, "Подарочный код не найден")
        if gift["status"] != "paid":
            raise HTTPException(400, "Код ещё не оплачен или уже использован")
        if gift["redeemed_by"]:
            raise HTTPException(400, "Этот код уже был активирован")
        if gift["buyer_user_id"] == user_id:
            raise HTTPException(400, "Нельзя активировать свой же подарочный код — подарите другу!")

        active = db.execute(
            "SELECT id FROM subscriptions WHERE user_id=? AND active=1", (user_id,)
        ).fetchone()
        if active:
            raise HTTPException(400, "У вас уже есть активная подписка. Дождитесь её истечения.")

        plan    = PLANS[gift["plan_id"]]
        expires = datetime.utcnow() + timedelta(days=plan["days"])
        rw_user = await create_rw_user(user_id, plan["days"], plan["traffic_gb"],
                                       device_limit=plan.get("device_limit", 1))

        db.execute("""
            INSERT INTO subscriptions (user_id, plan_id, expires_at, rw_uuid, rw_username, sub_url, active, device_limit)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
        """, (user_id, gift["plan_id"], expires.isoformat(),
              rw_user["uuid"], rw_user["username"], rw_user["subscription_url"],
              plan.get("device_limit", 1)))

        db.execute(
            "UPDATE gift_codes SET status='redeemed', redeemed_by=?, redeemed_at=datetime('now') WHERE code=?",
            (user_id, code)
        )

    return {
        "message":    f"Подарочная подписка «{plan['name']}» активирована!",
        "expires_at": expires.strftime("%d.%m.%Y"),
        "sub_url":    rw_user["subscription_url"],
    }


# ── My gifts ──────────────────────────────────────────────────────────────

@router.get("/my")
def my_gifts(current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])
    with get_db() as db:
        gifts = db.execute("""
            SELECT code, plan_id, status, paid_at, redeemed_at
            FROM gift_codes WHERE buyer_user_id=?
            ORDER BY created_at DESC LIMIT 20
        """, (user_id,)).fetchall()
    return [dict(g) for g in gifts]
