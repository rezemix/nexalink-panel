# backend/routers/status.py
from fastapi import APIRouter
from services.remnawave import get_nodes_status
from database import record_status_check, get_uptime_pct, get_daily_uptime, get_avg_latency

router = APIRouter()


@router.get("/")
async def get_status():
    """Публичный статус серверов — без авторизации."""
    try:
        nodes, latency_ms = await get_nodes_status()
    except Exception:
        nodes, latency_ms = [], None

    # Отключённые ноды в публичный статус не попадают: пользователю важно видеть
    # только рабочие узлы, а не внутренние адреса, которые мы держим выключенными.
    nodes = [n for n in nodes if not n.get("disabled")]

    total  = len(nodes)
    online = sum(1 for n in nodes if n["connected"] and not n["disabled"])
    all_ok = total > 0 and online == total

    # Записываем снимок в историю (раз в вызов — фронт опрашивает раз в 60с)
    record_status_check(total, online, latency_ms)

    return {
        "operational": all_ok if total > 0 else True,
        "total_nodes": total,
        "online_nodes": online,
        "latency_ms": latency_ms or get_avg_latency(1),
        "uptime_24h": get_uptime_pct(24),
        "uptime_90d": get_uptime_pct(24 * 90),
        "daily": get_daily_uptime(90),
        "nodes": [
            {
                "name":    n["name"],
                "country": n["country"],
                "status":  "online" if (n["connected"] and not n["disabled"]) else "offline",
            }
            for n in nodes
        ],
    }
