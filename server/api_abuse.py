"""Аудит злоупотреблений: риски, доказательства, действия.

Считается на лету по signups, devices, connections и трафику.
Ничего не блокирует само — только показывает и выполняет действие админа.
"""
import csv
import io
import json
import os
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

import core
import db
from auth import require_admin

router = APIRouter(prefix="/api")

BLOCK_PREFIX = "blocked:"

# Префиксы адресов, которые почти всегда означают хостинг/дата-центр:
# с таких адресов подключаются перепродавцы и боты.
DC_PREFIXES = (
    # только те пулы, где хостинг почти гарантирован — остальное решает PTR
    "5.9.", "78.46.", "116.202.", "135.181.", "144.76.", "148.251.", "159.69.", "176.9.",
    "51.38.", "51.68.", "145.239.", "151.80.", "146.19.", "193.32.", "104.131.", "138.197.", "167.99.",
    "89.163.", "91.107.", "45.12.", "188.68.", "80.66.", "194.87.",
)

OUR_EXITS = {ip.strip() for ip in os.getenv("OUR_EXITS", "").split(",") if ip.strip()}

PTR_HINTS = ("vps", "server", "hosting", "cloud", "dedic", "colo", "datacenter", "rack", "kvm",
             "virtual", "vds", "vm.", "-vm", "nodes", "seedbox", "serv.net")

RULES = {
    "multi_ip": ("Много адресов", "Подключения с десятков разных IP — признак перепродажи или бота."),
    "datacenter": ("Дата-центр", "Адреса из пулов хостингов: так подключаются продавцы, парсеры и боты."),
    "devices": ("Много устройств", "Устройств больше лимита — аккаунтом пользуются несколько человек."),
    "heavy": ("Большой трафик", "Трафик в разы выше обычного — качают через сервис постоянно."),
    "signup_flood": ("Поток регистраций", "С одного адреса создают много аккаунтов подряд."),
    "probes": ("Сканирование", "Много коротких сессий почти без трафика — проверяют доступность."),
    "fresh_bot": ("Свежий аккаунт", "Аккаунт только создан, а адресов уже много — похоже на автоматизацию."),
}

LEVELS = ((60, "critical", "Критично"), (35, "high", "Высокий"), (15, "medium", "Средний"), (0, "low", "Низкий"))


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _ensure_schema():
    """Таблица могла остаться от старой панели — приводим к нужному виду, не теряя записи."""
    cols = {r["name"] for r in db.query("PRAGMA table_info(abuse_actions)")}
    if not cols:
        db.execute(
            "CREATE TABLE abuse_actions (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT,"
            " username TEXT, action TEXT, reason TEXT, actor TEXT, user_uuid TEXT)"
        )
    elif "user_uuid" not in cols:
        db.execute("ALTER TABLE abuse_actions ADD COLUMN user_uuid TEXT")


def _action_row(r):
    return {"id": r.get("id"), "username": r.get("username"), "action": r.get("action"),
            "reason": r.get("reason"), "by": r.get("actor"), "created_at": r.get("ts"),
            "user_uuid": r.get("user_uuid")}


def _level(score):
    for edge, key, label in LEVELS:
        if score >= edge:
            return key, label
    return "low", "Низкий"


_INTEL = {}


def _load_intel():
    _INTEL.clear()
    try:
        for r in db.query("SELECT ip, is_dc FROM ip_intel"):
            _INTEL[r["ip"]] = bool(r["is_dc"])
    except Exception:
        pass


def _is_dc(ip):
    """Дата-центр: либо известный пул хостинга, либо PTR из кэша (его наполняет cron)."""
    if not ip or ip.startswith("127.") or ip == "::1" or ip in OUR_EXITS:
        return False
    if ip.startswith(DC_PREFIXES):
        return True
    return _INTEL.get(ip, False)


def _is_blocked(user):
    return (user["status"] or "") == "DISABLED" or (user.get("description") or "").startswith(BLOCK_PREFIX)


def _collect(days):
    since = _iso(_now() - timedelta(days=days))
    users = {r["uuid"]: dict(r) for r in db.query("SELECT * FROM users")}

    signups = {}
    for r in db.query(
        "SELECT user_uuid, COUNT(*) AS n, COUNT(DISTINCT ip) AS ips, MIN(created_at) AS first, MAX(created_at) AS last"
        " FROM free_signups GROUP BY user_uuid"
    ):
        signups[r["user_uuid"]] = r
    ipsel = {}
    for r in db.query(
        "SELECT user_uuid, ip, COUNT(*) AS n, MIN(created_at) AS first, MAX(created_at) AS last,"
        " (SELECT COUNT(DISTINCT f2.user_uuid) FROM free_signups f2"
        "  WHERE f2.ip = f1.ip AND f2.ip != '127.0.0.1' AND f2.created_at >= ?) AS accounts"
        " FROM free_signups f1 WHERE ip != '' AND ip != '127.0.0.1' GROUP BY user_uuid, ip ORDER BY n DESC",
        (since,)
    ):
        ipsel.setdefault(r["user_uuid"], []).append(dict(r))
    devices = {}
    for r in db.query("SELECT user_uuid, COUNT(*) AS n FROM hwid_devices GROUP BY user_uuid"):
        devices[r["user_uuid"]] = r["n"]
    traffic = {}
    for r in db.query(
        "SELECT user_uuid, SUM(bytes) AS b FROM user_traffic_daily WHERE day >= ? GROUP BY user_uuid",
        (since[:10],),
    ):
        traffic[r["user_uuid"]] = r["b"] or 0
    sessions = {}
    for r in db.query(
        "SELECT user_uuid, COUNT(*) AS n, COUNT(DISTINCT ip) AS ips, SUM(bytes_up + bytes_down) AS b,"
        " SUM(CASE WHEN bytes_up + bytes_down < 1048576 THEN 1 ELSE 0 END) AS tiny"
        " FROM connections WHERE started_at >= ? GROUP BY user_uuid",
        (since,),
    ):
        sessions[r["user_uuid"]] = r
    sources = {}
    for r in db.query(
        "SELECT user_uuid, source, COUNT(*) AS n FROM free_signups WHERE created_at >= ?"
        " GROUP BY user_uuid, source",
        (since,),
    ):
        sources.setdefault(r["user_uuid"], {})[r["source"] or "—"] = r["n"]

    return users, signups, ipsel, devices, traffic, sessions, sources


def _score(u, sg, ips, dev, traffic, sess, src):
    reasons = []
    score = 0
    age_days = max(1.0, (_now() - datetime.strptime(u["created_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)).total_seconds() / 86400)

    ip_n = len(ips)
    per_day = ip_n / max(1.0, min(age_days, 30.0))
    if per_day >= 20:
        score += 35; reasons.append(("multi_ip", 35, f"{per_day:.0f} адресов в сутки"))
    elif per_day >= 8:
        score += 22; reasons.append(("multi_ip", 22, f"{per_day:.0f} адресов в сутки"))
    elif per_day >= 3:
        score += 10; reasons.append(("multi_ip", 10, f"{per_day:.1f} адресов в сутки"))

    dc = [x for x in ips if _is_dc(x["ip"])]
    if dc:
        share = len(dc) / max(1, ip_n)
        s = 25 if share >= 0.3 else 12
        score += s; reasons.append(("datacenter", s, f"{len(dc)} из {ip_n} адресов — хостинги"))

    limit = int(u.get("hwid_limit") or 0) or int(db.get_setting("free_hwid_limit") or 0) or 0
    dev_n = dev or 0
    if limit and dev_n > limit:
        s = min(20, 10 + 5 * (dev_n - limit))
        score += s; reasons.append(("devices", s, f"{dev_n} устройств при лимите {limit}"))

    gb_day = (traffic or 0) / 1024**3 / max(1.0, min(age_days, 30.0))
    if gb_day >= 40:
        score += 20; reasons.append(("heavy", 20, f"{gb_day:.0f} ГБ в сутки"))
    elif gb_day >= 15:
        score += 10; reasons.append(("heavy", 10, f"{gb_day:.0f} ГБ в сутки"))

    shared = [x for x in ips if (x.get("accounts") or 0) >= 5]
    if shared:
        top = max(shared, key=lambda x: x["accounts"])
        score += 15; reasons.append(("signup_flood", 15, f"{top['accounts']} аккаунтов с {top['ip']}"))

    if sess and sess["n"] >= 30 and sess["tiny"] / max(1, sess["n"]) > 0.7:
        score += 10; reasons.append(("probes", 10, f"{sess['tiny']} из {sess['n']} сессий без трафика"))

    if age_days < 2 and ip_n >= 5:
        score += 12; reasons.append(("fresh_bot", 12, f"{ip_n} адресов за {age_days*24:.0f} ч"))

    score = min(100, score)
    level, label = _level(score)
    return score, level, label, reasons


def _report(days):
    _ensure_schema()
    _load_intel()
    users, signups, ipsel, devices, traffic, sessions, sources = _collect(days)
    rows = []
    for uuid, u in users.items():
        if (u.get("description") or "").startswith("imported:"):
            continue
        ips = ipsel.get(uuid, [])
        score, level, label, reasons = _score(u, signups.get(uuid), ips, devices.get(uuid),
                                               traffic.get(uuid), sessions.get(uuid), sources.get(uuid))
        rows.append({
            "uuid": uuid,
            "username": u["username"],
            "status": u["status"],
            "blocked": _is_blocked(u),
            "created_at": u["created_at"],
            "last_online": u["online_at"],
            "score": score,
            "level": level,
            "level_label": label,
            "reasons": [{"key": k, "weight": w, "text": t, "title": RULES[k][0]} for k, w, t in reasons],
            "ips": len(ips),
            "ips_list": [{"ip": x["ip"], "n": x["n"], "dc": _is_dc(x["ip"]), "accounts": x["accounts"]} for x in ips[:12]],
            "devices": devices.get(uuid, 0),
            "traffic_bytes": traffic.get(uuid, 0),
            "sessions": (sessions.get(uuid) or {}).get("n", 0),
            "sources": sources.get(uuid, {}),
            "hwid_limit": int(u.get("hwid_limit") or 0) or int(db.get_setting("free_hwid_limit") or 0),
        })
    rows.sort(key=lambda r: (-r["score"], r["username"]))
    flagged = [r for r in rows if r["score"] >= 15]
    actions = [_action_row(r) for r in db.query("SELECT * FROM abuse_actions ORDER BY id DESC LIMIT 40")]
    return {
        "generated_at": _iso(_now()),
        "window_days": days,
        "rules": [{"key": k, "title": v[0], "about": v[1]} for k, v in RULES.items()],
        "summary": {
            "checked": len(rows),
            "flagged": len(flagged),
            "critical": sum(1 for r in rows if r["level"] == "critical"),
            "high": sum(1 for r in rows if r["level"] == "high"),
            "blocked": sum(1 for r in rows if r["blocked"]),
            "actions": len(actions),
        },
        "rows": rows,
        "actions": actions,
    }


@router.get("/abuse/report", dependencies=[Depends(require_admin)])
def report(days: int = 7):
    days = max(1, min(90, days))
    return {"response": _report(days)}


@router.get("/abuse/user/{uuid}", dependencies=[Depends(require_admin)])
def user_card(uuid: str, days: int = 30):
    _load_intel()
    users = {r["uuid"]: dict(r) for r in db.query("SELECT * FROM users WHERE uuid=?", (uuid,))}
    u = users.get(uuid)
    if not u:
        raise HTTPException(404, "user not found")
    ips = [dict(r) for r in db.query(
        "SELECT ip, COUNT(*) AS n, MIN(created_at) AS first, MAX(created_at) AS last,"
        " (SELECT COUNT(DISTINCT f2.user_uuid) FROM free_signups f2 WHERE f2.ip = f1.ip AND f2.ip != '127.0.0.1') AS accounts"
        " FROM free_signups f1 WHERE user_uuid=? AND ip != '' GROUP BY ip ORDER BY n DESC", (uuid,))]
    for x in ips:
        x["dc"] = _is_dc(x["ip"])
    devices = [dict(r) for r in db.query(
        "SELECT hwid, platform, model, created_at FROM hwid_devices WHERE user_uuid=? ORDER BY created_at", (uuid,))]
    days_list = [dict(r) for r in db.query(
        "SELECT day, bytes FROM user_traffic_daily WHERE user_uuid=? ORDER BY day DESC LIMIT 14", (uuid,))]
    days_list.reverse()
    sess = [dict(r) for r in db.query(
        "SELECT ip, node_name, started_at, ended_at, bytes_up, bytes_down FROM connections"
        " WHERE user_uuid=? ORDER BY id DESC LIMIT 20", (uuid,))]
    actions = [_action_row(r) for r in db.query(
        "SELECT * FROM abuse_actions WHERE user_uuid=? OR username=? ORDER BY id DESC LIMIT 20", (uuid, u["username"]))]
    signups = [dict(r) for r in db.query(
        "SELECT ip, source, created_at FROM free_signups WHERE user_uuid=? ORDER BY created_at DESC LIMIT 30", (uuid,))]
    return {"response": {"user": {k: u[k] for k in ("uuid", "username", "status", "created_at", "online_at",
                                                    "description", "hwid_limit", "used_bytes", "lifetime_used_bytes")},
                         "blocked": _is_blocked(u), "ips": ips, "devices": devices,
                         "traffic_daily": days_list, "sessions": sess, "actions": actions, "signups": signups}}


class ActionIn(BaseModel):
    uuid: str
    action: str
    reason: str = ""


@router.post("/abuse/action", dependencies=[Depends(require_admin)])
def act(body: ActionIn, who: str = Depends(require_admin)):
    _ensure_schema()
    u = db.query_one("SELECT * FROM users WHERE uuid=?", (body.uuid,))
    if not u:
        raise HTTPException(404, "user not found")
    reason = (body.reason or "").strip()[:300]
    action = body.action
    desc = u.get("description") or ""
    if action == "block":
        if not reason:
            raise HTTPException(400, "нужна причина")
        db.execute("UPDATE users SET status='DISABLED', description=? WHERE uuid=?",
                   ((BLOCK_PREFIX + " " + reason)[:400], body.uuid))
    elif action == "unblock":
        clean = desc.split(BLOCK_PREFIX, 1)[0].strip() if BLOCK_PREFIX in desc else ""
        db.execute("UPDATE users SET status='ACTIVE', description=? WHERE uuid=?",
                   (clean or None, body.uuid))
    elif action == "limit":
        db.execute("UPDATE users SET hwid_limit=1 WHERE uuid=?", (body.uuid,))
    elif action == "note":
        pass
    else:
        raise HTTPException(400, "неизвестное действие")
    db.execute("INSERT INTO abuse_actions(user_uuid, username, action, reason, actor, ts)"
               " VALUES(?,?,?,?,?,?)", (body.uuid, u["username"], action, reason, who, _iso(_now())))
    return {"response": {"ok": True, "action": action}}


@router.get("/abuse/export.csv", dependencies=[Depends(require_admin)])
def export(days: int = 7):
    data = _report(max(1, min(90, days)))
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["логин", "риск", "уровень", "статус", "адресов", "устройств", "трафик ГБ",
                "сессий", "создан", "почему"])
    for r in data["rows"]:
        w.writerow([r["username"], r["score"], r["level_label"], r["status"], r["ips"], r["devices"],
                    round(r["traffic_bytes"] / 1024**3, 1), r["sessions"], r["created_at"],
                    "; ".join(x["text"] for x in r["reasons"])])
    return PlainTextResponse("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="abuse.csv"'})