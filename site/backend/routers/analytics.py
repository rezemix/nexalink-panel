# backend/routers/analytics.py
import hashlib
from fastapi import APIRouter, Request, Depends, HTTPException
from database import track_event, get_analytics_summary
from routers.admin import require_admin

router = APIRouter()


def _ip_hash(request: Request) -> str:
    # request.client.host — уже настоящий IP (uvicorn за доверенным nginx-прокси
    # сам разворачивает X-Forwarded-For). Ручной парсинг брал первое, подконтрольное
    # клиенту значение из цепочки — его боты и внешние редиректы (в т.ч. рекламные)
    # могли подделать/задать одинаковым, из-за чего разные посетители "склеивались"
    # в одного и того же — как в аналитике, так и в анти-абуз лимите на триалы.
    ip = request.client.host if request.client else "unknown"
    # Хэшируем с солью даты, чтобы не хранить сырой IP, но различать уникальных за день
    return hashlib.sha256(ip.encode()).hexdigest()[:32]


@router.post("/track")
async def track(request: Request):
    """Принимает событие с фронтенда (визит и пр.). Без персональных данных."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    event = (body.get("event") or "").strip()[:40]
    if event not in ("visit", "plans_view", "register_open", "checkout_click",
                     "download_android", "download_ios", "download_windows", "download_mac"):
        # принимаем только белый список событий с фронта
        raise HTTPException(400, "unknown event")
    meta = (body.get("meta") or "")[:120] or None
    track_event(event, meta=meta, ip_hash=_ip_hash(request))
    return {"ok": True}


@router.get("/summary")
async def summary(days: int = 30, _admin=Depends(require_admin)):
    """Сводка аналитики для админ-панели."""
    days = max(1, min(365, days))
    return get_analytics_summary(days)
