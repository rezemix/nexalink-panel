import base64
import html
import json
from urllib.parse import quote

import yaml
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

import core
import happ
import db
import protocols
import subpage
from config import (APP_DOWNLOAD_URL, APP_NAME, APP_PACKAGE, APP_SCHEME,
                    SUB_ALIAS_HOSTS, SUB_PUBLIC_URL, SUB_SUPPORT_URL)

router = APIRouter()

FORMATS = ("base64", "plain", "singbox", "clash", "json")


def flag(country: str) -> str:
    c = (country or "").upper()
    if len(c) != 2 or not c.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(ch) - ord("A")) for ch in c) + " "


def _entries(user: dict):
    """(protocol, inbound, node, name) для всех включённых нод и инбаундов."""
    out = []
    for node in db.query("SELECT * FROM nodes WHERE disabled=0 ORDER BY sort, created_at"):
        inbounds = core.load_inbounds(node["uuid"])
        for ib in inbounds:
            proto = protocols.PROTOCOLS.get(ib["protocol"])
            # hidden — инбаунд работает (например, как мост для цепочки нод), но клиентам не выдаётся
            if not proto or ib["settings"].get("hidden"):
                continue
            # вход с цепочкой, у которого выход недоступен, клиентам не выдаём:
            # иначе человек получит сервер, чей трафик уйдёт не в ту страну
            exit_ref = ib["settings"].get("exit_node") or ""
            if exit_ref:
                exit_target = core.find_node(exit_ref)
                if not exit_target or exit_target["disabled"]:
                    continue
            # allowed_users — инбаунд выдаётся только этим пользователям (тест, платный трафик)
            allowed = ib["settings"].get("allowed_users") or []
            if allowed and user["username"] not in allowed:
                continue
            name = ib["remark"] or f"{flag(node['country'])}{node['name']}"
            if not ib["remark"] and len(inbounds) > 1:
                name += f" · {proto.title}"
            out.append((proto, ib, node, name))
    return out


def _stub_entries(reason: str):
    """Неактивная подписка: одна нерабочая «нода», в имени которой написана причина."""
    proto = protocols.get("vless_reality")
    ib = {"port": 1, "settings": {"sni": "example.com", "fingerprint": "chrome", "flow": "xtls-rprx-vision",
                                  "public_key": "A" * 43, "short_id": "00"}}
    node = {"address": "0.0.0.0", "country": ""}
    return [(proto, ib, node, reason)]


def _detect_format(request: Request, fmt: str | None) -> str:
    fmt = fmt or request.query_params.get("format")
    if fmt:
        if fmt not in FORMATS:
            raise HTTPException(400, f"format: {', '.join(FORMATS)}")
        return fmt
    ua = request.headers.get("user-agent", "").lower()
    # Hiddify пишет в UA «like ClashMeta v2ray sing-box», но лучше всего разбирает обычные ссылки
    if ua.startswith(("hiddify", "happ", "v2rayng", "v2raytun", "streisand", "nekobox", "v2box")):
        return "base64"
    if any(k in ua for k in ("sing-box", "sfa/", "sfi/", "sfm/", "sft/")):
        return "singbox"
    if any(k in ua for k in ("clash", "mihomo", "stash")):
        return "clash"
    if ua.startswith("mozilla") and "text/html" in request.headers.get("accept", ""):
        return "html"
    return "base64"


def _check_hwid(user: dict, request: Request) -> str | None:
    """Регистрирует устройство. Возвращает причину отказа или None."""
    limit = user["hwid_limit"]
    hwid = request.headers.get("x-hwid", "").strip()[:128]
    if not hwid:
        return "⛔ Обновите приложение (нет HWID)" if core.panel_settings()["hwid_strict"] == "true" else None
    # устройство записываем ВСЕГДА, даже без лимита — иначе в панели не видно,
    # с каких телефонов заходят. Лимит (если задан) проверяем после записи.
    known = db.query_one("SELECT 1 FROM hwid_devices WHERE user_uuid=? AND hwid=?", (user["uuid"], hwid))
    if not known:
        h = request.headers
        db.execute("INSERT OR IGNORE INTO hwid_devices(user_uuid, hwid, platform, os_version, model, user_agent, created_at) "
                   "VALUES(?,?,?,?,?,?,?)",
                   (user["uuid"], hwid, h.get("x-device-os"), h.get("x-ver-os"), h.get("x-device-model"),
                    h.get("user-agent", "")[:256], core.iso(core.now())))
    if not limit:
        return None
    allowed = [r["hwid"] for r in db.query(
        "SELECT hwid FROM hwid_devices WHERE user_uuid=? ORDER BY created_at, rowid LIMIT ?", (user["uuid"], int(limit)))]
    if hwid not in allowed:
        return f"⛔ Лимит устройств: {limit}. Уберите лишнее устройство или напишите в чат"
    return None


def _headers(user: dict) -> dict:
    st = core.panel_settings()
    title = st["sub_title"] or "VPN"
    expire = int(core.parse_dt(user["expire_at"]).timestamp())
    hdr = {
        "subscription-userinfo": f"upload=0; download={user['used_bytes']}; "
                                 f"total={user['traffic_limit_bytes']}; expire={expire}",
        "profile-title": "base64:" + base64.b64encode(title.encode()).decode(),
        "profile-update-interval": str(st["sub_update_hours"] or 1),
        "profile-web-page-url": f"{SUB_PUBLIC_URL}/{user['short_uuid']}",
        "content-disposition": f"attachment; filename*=UTF-8''{quote(title)}",
    }
    if st["sub_support_url"]:
        hdr["support-url"] = st["sub_support_url"]
    return hdr


def _happ_auth_headers(request: Request) -> dict:
    """Happ поднимает на устройстве локальные SOCKS/HTTP-прокси без пароля: любое
    приложение на телефоне может через них узнать, что включён VPN, и какой у человека
    внешний IP. Заголовки — стандарт Happ (`auto` = сгенерировать логин/пароль самому).
    Другим клиентам их не отдаём: заголовки специфичны для Happ."""
    if not request.headers.get("user-agent", "").lower().startswith("happ"):
        return {}
    return {"socks-auth-mode": "auto", "http-auth-mode": "auto"}


def _happ_routing(request: Request) -> str | None:
    """Профиль маршрутизации — только для Happ (другие клиенты могут неверно понять заголовок).
    На iOS — облегчённый список рекламы: у VPN-расширения iOS жёсткий лимит памяти."""
    st = core.panel_settings()
    ua = request.headers.get("user-agent", "").lower()
    if st.get("happ_routing") != "true" or not ua.startswith("happ") or not happ.ready():
        return None
    dev = (request.headers.get("x-device-os", "") + " " + ua).lower()
    lite = any(k in dev for k in ("ios", "iphone", "ipad"))
    # В профиле Happ рекламу не блокируем: она уже режется на сервере по нашему списку
    # с белым списком крупных сервисов. Дублировать блокировку на устройстве опасно:
    # в geosite:category-ads попадаются целые домены вроде youtube.com, и тогда у
    # человека перестаёт открываться YouTube, хотя сервер тут ни при чём.
    ads = "none"
    return happ.profile(lite=lite, ads=ads)


def _singbox_config(outbounds: list[dict]) -> dict:
    tags = [o["tag"] for o in outbounds]
    return {
        "log": {"level": "warn"},
        "dns": {
            "servers": [{"tag": "remote", "address": "tls://1.1.1.1", "detour": "proxy"},
                        {"tag": "local", "address": "local", "detour": "direct"}],
            "rules": [{"outbound": "any", "server": "local"}],
            "final": "remote",
        },
        "inbounds": [{"type": "tun", "tag": "tun-in", "address": ["172.19.0.1/30", "fdfe:dcba:9876::1/126"],
                      "auto_route": True, "strict_route": True, "stack": "mixed"},
                     {"type": "mixed", "tag": "mixed-in", "listen": "127.0.0.1", "listen_port": 2080}],
        "outbounds": [{"type": "selector", "tag": "proxy", "outbounds": ["auto"] + tags, "default": "auto"},
                      {"type": "urltest", "tag": "auto", "outbounds": tags,
                       "url": "https://www.gstatic.com/generate_204", "interval": "5m"},
                      *outbounds,
                      {"type": "direct", "tag": "direct"}],
        "route": {
            "rules": [{"action": "sniff"},
                      {"protocol": "dns", "action": "hijack-dns"},
                      {"ip_is_private": True, "outbound": "direct"}],
            "final": "proxy",
            "auto_detect_interface": True,
        },
    }


def _clash_config(proxies: list[dict]) -> dict:
    names = [p["name"] for p in proxies]
    return {
        "mixed-port": 7890, "allow-lan": False, "mode": "rule", "log-level": "warning",
        "proxies": proxies,
        "proxy-groups": [
            {"name": "PROXY", "type": "select", "proxies": ["AUTO"] + names},
            {"name": "AUTO", "type": "url-test", "proxies": names,
             "url": "https://www.gstatic.com/generate_204", "interval": 300},
        ],
        "rules": ["GEOIP,private,DIRECT,no-resolve", "MATCH,PROXY"],
    }


def _user_info(user: dict) -> dict:
    return {"username": user["username"], "status": user["status"], "expireAt": user["expire_at"],
            "usedTrafficBytes": user["used_bytes"], "trafficLimitBytes": user["traffic_limit_bytes"],
            "hwidDeviceLimit": user["hwid_limit"], "subscriptionUrl": f"{SUB_PUBLIC_URL}/{user['short_uuid']}"}


def _public_base(request: Request) -> str:
    """База ссылки подписки: основной домен либо тот резервный хост, по которому пришли."""
    # x-original-host ставит nginx: Caddy на панели перезаписывает X-Forwarded-Host
    host = (request.headers.get("x-original-host")
            or request.headers.get("x-forwarded-host")
            or request.headers.get("host") or "").split(":")[0].lower()
    if host and host in SUB_ALIAS_HOSTS:
        return f"https://{host}"
    return SUB_PUBLIC_URL


def _html_page(user: dict, servers: list[dict], base: str | None = None) -> str:
    """Страница для браузера: оформление и QR живут в subpage.py."""
    brand = core.panel_settings()["sub_title"] or "VPN"
    sub = f"{base or SUB_PUBLIC_URL}/{user['short_uuid']}"
    # Своё приложение импортирует подписку и само входит в аккаунт. На Android —
    # intent:// с переходом на скачивание APK, если приложение не установлено.
    app_link = f"{APP_SCHEME}://install-sub?url={quote(sub, safe='')}"
    app_intent = (f"intent://install-sub?url={quote(sub, safe='')}#Intent;scheme={APP_SCHEME};"
                  f"package={APP_PACKAGE};S.browser_fallback_url={quote(APP_DOWNLOAD_URL, safe='')};end")
    return subpage.render(
        user, servers,
        brand=brand, sub_url=sub, status=core.computed_status(user),
        app_link=app_link, app_intent=app_intent, app_name=APP_NAME,
        download_url=APP_DOWNLOAD_URL, support_url=SUB_SUPPORT_URL,
    )


@router.get("/sub/{short_uuid}/qr.svg", include_in_schema=False)
def subscription_qr(short_uuid: str):
    """QR со ссылкой подписки. Рисуется на панели, чтобы страница не зависела от CDN."""
    if not db.query_one("SELECT 1 FROM users WHERE short_uuid=?", (short_uuid,)):
        raise HTTPException(404, "Not found")
    svg = subpage.qr_svg(f"{SUB_PUBLIC_URL}/{short_uuid}")
    if not svg:
        raise HTTPException(404, "QR unavailable")
    return Response(svg, media_type="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=3600"})


@router.get("/sub/{short_uuid}")
@router.get("/sub/{short_uuid}/{fmt}")
def subscription(short_uuid: str, request: Request, fmt: str | None = None):
    user = db.query_one("SELECT * FROM users WHERE short_uuid=?", (short_uuid,))
    if not user:
        raise HTTPException(404, "Not found")
    fmt = _detect_format(request, fmt)

    status = core.computed_status(user)
    reason = None
    if status != "ACTIVE":
        reason = {"EXPIRED": "⛔ Подписка истекла", "LIMITED": "⛔ Трафик закончился",
                  "DISABLED": "⛔ Подписка отключена"}[status]
    elif fmt != "html":
        reason = _check_hwid(user, request)
    db.execute("UPDATE users SET sub_updated_at=? WHERE uuid=?", (core.iso(core.now()), user["uuid"]))
    # статистика: кто и сколько раз за день обновлял подписку (открывал приложение)
    db.execute("INSERT INTO sub_fetch_daily(day, user_uuid, n) VALUES(?,?,1) "
               "ON CONFLICT(day, user_uuid) DO UPDATE SET n=n+1", (core.now().strftime("%Y-%m-%d"), user["uuid"]))

    entries = _stub_entries(reason) if reason else _entries(user)
    headers = _headers(user)
    routing = _happ_routing(request) if not reason else None
    if routing:
        headers["routing"] = routing
    headers.update(_happ_auth_headers(request))

    if fmt == "html":
        servers = [{"name": name, "proto": p.title} for p, ib, n, name in entries] if not reason else []
        return HTMLResponse(_html_page(user, servers, _public_base(request)))

    if fmt == "json":
        servers = []
        for p, ib, n, name in entries:
            servers.append({"name": name, "country": n.get("country", ""), "protocol": p.id,
                            "address": n["address"], "port": ib["port"],
                            "link": p.link(ib, n, user, name),
                            "singbox": p.singbox(ib, n, user, name),
                            "clash": p.clash(ib, n, user, name)})
        return JSONResponse({"user": _user_info(user), "active": reason is None, "message": reason,
                             "servers": servers}, headers=headers)

    if fmt == "singbox":
        outbounds = [o for p, ib, n, name in entries if (o := p.singbox(ib, n, user, name))]
        return JSONResponse(_singbox_config(outbounds), headers=headers)

    if fmt == "clash":
        proxies = [c for p, ib, n, name in entries if (c := p.clash(ib, n, user, name))]
        text = yaml.safe_dump(_clash_config(proxies), allow_unicode=True, sort_keys=False)
        return Response(text, media_type="text/yaml; charset=utf-8", headers=headers)

    links = "\n".join(l for p, ib, n, name in entries if (l := p.link(ib, n, user, name)))
    if fmt == "plain":
        return PlainTextResponse(links, headers=headers)
    return PlainTextResponse(base64.b64encode(links.encode()).decode(), headers=headers)
