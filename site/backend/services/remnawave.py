# backend/services/remnawave.py
import uuid
from datetime import datetime
import httpx
from config import RW_URL, RW_TOKEN, RW_SQUAD_UUID


def _headers():
    return {"Authorization": f"Bearer {RW_TOKEN}", "Content-Type": "application/json"}


async def create_rw_user(user_id: int, days: int, traffic_gb: int,
                          device_limit: int = 1, squad_uuid: str = None) -> dict:
    username      = f"nx_{user_id}_{uuid.uuid4().hex[:6]}"
    expire_dt     = datetime.utcnow().replace(microsecond=0)
    expire_dt     = expire_dt.fromtimestamp(expire_dt.timestamp() + days * 86400)
    expire_str    = expire_dt.isoformat() + "Z"
    traffic_bytes = traffic_gb * 1024 ** 3
    squad         = squad_uuid or RW_SQUAD_UUID

    async with httpx.AsyncClient(verify=False) as client:
        resp = await client.post(
            f"{RW_URL}/api/users",
            headers=_headers(),
            json={
                "username":             username,
                "trafficLimitBytes":    traffic_bytes,
                "trafficLimitStrategy": "MONTH",
                "expireAt":             expire_str,
                "status":               "ACTIVE",
                "activeInternalSquads": [squad],
                "hwidDeviceLimit":      device_limit,
            },
            timeout=15,
        )
        if resp.status_code >= 400:
            print(f"[RemnaWave error] {resp.status_code}: {resp.text}")
        resp.raise_for_status()
        data = resp.json()

    response = data.get("response", data)
    return {
        "uuid":             response.get("uuid", ""),
        "username":         username,
        "subscription_url": response.get("subscriptionUrl", ""),
    }


async def extend_rw_user(rw_uuid: str, new_expires: datetime, traffic_gb: int,
                          device_limit: int = None):
    expire_str = new_expires.replace(microsecond=0).isoformat() + "Z"
    payload = {
        "uuid":                 rw_uuid,
        "expireAt":             expire_str,
        "trafficLimitBytes":    traffic_gb * 1024 ** 3,
        "trafficLimitStrategy": "MONTH",
        "status":               "ACTIVE",
    }
    if device_limit is not None:
        payload["hwidDeviceLimit"] = device_limit

    async with httpx.AsyncClient(verify=False) as client:
        resp = await client.patch(
            f"{RW_URL}/api/users",
            headers=_headers(),
            json=payload,
            timeout=15,
        )
        if resp.status_code >= 400:
            print(f"[RemnaWave extend error] {resp.status_code}: {resp.text}")


async def list_servers() -> list[dict]:
    """
    Возвращает список доступных серверов (на основе internal squads и их нод)
    для информационного отображения в кабинете.
    """
    async with httpx.AsyncClient(verify=False) as client:
        resp = await client.get(
            f"{RW_URL}/api/nodes",
            headers=_headers(),
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()

    nodes = data.get("response", data)
    if isinstance(nodes, dict):
        nodes = nodes.get("nodes", [])

    servers = []
    for n in nodes:
        if n.get("isDisabled"):
            continue
        servers.append({
            "name":    n.get("name", "node"),
            "country": n.get("countryCode", ""),
            "online":  bool(n.get("isConnected", False)),
        })
    return servers


async def get_nodes_status() -> tuple[list[dict], int]:
    """Возвращает список нод с их статусом подключения и измеренной задержкой."""
    import time
    start = time.monotonic()
    async with httpx.AsyncClient(verify=False) as client:
        resp = await client.get(
            f"{RW_URL}/api/nodes",
            headers=_headers(),
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
    latency_ms = int((time.monotonic() - start) * 1000)

    nodes = data.get("response", data)
    if isinstance(nodes, dict):
        nodes = nodes.get("nodes", [])

    result = []
    for n in nodes:
        result.append({
            "name":       n.get("name", "node"),
            "country":    n.get("countryCode", ""),
            "connected":  bool(n.get("isConnected", False)),
            "disabled":   bool(n.get("isDisabled", False)),
            "xray_uptime": n.get("xrayUptime", None),
        })
    return result, latency_ms


async def get_nodes_load() -> list[dict]:
    """
    Данные по нагрузке нод для админ-панели (в отличие от get_nodes_status —
    не просто online/offline, а CPU/RAM/сеть/юзеры онлайн из system.stats,
    которые RemnaWave и так собирает с каждой ноды).
    """
    async with httpx.AsyncClient(verify=False) as client:
        resp = await client.get(f"{RW_URL}/api/nodes", headers=_headers(), timeout=10)
        resp.raise_for_status()
        data = resp.json()

    nodes = data.get("response", data)
    if isinstance(nodes, dict):
        nodes = nodes.get("nodes", [])

    result = []
    for n in nodes:
        system = n.get("system") or {}
        info   = system.get("info")  or {}
        stats  = system.get("stats") or {}
        iface  = stats.get("interface") or {}

        mem_total = info.get("memoryTotal")
        mem_free  = stats.get("memoryFree")
        mem_used_pct = None
        if mem_total and mem_free is not None:
            mem_used_pct = round((1 - mem_free / mem_total) * 100, 1)

        load_avg = stats.get("loadAvg") or []

        result.append({
            "name":               n.get("name", "node"),
            "country":            n.get("countryCode", ""),
            "address":            n.get("address", ""),
            "connected":          bool(n.get("isConnected", False)),
            "disabled":           bool(n.get("isDisabled", False)),
            "users_online":       n.get("usersOnline"),
            "xray_uptime_sec":    n.get("xrayUptime"),
            "traffic_used_bytes": n.get("trafficUsedBytes"),
            "cpus":               info.get("cpus"),
            "load_avg_1m":        load_avg[0] if len(load_avg) > 0 else None,
            "mem_used_pct":       mem_used_pct,
            "mem_total_bytes":    mem_total,
            "rx_bytes_per_sec":   iface.get("rxBytesPerSec"),
            "tx_bytes_per_sec":   iface.get("txBytesPerSec"),
        })
    return result


async def get_user_traffic(rw_uuid: str) -> dict:
    """
    Возвращает использованный и лимитный трафик пользователя.
    Защищается от разных вариантов названия поля в ответе RemnaWave.
    """
    async with httpx.AsyncClient(verify=False) as client:
        resp = await client.get(
            f"{RW_URL}/api/users/{rw_uuid}",
            headers=_headers(),
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()

    user = data.get("response", data)

    user_traffic = user.get("userTraffic") or {}
    used_bytes = (
        user_traffic.get("usedTrafficBytes")
        or user.get("usedTrafficBytes")
        or user.get("usedTraffic")
        or user.get("usageBytes")
        or 0
    )
    limit_bytes = user.get("trafficLimitBytes", 0)

    return {
        "used_bytes":  int(used_bytes or 0),
        "limit_bytes": int(limit_bytes or 0),
        "status":      user.get("status", ""),
    }


async def reset_rw_user_traffic(rw_uuid: str):
    """Сбрасывает счётчик трафика пользователя в RemnaWave."""
    try:
        async with httpx.AsyncClient(verify=False) as client:
            resp = await client.post(
                f"{RW_URL}/api/users/bulk/reset-traffic",
                headers=_headers(),
                json={"uuids": [rw_uuid]},
                timeout=10,
            )
            if resp.status_code >= 400:
                print(f"[RemnaWave reset traffic error] {resp.status_code}: {resp.text}")
    except Exception as e:
        print(f"[RemnaWave reset traffic exception] {e}")


async def disable_rw_user(rw_uuid: str):
    """Отключает пользователя в RemnaWave (при истечении подписки)."""
    try:
        async with httpx.AsyncClient(verify=False) as client:
            await client.patch(
                f"{RW_URL}/api/users",
                headers=_headers(),
                json={"uuid": rw_uuid, "status": "DISABLED"},
                timeout=10,
            )
    except Exception:
        pass
