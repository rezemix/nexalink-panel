"""Страница подписки для браузера: разметка, стили, QR.

Отдельный модуль, чтобы subscription.py занимался только выдачей подписки.
Внешних ресурсов нет: шрифты системные, эмблема — data URI, QR рисует панель
(если установлен segno), иначе подключается CDN-скрипт.
"""
import html
import json
from urllib.parse import quote

from brand import LOGO_DATA_URI

MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля",
          "августа", "сентября", "октября", "ноября", "декабря")

STATUS = {
    "ACTIVE": ("ok", "Активна"),
    "EXPIRED": ("bad", "Истекла"),
    "LIMITED": ("bad", "Трафик исчерпан"),
    "DISABLED": ("bad", "Отключена"),
}

TEMPLATE = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#f4f6f9" media="(prefers-color-scheme:light)">
<meta name="theme-color" content="#070a10" media="(prefers-color-scheme:dark)">
<meta name="robots" content="noindex,nofollow">
<title>@@BRAND@@ — подписка</title>
<style>
:root {
  --bg:#f4f6f9; --card:#fff; --line:#e6e9f0; --fg:#0e1a2b; --muted:#6a778c;
  --cta:#15243d; --cta-fg:#fff; --acc:#e2402f; --ok:#12a150; --warn:#d99a06;
  --soft:rgba(20,35,60,.055);
  --shadow:0 1px 2px rgba(14,26,43,.04), 0 22px 44px -28px rgba(14,26,43,.45);
}
@media (prefers-color-scheme:dark) {
  :root {
    --bg:#070a10; --card:#101620; --line:#1c2534; --fg:#e9eef7; --muted:#8e9cb2;
    --cta:#f2f6fc; --cta-fg:#0e1a2b; --acc:#ff5a45; --ok:#37cf7c; --warn:#f0b73c;
    --soft:rgba(255,255,255,.055);
    --shadow:0 1px 2px rgba(0,0,0,.5), 0 26px 50px -30px rgba(0,0,0,.9);
  }
}
*,*::before,*::after { box-sizing:border-box }
html { -webkit-text-size-adjust:100% }
body {
  margin:0; min-height:100dvh; background:var(--bg); color:var(--fg);
  font:16px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,"Helvetica Neue",Arial,sans-serif;
  -webkit-font-smoothing:antialiased; text-rendering:optimizeLegibility;
}
.glow {
  position:fixed; inset:-260px 0 auto; height:620px; pointer-events:none; z-index:0;
  background:radial-gradient(52% 52% at 50% 46%, rgba(226,64,47,.17), transparent 72%);
}
@media (prefers-color-scheme:dark) {
  .glow { background:radial-gradient(52% 52% at 50% 46%, rgba(255,90,69,.15), transparent 72%) }
}
.wrap { position:relative; z-index:1; max-width:560px; margin:0 auto; padding:24px 18px 44px }

.head { display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:20px }
.brand { display:flex; align-items:center; gap:10px; font-weight:700; font-size:15px; letter-spacing:.02em }
.brand img { width:34px; height:34px; display:block; border-radius:9px }
.chip {
  display:inline-flex; align-items:center; gap:7px; padding:7px 12px; border-radius:999px;
  font-size:13px; font-weight:600; color:var(--muted); background:var(--card); border:1px solid var(--line);
  white-space:nowrap;
}
.chip i { width:7px; height:7px; border-radius:50%; background:var(--ok); box-shadow:0 0 0 4px rgba(18,161,80,.16) }
.chip.bad i { background:var(--acc); box-shadow:0 0 0 4px rgba(226,64,47,.16) }

.card {
  background:var(--card); border:1px solid var(--line); border-radius:22px; padding:20px;
  margin-bottom:14px; box-shadow:var(--shadow);
}
h1 { margin:0; font-size:21px; line-height:1.25; letter-spacing:-.015em; font-weight:680 }
.lead { margin:4px 0 0; color:var(--muted); font-size:13.5px }

.stats { display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-top:18px }
.stat { background:var(--soft); border-radius:14px; padding:12px 14px }
.stat .k { display:block; font-size:11.5px; letter-spacing:.07em; text-transform:uppercase; color:var(--muted) }
.stat .v { display:block; margin-top:3px; font-size:18px; font-weight:660; letter-spacing:-.01em; font-variant-numeric:tabular-nums }
.stat .v small { font-size:13px; font-weight:500; color:var(--muted); letter-spacing:0 }
.bar { height:6px; margin:14px 2px 0; border-radius:999px; background:var(--soft); overflow:hidden }
.bar > span { display:block; height:100%; border-radius:inherit; background:linear-gradient(90deg,var(--ok),#6fd79b) }
.bar.warn > span { background:linear-gradient(90deg,var(--warn),#ffd27a) }
.bar.hot > span { background:linear-gradient(90deg,var(--acc),#ff8f7b) }

.cta {
  display:flex; align-items:center; justify-content:center; gap:9px; height:54px; margin-top:18px;
  border-radius:16px; background:var(--cta); color:var(--cta-fg); text-decoration:none;
  font-weight:650; font-size:16px; transition:transform .12s ease, filter .15s ease;
}
.cta:active { transform:scale(.985) }
.cta svg { width:17px; height:17px; opacity:.9 }
@media (hover:hover) { .cta:hover { filter:brightness(1.07) } }
.hint { margin:10px 0 0; text-align:center; color:var(--muted); font-size:13px }
.dl { display:block; margin-top:8px; text-align:center; color:var(--muted); font-size:13px;
      text-decoration:underline; text-underline-offset:3px; text-decoration-color:var(--line) }
.dl:hover { color:var(--fg) }

.note { margin-top:18px; padding:14px 16px; border-radius:14px; background:rgba(226,64,47,.09);
        border:1px solid rgba(226,64,47,.22); font-size:14px; line-height:1.45 }
.note b { display:block; margin-bottom:2px }

.sec-h { display:flex; align-items:baseline; justify-content:space-between; gap:10px; margin-bottom:12px }
.sec-h h2 { margin:0; font-size:15px; font-weight:660; letter-spacing:-.01em }
.sec-h span { font-size:12px; color:var(--muted) }

.apps { display:grid; grid-template-columns:1fr 1fr; gap:8px }
.app {
  display:flex; align-items:center; gap:10px; padding:10px 12px; border-radius:13px;
  border:1px solid var(--line); color:var(--fg); text-decoration:none; font-size:14px; font-weight:550;
  transition:background .15s ease, border-color .15s ease;
}
.app:hover { background:var(--soft); border-color:transparent }
.app .ic {
  flex:none; width:24px; height:24px; border-radius:7px; display:grid; place-items:center;
  color:#fff; font-size:11px; font-weight:700; letter-spacing:.02em;
}

.linkbox {
  display:flex; align-items:center; gap:8px; padding:6px 6px 6px 13px; border-radius:13px;
  border:1px solid var(--line); background:var(--soft);
}
.linkbox code {
  flex:1; min-width:0; font:12.5px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  color:var(--fg); opacity:.85; word-break:break-all;
}
.copy {
  flex:none; display:inline-flex; align-items:center; justify-content:center; height:36px; padding:0 13px;
  border:0; border-radius:9px; background:var(--cta); color:var(--cta-fg);
  font:600 13px/1 inherit; cursor:pointer; transition:background .15s ease, color .15s ease;
}
.copy.ok { background:var(--ok); color:#fff }

.qr { display:flex; align-items:center; gap:14px; margin-top:14px }
.qrbox { flex:none; width:148px; height:148px; padding:8px; border-radius:14px; background:#fff;
         border:1px solid var(--line) }
.qrbox img, .qrbox svg, .qrbox > div, .qrbox canvas { width:100%; height:100%; display:block }
.qr p { margin:0; font-size:13px; color:var(--muted) }

.srv { display:flex; align-items:center; gap:10px; padding:11px 2px; border-top:1px solid var(--line) }
.srv:first-child { border-top:0; padding-top:4px }
.srv:last-child { padding-bottom:4px }
.srv .nm { flex:1; min-width:0; font-size:14.5px; font-weight:550; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.srv .bd { flex:none; font-size:10.5px; letter-spacing:.05em; text-transform:uppercase; color:var(--muted);
           border:1px solid var(--line); border-radius:6px; padding:2px 6px }

.foot { margin-top:20px; text-align:center; font-size:12.5px; color:var(--muted) }
.foot a { color:inherit; text-decoration:underline; text-underline-offset:3px; text-decoration-color:var(--line) }
.foot p { margin:6px 0 0 }

@media (max-width:380px) {
  .stats { grid-template-columns:1fr }
  .apps { grid-template-columns:1fr }
  .qr { flex-direction:column; align-items:flex-start }
}
@media (prefers-reduced-motion:reduce) {
  * { transition:none !important }
}
</style>
</head>
<body>
<div class="glow" aria-hidden="true"></div>
<main class="wrap">
  <header class="head">
    <div class="brand"><img src="@@LOGO@@" alt="" width="34" height="34"><span>@@BRAND@@</span></div>
    @@CHIP@@
  </header>

  <section class="card">
    <h1>@@HEADING@@</h1>
    <p class="lead">@@LEAD@@</p>
    <div class="stats">@@STATS@@</div>
    @@BAR@@
    @@ACTION@@
  </section>

  @@APPS@@
  @@SERVERS@@

  <section class="card">
    <div class="sec-h"><h2>Ссылка подписки</h2><span>для другого устройства</span></div>
    <div class="linkbox">
      <code id="sub-url">@@SUB_URL@@</code>
      <button class="copy" id="copy" type="button" aria-label="Скопировать ссылку подписки"><span>Копировать</span></button>
    </div>
    @@QR_BLOCK@@
  </section>

  <footer class="foot">
    @@SUPPORT@@
    <p>@@BRAND@@ · доступ без регистрации и рекламы</p>
  </footer>
</main>
<script>
(function () {
  var btn = document.getElementById('copy'), code = document.getElementById('sub-url');
  function done() {
    btn.classList.add('ok');
    btn.firstElementChild.textContent = 'Скопировано';
    setTimeout(function () { btn.classList.remove('ok'); btn.firstElementChild.textContent = 'Копировать'; }, 1800);
  }
  function legacy(text) {
    var ta = document.createElement('textarea');
    ta.value = text; ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;top:-1000px;opacity:0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); done(); } catch (e) {}
    document.body.removeChild(ta);
  }
  if (btn && code) btn.addEventListener('click', function () {
    var text = code.textContent.trim();
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, function () { legacy(text); });
    else legacy(text);
  });
  var open = document.getElementById('open-app');
  if (open && /android/i.test(navigator.userAgent)) open.href = @@APP_INTENT@@;
})();
</script>
@@QR_FALLBACK@@
</body>
</html>
"""


def human_bytes(value: int) -> str:
    gb = value / 1024 ** 3
    if gb >= 10:
        return f"{gb:.0f} ГБ"
    if gb >= 1:
        return f"{gb:.2f} ГБ".replace(".", ",")
    mb = value / 1024 ** 2
    if mb >= 10:
        return f"{mb:.0f} МБ"
    return f"{mb:.1f} МБ".replace(".", ",") if mb >= 0.05 else "0 МБ"


PROTO_SHORT = {"WebSocket": "WS", "Reality": "Reality", "XHTTP": "XHTTP"}


def short_proto(title: str) -> str:
    """«VLESS + WebSocket + TLS» → «VLESS · WS · TLS» — чтобы бейдж не растягивался."""
    parts = [PROTO_SHORT.get(p.strip(), p.strip()) for p in title.split("+")]
    return " · ".join(p for p in parts if p)


def human_date(iso: str) -> str:
    try:
        year, month, day = iso[:10].split("-")
        return f"{int(day)} {MONTHS[int(month) - 1]} {year}"
    except (ValueError, IndexError):
        return iso[:10]


def _stat(key: str, value: str, tail: str = "") -> str:
    small = f" <small>{html.escape(tail)}</small>" if tail else ""
    return f'<div class="stat"><span class="k">{key}</span><span class="v">{value}{small}</span></div>'


def _bar(used: int, limit: int) -> str:
    if not limit:
        return ""
    pct = max(0, min(100, round(used / limit * 100)))
    cls = " hot" if pct >= 90 else " warn" if pct >= 70 else ""
    return f'<div class="bar{cls}" role="progressbar" aria-valuenow="{pct}" aria-valuemin="0" aria-valuemax="100"><span style="width:{pct}%"></span></div>'


def qr_svg(data: str) -> str | None:
    """QR как inline-SVG. None — если segno не установлен или что-то пошло не так:
    тогда страница подключает CDN-скрипт, но сама не падает."""
    try:
        import re
        import segno
        qr = segno.make(data, error="m")
        width, height = qr.symbol_size(scale=6, border=2)
        svg = qr.svg_inline(scale=6, border=2, dark="#0e1a2b", light=None)
        # без viewBox браузер не масштабирует картинку, а обрезает её
        return re.sub(r"^<svg ", f'<svg viewBox="0 0 {width} {height}" ', svg, count=1)
    except Exception:
        return None


def render(user: dict, servers: list[dict], *, brand: str, sub_url: str, status: str,
           app_link: str, app_intent: str, app_name: str, download_url: str,
           support_url: str) -> str:
    active = status == "ACTIVE"
    chip_cls, chip_text = STATUS.get(status, ("bad", status))
    used, limit = user["used_bytes"] or 0, user["traffic_limit_bytes"] or 0

    stats = _stat("Действует до", html.escape(human_date(user["expire_at"] or "")))
    if limit:
        stats += _stat("Трафик", human_bytes(used), f"из {human_bytes(limit)}")
    else:
        stats += _stat("Трафик", human_bytes(used), "из ∞")

    if active:
        action = (
            f'<a class="cta" id="open-app" href="{html.escape(app_link)}">'
            f'Открыть в {html.escape(app_name)}'
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="M5 12h13M12 5l7 7-7 7"/></svg></a>'
            '<p class="hint">Приложение само добавит серверы и войдёт в аккаунт</p>'
            f'<a class="dl" href="{html.escape(download_url)}">Нет приложения? Скачать для Android</a>'
        )
        apps = "".join(
            f'<a class="app" href="{html.escape(url)}"><span class="ic" style="background:{color}">{tag}</span>{html.escape(name)}</a>'
            for name, url, tag, color in _apps(sub_url, brand)
        )
        apps = (
            '<section class="card">'
            '<div class="sec-h"><h2>Другие приложения</h2><span>iPhone, Mac, Windows</span></div>'
            f'<div class="apps">{apps}</div></section>'
        )
        servers_html = ""
        if servers:
            rows = "".join(
                f'<div class="srv"><span class="nm">{html.escape(s["name"])}</span>'
                f'<span class="bd">{html.escape(short_proto(s["proto"]))}</span></div>' for s in servers
            )
            servers_html = (
                '<section class="card">'
                f'<div class="sec-h"><h2>Серверы</h2><span>{len(servers)} доступно</span></div>'
                f"{rows}</section>"
            )
    else:
        action = (
            '<div class="note"><b>Подписка не активна</b>'
            "Продлите доступ в приложении или напишите в поддержку — серверы вернутся автоматически.</div>"
        )
        apps = servers_html = ""

    svg = qr_svg(sub_url) if active else None
    qr = svg if svg else '<div id="qr"></div>'
    qr_block = (
        '<div class="qr"><div class="qrbox">' + qr + "</div>"
        "<p>Наведите камеру телефона, чтобы добавить подписку на другом устройстве.</p></div>"
    ) if active else ""
    fallback = "" if svg or not active else (
        '<script src="https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js"></script>'
        f"<script>try{{new QRCode(document.getElementById('qr'),{{text:{json.dumps(sub_url)},width:132,height:132}})}}catch(e){{}}</script>"
    )

    out = TEMPLATE
    for token, value in (
        ("@@LOGO@@", LOGO_DATA_URI),
        ("@@BRAND@@", html.escape(brand)),
        ("@@CHIP@@", f'<span class="chip {chip_cls}"><i></i>{html.escape(chip_text)}</span>'),
        ("@@HEADING@@", "Ваша подписка" if active else "Доступ приостановлен"),
        ("@@LEAD@@", "Серверы уже добавлены — осталось подключиться" if active
                     else "Проверьте срок и лимит трафика"),
        ("@@STATS@@", stats),
        ("@@BAR@@", _bar(used, limit) if active else ""),
        ("@@ACTION@@", action),
        ("@@APPS@@", apps),
        ("@@SERVERS@@", servers_html),
        ("@@SUB_URL@@", html.escape(sub_url)),
        ("@@QR_BLOCK@@", qr_block),
        ("@@APP_INTENT@@", json.dumps(app_intent)),
        ("@@QR_FALLBACK@@", fallback),
        ("@@SUPPORT@@", f'<p><a href="{html.escape(support_url)}">Поддержка</a></p>' if support_url else ""),
    ):
        out = out.replace(token, value)
    return out


def _apps(sub_url: str, brand: str) -> list[tuple[str, str, str, str]]:
    """name, ссылка импорта, буква на иконке, цвет иконки."""
    title = quote(brand or "VPN")
    return [
        ("Happ", f"happ://add/{sub_url}", "H", "#2f6fed"),
        ("v2RayTun", f"v2raytun://import/{sub_url}", "V", "#6b4dfd"),
        ("Hiddify", f"hiddify://import/{sub_url}#{title}", "H", "#0aa5a0"),
        ("sing-box", f"sing-box://import-remote-profile?url={sub_url}#{title}", "S", "#3b4252"),
    ]
