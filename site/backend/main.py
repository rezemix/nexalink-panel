# backend/main.py — NEXALINK FastAPI Backend
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse

from slowapi.errors import RateLimitExceeded

import asyncio

from routers import auth, plans, payments, cabinet, admin, status, gifts, support, reviews, analytics, announcements, blog, community, chat
from database import init_db
from limiter import limiter
from config import SITE_URL, JWT_SECRET
from services.expiry_reminders import reminder_loop

app = FastAPI(title="NEXALINK API", version="1.0.0")

app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"detail": "Слишком много запросов. Подождите немного и попробуйте снова."},
    )


# ── CORS ──────────────────────────────────────────────────────────────────
# Разрешаем только собственный домен (SITE_URL) — фронтенд и API работают на
# одном origin, так что широкий CORS не нужен.
_allowed_origins = [SITE_URL]
if SITE_URL.startswith("https://"):
    _allowed_origins.append("http://" + SITE_URL[len("https://"):])  # на случай редиректа http->https

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_methods=["GET", "POST", "DELETE", "PUT", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


# ── Security headers ─────────────────────────────────────────────────────
@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"

    # Без Cache-Control браузер кэширует статику по собственной эвристике —
    # после правок в HTML/JS у части пользователей показывалась старая версия
    # страницы. HTML/JSON — всегда проверять у сервера (revalidate по ETag,
    # без лишних перекачек за счёт 304); картинки/шрифты — можно кэшировать долго.
    path = request.url.path
    if path.startswith("/assets/"):
        response.headers["Cache-Control"] = "public, max-age=604800"
    elif path.startswith("/api/"):
        pass
    else:
        response.headers["Cache-Control"] = "no-cache"

    return response


@app.on_event("startup")
async def startup():
    init_db()
    if JWT_SECRET in ("ilyasmalakaev1994", "", "changeme", "secret"):
        print(
            "\n"
            "⚠️  ВНИМАНИЕ: JWT_SECRET использует слабое значение по умолчанию!\n"
            "    Установите переменную окружения JWT_SECRET на длинную случайную\n"
            "    строку, например: python3 -c \"import secrets; print(secrets.token_hex(32))\"\n"
        )
    asyncio.create_task(reminder_loop())


app.include_router(auth.router,     prefix="/api/auth",     tags=["auth"])
app.include_router(plans.router,    prefix="/api/plans",    tags=["plans"])
app.include_router(payments.router, prefix="/api/payments", tags=["payments"])
app.include_router(cabinet.router,  prefix="/api/cabinet",  tags=["cabinet"])
app.include_router(admin.router,    prefix="/api/admin",    tags=["admin"])
app.include_router(status.router,   prefix="/api/status",   tags=["status"])
app.include_router(gifts.router,    prefix="/api/gifts",    tags=["gifts"])
app.include_router(support.router,  prefix="/api/support",  tags=["support"])
app.include_router(reviews.router,  prefix="/api/reviews",  tags=["reviews"])
app.include_router(analytics.router, prefix="/api/analytics", tags=["analytics"])
app.include_router(announcements.router, prefix="/api/announcements", tags=["announcements"])
app.include_router(blog.router,          prefix="/api/blog",          tags=["blog"])
app.include_router(community.router,     prefix="/api/community",     tags=["community"])
app.include_router(chat.router,          prefix="/api/chat",          tags=["chat"])


# ── Чистые URL без .html ────────────────────────────────────────────────────
# Отдаём страницы по адресам /cabinet, /admin, /oferta, /privacy
# и редиректим старые .html-адреса на чистые версии.
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
import html
import os

FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
_PAGES = ["cabinet", "admin", "oferta", "privacy", "blog", "status"]

def _make_page_route(page_name):
    async def _page():
        return FileResponse(os.path.join(FRONTEND_DIR, f"{page_name}.html"))
    return _page

for _page in _PAGES:
    app.add_api_route(f"/{_page}", _make_page_route(_page), methods=["GET", "HEAD"], include_in_schema=False)
    def _make_redirect(p):
        async def _redirect():
            return RedirectResponse(url=f"/{p}", status_code=301)
        return _redirect
    app.add_api_route(f"/{_page}.html", _make_redirect(_page), methods=["GET", "HEAD"], include_in_schema=False)
    # адрес со слэшем на конце (/blog/, /oferta/) — на чистый вариант без слэша
    app.add_api_route(f"/{_page}/", _make_redirect(_page), methods=["GET", "HEAD"], include_in_schema=False)

# Отдельная страница тикетов поддержки внутри админки
async def _admin_tickets_page():
    return FileResponse(os.path.join(FRONTEND_DIR, "admin-tickets.html"))
app.add_api_route("/admin/tickets", _admin_tickets_page, methods=["GET", "HEAD"], include_in_schema=False)

# Динамические маршруты блога: /blog/slug-статьи
# Отдаём blog-post.html с подставленными Open Graph/Twitter тегами конкретной
# статьи — боты Telegram/VK не выполняют JS, поэтому превью при шаринге ссылки
# строится только из тегов в исходном HTML, а не из данных, подгружаемых fetch'ем.
DEFAULT_OG_IMAGE = f"{SITE_URL}/assets/gagarin-icon.png"

async def _blog_post_page(slug: str):
    import json
    from database import get_db

    og_title    = "Статья — NEXALINK"
    og_desc     = "Статьи о настройке VPN, приватности в интернете и безопасности"
    og_image    = DEFAULT_OG_IMAGE
    date_pub    = ""
    date_mod    = ""

    with get_db() as db:
        post = db.execute(
            "SELECT title, excerpt, cover, created_at, updated_at FROM blog_posts WHERE slug=? AND published=1",
            (slug,)
        ).fetchone()

    if post:
        og_title = post["title"] if "NEXALINK" in post["title"].upper() else f"{post['title']} — NEXALINK"
        og_desc  = (post["excerpt"] or "")[:200]
        if post["cover"]:
            og_image = post["cover"] if post["cover"].startswith("http") else f"{SITE_URL}{post['cover']}"
        date_pub = (post["created_at"] or "").replace(" ", "T")
        date_mod = (post["updated_at"] or post["created_at"] or "").replace(" ", "T")

    og_url = f"{SITE_URL}/blog/{slug}"

    template_path = os.path.join(FRONTEND_DIR, "blog-post.html")
    with open(template_path, "r", encoding="utf-8") as f:
        page = f.read()

    # __X__ — для HTML-атрибутов (content="..."), __X_JSON__ — для строк внутри
    # <script type="application/ld+json"> (JSON- и HTML-экранирование не взаимозаменяемы:
    # html.escape() внутри JSON-строки даёт невалидный JSON вида "&quot;").
    def json_str(value: str) -> str:
        return json.dumps(value)[1:-1]

    page = (page
        .replace("__OG_TITLE__", html.escape(og_title))
        .replace("__OG_DESC__", html.escape(og_desc))
        .replace("__OG_IMAGE__", html.escape(og_image))
        .replace("__OG_URL__", html.escape(og_url))
        .replace("__OG_TITLE_JSON__", json_str(og_title))
        .replace("__OG_DESC_JSON__", json_str(og_desc))
        .replace("__OG_IMAGE_JSON__", json_str(og_image))
        .replace("__OG_URL_JSON__", json_str(og_url))
        .replace("__OG_DATE__", date_pub)
        .replace("__OG_DATE_MOD__", date_mod))

    return HTMLResponse(page)

app.add_api_route("/blog/{slug}", _blog_post_page, methods=["GET", "HEAD"], include_in_schema=False)


# ── sitemap.xml ──────────────────────────────────────────────────────────────
# Динамический, а не статический файл — новые статьи блога попадают в карту
# сайта сами, без ручного обновления при каждой публикации.
from fastapi.responses import Response

async def _sitemap():
    from database import get_db

    urls = [
        (f"{SITE_URL}/",        "daily",  "1.0"),
        (f"{SITE_URL}/blog",    "daily",  "0.8"),
        (f"{SITE_URL}/oferta",  "monthly","0.3"),
        (f"{SITE_URL}/privacy", "monthly","0.3"),
    ]

    with get_db() as db:
        posts = db.execute(
            "SELECT slug, updated_at FROM blog_posts WHERE published=1 ORDER BY created_at DESC"
        ).fetchall()

    entries = "".join(
        f"<url><loc>{loc}</loc><changefreq>{freq}</changefreq><priority>{prio}</priority></url>"
        for loc, freq, prio in urls
    )
    entries += "".join(
        f"<url><loc>{SITE_URL}/blog/{p['slug']}</loc>"
        f"<lastmod>{(p['updated_at'] or '').split(' ')[0]}</lastmod>"
        f"<changefreq>monthly</changefreq><priority>0.6</priority></url>"
        for p in posts
    )

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{entries}"
        "</urlset>"
    )
    return Response(content=xml, media_type="application/xml")

app.add_api_route("/sitemap.xml", _sitemap, methods=["GET", "HEAD"], include_in_schema=False)


# Отдаём фронтенд
app.mount("/", StaticFiles(directory="../frontend", html=True), name="frontend")
