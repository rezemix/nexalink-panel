"""
Профиль маршрутизации для Happ (заголовок `routing` в ответе подписки).

Как в нашем Android-приложении: реклама и трекеры блокируются на устройстве, российские
сайты и IP идут напрямую, всё остальное — через VPN. Happ скачивает geo-файлы по ссылкам
из профиля, поэтому собираем компактные файлы только с нужными тегами вместо полных
geosite.dat/geoip.dat (десятки мегабайт):

  happ-geosite-full.dat  российские сайты (CATEGORY-RU, VK, YANDEX, MAILRU), PRIVATE,
                         CATEGORY-ADS и ADS (наш расширенный список, ~190 тыс. доменов)
  happ-geosite-lite.dat  то же без ADS — для iOS, где у VPN-расширения жёсткий лимит памяти
  (CATEGORY-ADS-ALL не берём: в нашем geosite.dat он весит 4+ МБ, а ADS его перекрывает)
  happ-geoip.dat         RU, PRIVATE

Источник — geo-файлы xray на этом сервере (панель стоит и на ноде) и nexalink-ads.dat.
"""
import base64
import json
import os
import time

from config import DATA_DIR, SUB_PUBLIC_URL

SRC_GEOSITE = os.getenv("HAPP_SRC_GEOSITE", "/usr/local/share/xray/geosite.dat")
SRC_GEOIP = os.getenv("HAPP_SRC_GEOIP", "/usr/local/share/xray/geoip.dat")
FILES = {
    "geosite-full": f"{DATA_DIR}/happ-geosite-full.dat",
    "geosite-lite": f"{DATA_DIR}/happ-geosite-lite.dat",
    "geoip": f"{DATA_DIR}/happ-geoip.dat",
}
DIRECT_TAGS = ("CATEGORY-RU", "VK", "YANDEX", "MAILRU", "PRIVATE")
SITE_TAGS = DIRECT_TAGS + ("CATEGORY-ADS",)
IP_TAGS = ("RU", "PRIVATE")
PROFILE_NAME = "NEXALINK"
# ссылки на файлы — через публичный адрес подписок (/api/public проксируется так же, как /sub)
PUBLIC_BASE = SUB_PUBLIC_URL[:-4] if SUB_PUBLIC_URL.endswith("/sub") else SUB_PUBLIC_URL


def _varint(data: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        b = data[i]
        i += 1
        r |= (b & 0x7F) << s
        s += 7
        if not b & 0x80:
            return r, i


def _entries(data: bytes):
    """Записи верхнего уровня GeoSiteList/GeoIPList: (тег, сырые байты поля entry)."""
    i = 0
    while i < len(data):
        start = i
        key, i = _varint(data, i)
        if key & 7 != 2:
            raise ValueError("unexpected wire type")
        n, i = _varint(data, i)
        body = data[i:i + n]
        i += n
        # первое поле записи — country_code (field 1, string)
        k, j = _varint(body, 0)
        tag = ""
        if k == (1 << 3 | 2):
            ln, j = _varint(body, j)
            tag = body[j:j + ln].decode("utf-8", "replace")
        yield tag.upper(), data[start:i]


def _pick(path: str, tags) -> tuple[bytes, list[str]]:
    data = open(path, "rb").read()
    out, found = bytearray(), []
    for tag, raw in _entries(data):
        if tag in tags:
            out += raw
            found.append(tag)
    return bytes(out), found


def build(ads_path: str) -> dict:
    """Собирает три файла. Возвращает размеры; ошибки — исключением (старые файлы остаются)."""
    sites, found = _pick(SRC_GEOSITE, SITE_TAGS)
    missing = set(SITE_TAGS) - set(found)
    if missing:
        raise ValueError(f"в {SRC_GEOSITE} нет тегов {sorted(missing)}")
    ads = open(ads_path, "rb").read() if os.path.exists(ads_path) else b""
    ips, found_ip = _pick(SRC_GEOIP, IP_TAGS)
    if set(IP_TAGS) - set(found_ip):
        raise ValueError(f"в {SRC_GEOIP} нет {sorted(set(IP_TAGS) - set(found_ip))}")
    out = {"geosite-full": sites + ads, "geosite-lite": sites, "geoip": ips}
    for name, content in out.items():
        tmp = FILES[name] + ".tmp"
        with open(tmp, "wb") as f:
            f.write(content)
        os.replace(tmp, FILES[name])
    return {name: len(content) for name, content in out.items()}


def ready() -> bool:
    return all(os.path.exists(p) for p in FILES.values())


def profile(lite: bool, ads: str) -> str:
    """Значение заголовка routing: happ://routing/add/<base64 JSON>.
    add, а не onadd: не перебиваем профиль, который пользователь выбрал сам; на новой установке
    это первый профиль, и Happ включит его после загрузки geo-файлов.
    ads: "none" — не блокировать, "std" — category-ads-all, "full" — плюс наш расширенный список."""
    block = {"none": [], "std": ["geosite:category-ads"], "full": ["geosite:category-ads", "geosite:ads"]}[ads]
    if lite and ads == "full":
        block = block[:1]  # в lite-файле нет тега ADS
    stamp = max(os.path.getmtime(p) for p in FILES.values()) if ready() else time.time()
    prof = {
        "Name": PROFILE_NAME,
        "GlobalProxy": "true",
        "UseChunkFiles": "true",
        "RemoteDns": "1.1.1.1",
        "DomesticDns": "77.88.8.8",
        # DoH по IP: имя DoH-сервера не нужно сначала резолвить
        "RemoteDNSType": "DoH",
        "RemoteDNSDomain": "https://1.1.1.1/dns-query",
        "RemoteDNSIP": "1.1.1.1",
        "DomesticDNSType": "DoH",
        "DomesticDNSDomain": "https://77.88.8.8/dns-query",
        "DomesticDNSIP": "77.88.8.8",
        "Geoipurl": f"{PUBLIC_BASE}/api/public/happ/geoip.dat",
        "Geositeurl": f"{PUBLIC_BASE}/api/public/happ/geosite-{'lite' if lite else 'full'}.dat",
        "LastUpdated": str(int(stamp)),
        "DnsHosts": {},
        "RouteOrder": "block-proxy-direct",
        "DirectSites": ["geosite:" + t.lower() for t in DIRECT_TAGS],
        "DirectIp": ["geoip:ru", "geoip:private"],
        "ProxySites": [],
        "ProxyIp": [],
        "BlockSites": block,
        "BlockIp": [],
        "DomainStrategy": "IPIfNonMatch",
        "FakeDNS": "false",
    }
    raw = json.dumps(prof, ensure_ascii=False, separators=(",", ":")).encode()
    return "happ://routing/add/" + base64.b64encode(raw).decode()
