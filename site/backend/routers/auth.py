# backend/routers/auth.py
import hashlib, hmac, re, secrets
from datetime import datetime, timedelta

import bcrypt
import jwt
from fastapi import APIRouter, HTTPException, Depends, Request, BackgroundTasks
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr
from typing import Optional

from database import get_db, track_event
from config import (
    JWT_SECRET, JWT_EXPIRE_HOURS, SITE_URL, SUPPORT_URL,
    BOT_API_SECRET, TELEGRAM_BOT_TOKEN, TELEGRAM_BOT_USERNAME,
)
from limiter import limiter

router = APIRouter()
bearer = HTTPBearer()


# ── Helpers ───────────────────────────────────────────────────────────────

def _is_legacy_sha256(stored: str) -> bool:
    """Старый формат — sha256-хеш без соли: 64 hex-символа."""
    return len(stored) == 64 and all(c in "0123456789abcdef" for c in stored.lower())


def hash_password(pw: str) -> str:
    """Новый формат — bcrypt (соль встроена в результат)."""
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def verify_password(pw: str, stored: str) -> bool:
    """
    Проверяет пароль против сохранённого хеша. Поддерживает старый формат
    (sha256 без соли) для обратной совместимости — миграция на bcrypt
    происходит прозрачно при следующем успешном логине (см. login()).
    """
    if _is_legacy_sha256(stored):
        return hashlib.sha256(pw.encode()).hexdigest() == stored
    try:
        return bcrypt.checkpw(pw.encode(), stored.encode())
    except ValueError:
        return False


def make_token(user_id: int, email: str) -> str:
    payload = {
        "sub":   str(user_id),
        "email": email,
        "exp":   datetime.utcnow() + timedelta(hours=JWT_EXPIRE_HOURS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Токен истёк")
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Неверный токен")

def get_current_user(creds: HTTPAuthorizationCredentials = Depends(bearer)) -> dict:
    return decode_token(creds.credentials)


# ── Schemas ───────────────────────────────────────────────────────────────

class RegisterIn(BaseModel):
    email:    EmailStr
    password: str
    ref:      Optional[str] = None

class LoginIn(BaseModel):
    email:    EmailStr
    password: str

class ForgotPasswordIn(BaseModel):
    email: EmailStr

class ResetPasswordIn(BaseModel):
    token:    str
    password: str

class SubLoginIn(BaseModel):
    sub: str   # ссылка подписки или её короткий id


# ── Routes ────────────────────────────────────────────────────────────────

@router.post("/register")
@limiter.limit("5/hour")
def register(data: RegisterIn, request: Request, background_tasks: BackgroundTasks):
    if len(data.password) < 8:
        raise HTTPException(400, "Пароль должен быть не короче 8 символов")

    with get_db() as db:
        existing = db.execute("SELECT id FROM users WHERE email=?", (data.email,)).fetchone()
        if existing:
            raise HTTPException(400, "Email уже зарегистрирован")

        pw_hash = hash_password(data.password)
        ref_code = secrets.token_hex(4)

        # Находим того, кто пригласил (если есть валидный ref-код)
        referred_by = None
        if data.ref:
            referrer = db.execute(
                "SELECT id FROM users WHERE ref_code=?", (data.ref,)
            ).fetchone()
            if referrer:
                referred_by = referrer["id"]

        db.execute(
            "INSERT INTO users (email, password_hash, ref_code, referred_by) VALUES (?,?,?,?)",
            (data.email, pw_hash, ref_code, referred_by)
        )
        user_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]

        # Регистрируем связь в таблице referrals
        if referred_by:
            db.execute(
                "INSERT OR IGNORE INTO referrals (referrer_id, referred_id) VALUES (?,?)",
                (referred_by, user_id)
            )

    token = make_token(user_id, data.email)
    try:
        track_event("register", meta=f"user:{user_id}")
    except Exception:
        pass

    # Приветственное письмо в фоне (с логином/паролем — чтобы у пользователя
    # сразу были данные для входа под рукой)
    background_tasks.add_task(_send_welcome_email, data.email, data.password)

    return {"token": token, "email": data.email}


def _send_welcome_email(email: str, password: str):
    """Отправляет приветственное письмо после регистрации с данными для входа."""
    import asyncio
    import html as html_lib
    try:
        from services.email import _send, _html
        subject = "🚀 Добро пожаловать в NEXALINK!"
        body = f"""
<h2 style="color:#0a1f3a;margin-top:0">Вы уже на орбите 🛰</h2>
<p>Спасибо, что выбрали <strong>NEXALINK</strong>. У вас активирован бесплатный пробный период на 3 дня — попробуйте все возможности сервиса прямо сейчас.</p>
<div style="background:#f8f8f6;border-radius:10px;padding:16px 20px;margin:16px 0">
  <p style="margin:0 0 6px;color:#0a1f3a"><strong>Ваши данные для входа:</strong></p>
  <p style="margin:0;font-family:monospace;font-size:.92rem">Email: {html_lib.escape(email)}<br>Пароль: {html_lib.escape(password)}</p>
  <p style="margin:8px 0 0;color:#888;font-size:.8rem">Сохраните это письмо или смените пароль в кабинете после входа.</p>
</div>
<h2 style="color:#0a1f3a">Почему NEXALINK?</h2>
<ul style="padding-left:20px;line-height:2">
  <li>📱 <strong>Работает везде</strong> — Android, iPhone, Windows, macOS, Huawei</li>
  <li>🔒 <strong>Без логов</strong> — история сайтов и трафик не записываются</li>
  <li>🌍 <strong>4 сервера в Европе</strong> — минимальная задержка, максимальная скорость</li>
  <li>⚡ <strong>Подключение за 2 минуты</strong> — один QR-код или ссылка подписки</li>
  <li>🇷🇺 <strong>Российские сайты напрямую</strong> — Яндекс и ВКонтакте без замедления</li>
  <li>💰 <strong>Честная цена</strong> — от 179₽/месяц, без скрытых платежей</li>
</ul>
<br>
<a href="{SITE_URL}/cabinet" style="display:inline-block;background:#ee451b;color:#fff;padding:13px 28px;border-radius:8px;text-decoration:none;font-weight:600;font-size:.95rem">Открыть личный кабинет →</a>
<br><br>
<p style="color:#888;font-size:.88rem">Возникли вопросы? <a href="{SUPPORT_URL}" style="color:#ee451b">Напишите в поддержку</a> — отвечаем быстро.</p>
"""
        html = _html(subject, body)
        asyncio.run(_send(email, subject, html))
    except Exception as e:
        print(f"[EMAIL] Ошибка приветственного письма: {e}")


LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCKOUT_MINUTES = 15


@router.post("/login")
@limiter.limit("10/minute")
def login(data: LoginIn, request: Request):
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE email=?", (data.email,)).fetchone()

        fail_row = db.execute(
            "SELECT fail_count, locked_until FROM login_failures WHERE email=?",
            (data.email,)
        ).fetchone()

        # Проверяем блокировку по email (не зависит от того, существует ли аккаунт —
        # чтобы не раскрывать наличие email через разное поведение)
        if fail_row and fail_row["locked_until"]:
            locked_until = datetime.fromisoformat(fail_row["locked_until"])
            if locked_until > datetime.utcnow():
                raise HTTPException(
                    429,
                    "Слишком много неудачных попыток входа. Попробуйте позже."
                )

        password_ok = bool(user) and verify_password(data.password, user["password_hash"])

        if not password_ok:
            fail_count = (fail_row["fail_count"] if fail_row else 0) + 1
            locked_until = None
            if fail_count >= LOGIN_MAX_ATTEMPTS:
                locked_until = (datetime.utcnow() + timedelta(minutes=LOGIN_LOCKOUT_MINUTES)).isoformat()
            db.execute("""
                INSERT INTO login_failures (email, fail_count, locked_until, updated_at)
                VALUES (?, ?, ?, datetime('now'))
                ON CONFLICT(email) DO UPDATE SET
                    fail_count=excluded.fail_count,
                    locked_until=excluded.locked_until,
                    updated_at=datetime('now')
            """, (data.email, fail_count, locked_until))
            raise HTTPException(401, "Неверный email или пароль")

        # Успешный вход — сбрасываем счётчик неудачных попыток
        if fail_row:
            db.execute("DELETE FROM login_failures WHERE email=?", (data.email,))

        # Прозрачная миграция старого sha256-хеша на bcrypt
        if _is_legacy_sha256(user["password_hash"]):
            db.execute(
                "UPDATE users SET password_hash=? WHERE id=?",
                (hash_password(data.password), user["id"])
            )

    token = make_token(user["id"], data.email)
    return {"token": token, "email": data.email}


@router.post("/sub-login")
@limiter.limit("10/minute")
def sub_login(data: SubLoginIn, request: Request):
    """
    Вход в приложение по ссылке подписки (переход по https://sub.nexalink.online/<id>).
    Ссылка подписки — такой же секрет, как пароль (16 случайных символов);
    токен даёт то же, что обычный вход, но сменить пароль с ним нельзя.
    """
    short = data.sub.strip().split("#")[0].split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", short):
        raise HTTPException(404, "Подписка не найдена")
    with get_db() as db:
        rows = db.execute(
            "SELECT s.sub_url, s.active, s.id, u.id AS user_id, u.email FROM subscriptions s "
            "JOIN users u ON u.id = s.user_id WHERE s.sub_url LIKE ? ORDER BY s.active DESC, s.id DESC",
            ("%" + short,)
        ).fetchall()
    row = next((r for r in rows if (r["sub_url"] or "").rstrip("/").rsplit("/", 1)[-1] == short), None)
    if not row:
        raise HTTPException(404, "Подписка не найдена")
    return {"token": make_token(row["user_id"], row["email"]), "email": row["email"]}


RESET_TOKEN_TTL_MINUTES = 30


@router.post("/forgot-password")
@limiter.limit("5/hour")
def forgot_password(data: ForgotPasswordIn, request: Request, background_tasks: BackgroundTasks):
    # Ответ одинаковый независимо от того, существует ли email — иначе через
    # разное поведение можно узнать, зарегистрирован ли адрес (user enumeration).
    generic_response = {
        "ok": True,
        "message": "Если такой email зарегистрирован, мы отправили ссылку для сброса пароля",
    }

    with get_db() as db:
        user = db.execute("SELECT id FROM users WHERE email=?", (data.email,)).fetchone()
        if not user:
            return generic_response

        token = secrets.token_urlsafe(32)
        expires_at = (datetime.utcnow() + timedelta(minutes=RESET_TOKEN_TTL_MINUTES)).isoformat()
        db.execute(
            "INSERT INTO password_resets (user_id, token, expires_at) VALUES (?,?,?)",
            (user["id"], token, expires_at)
        )

    background_tasks.add_task(_send_reset_email, data.email, token)
    return generic_response


@router.post("/reset-password")
@limiter.limit("10/hour")
def reset_password(data: ResetPasswordIn, request: Request):
    if len(data.password) < 8:
        raise HTTPException(400, "Пароль должен быть не короче 8 символов")

    with get_db() as db:
        reset = db.execute(
            "SELECT * FROM password_resets WHERE token=? AND used=0",
            (data.token,)
        ).fetchone()
        if not reset or datetime.fromisoformat(reset["expires_at"]) < datetime.utcnow():
            raise HTTPException(400, "Ссылка для сброса пароля недействительна или истекла")

        db.execute(
            "UPDATE users SET password_hash=? WHERE id=?",
            (hash_password(data.password), reset["user_id"])
        )
        # Гасим все неиспользованные токены этого пользователя, не только текущий
        db.execute(
            "UPDATE password_resets SET used=1 WHERE user_id=? AND used=0",
            (reset["user_id"],)
        )
        db.execute("DELETE FROM login_failures WHERE email=(SELECT email FROM users WHERE id=?)",
                   (reset["user_id"],))

    return {"ok": True}


def _send_reset_email(email: str, token: str):
    """Отправляет письмо со ссылкой для сброса пароля."""
    import asyncio
    try:
        from services.email import _send, _html
        reset_url = f"{SITE_URL}/?reset={token}"
        subject = "Восстановление пароля NEXALINK"
        body = f"""
<h2 style="color:#0a1f3a;margin-top:0">Восстановление пароля</h2>
<p>Мы получили запрос на сброс пароля для аккаунта <strong>{email}</strong>.</p>
<a href="{reset_url}" style="display:inline-block;background:#ee451b;color:#fff;padding:13px 28px;border-radius:8px;text-decoration:none;font-weight:600;font-size:.95rem">Задать новый пароль →</a>
<p style="color:#888;font-size:.88rem;margin-top:16px">Ссылка действует {RESET_TOKEN_TTL_MINUTES} минут. Если это были не вы — просто проигнорируйте это письмо, пароль останется прежним.</p>
"""
        html = _html(subject, body)
        asyncio.run(_send(email, subject, html))
    except Exception as e:
        print(f"[EMAIL] Ошибка письма сброса пароля: {e}")


@router.get("/me")
def me(current: dict = Depends(get_current_user)):
    with get_db() as db:
        user = db.execute("SELECT id, email, trial_used, created_at FROM users WHERE id=?",
                          (int(current["sub"]),)).fetchone()
    if not user:
        raise HTTPException(404, "Пользователь не найден")
    return dict(user)


# ── Telegram: привязка аккаунта и вход без пароля ──────────────────────────
# Три сценария:
#  1. telegram/attach — пользователь уже вошёл (по паролю или через бота) и
#     привязывает свой Telegram — вызывается ботом сразу после register/login,
#     а также может вызываться с сайта (кабинет), поэтому защищён обычным JWT.
#  2. telegram-login — бот запрашивает свежий JWT по telegram_id, без пароля.
#     Открыт только боту (общий секрет BOT_API_SECRET), иначе любой, кто узнал
#     telegram_id другого человека, мог бы выдать себе его токен.
#  3. telegram-callback — вход на САЙТЕ через официальный Telegram Login Widget,
#     подлинность подтверждается подписью (hash), которую присылает сам Telegram.

class TelegramAttachIn(BaseModel):
    telegram_id: int
    telegram_username: Optional[str] = None


class TelegramBotLoginIn(BaseModel):
    telegram_id: int


class TelegramWidgetIn(BaseModel):
    id: int
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    username: Optional[str] = None
    photo_url: Optional[str] = None
    auth_date: int
    hash: str


@router.post("/telegram/attach")
def telegram_attach(data: TelegramAttachIn, current: dict = Depends(get_current_user)):
    user_id = int(current["sub"])
    with get_db() as db:
        existing = db.execute(
            "SELECT id FROM users WHERE telegram_id=? AND id!=?",
            (data.telegram_id, user_id)
        ).fetchone()
        if existing:
            raise HTTPException(400, "Этот Telegram-аккаунт уже привязан к другому пользователю")
        db.execute("UPDATE users SET telegram_id=? WHERE id=?", (data.telegram_id, user_id))
    return {"ok": True}


def _require_bot_secret(request: Request):
    if not BOT_API_SECRET or request.headers.get("x-bot-secret") != BOT_API_SECRET:
        raise HTTPException(403, "Доступ запрещён")


@router.post("/telegram-login")
def telegram_bot_login(data: TelegramBotLoginIn, request: Request):
    _require_bot_secret(request)
    with get_db() as db:
        user = db.execute(
            "SELECT id, email FROM users WHERE telegram_id=?", (data.telegram_id,)
        ).fetchone()
    if not user:
        raise HTTPException(404, "Telegram-аккаунт не привязан ни к одному пользователю")
    token = make_token(user["id"], user["email"])
    return {"token": token, "email": user["email"]}


def _verify_telegram_widget(payload: dict) -> bool:
    if not TELEGRAM_BOT_TOKEN:
        return False
    pairs = sorted(f"{k}={v}" for k, v in payload.items() if k != "hash" and v is not None)
    data_check_string = "\n".join(pairs)
    secret_key = hashlib.sha256(TELEGRAM_BOT_TOKEN.encode()).digest()
    computed = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(computed, payload.get("hash", ""))


@router.post("/telegram-callback")
def telegram_callback(data: TelegramWidgetIn):
    payload = data.dict()
    if not _verify_telegram_widget(payload):
        raise HTTPException(401, "Не удалось проверить подпись Telegram")
    if datetime.utcnow().timestamp() - data.auth_date > 86400:
        raise HTTPException(401, "Данные входа устарели, попробуйте снова")

    with get_db() as db:
        user = db.execute(
            "SELECT id, email FROM users WHERE telegram_id=?", (data.id,)
        ).fetchone()
    if not user:
        raise HTTPException(
            404,
            "Аккаунт с этим Telegram не найден. Зарегистрируйтесь в боте @nexalink_vpn_bot "
            "или войдите по email и привяжите Telegram в личном кабинете."
        )
    token = make_token(user["id"], user["email"])
    return {"token": token, "email": user["email"]}


# ── Вход через deep-link в бота (без popup-виджета Telegram) ───────────────
# 1. Сайт: POST login-request → получает code и ссылку t.me/bot?start=weblogin_<code>.
# 2. Пользователь открывает ссылку в Telegram, бот подтверждает: POST login-confirm.
# 3. Сайт всё это время опрашивает GET login-status/<code>, получает токен.

WEBLOGIN_TTL_SECONDS = 300


class WebloginConfirmIn(BaseModel):
    code: str
    telegram_id: int


def _weblogin_expired(created_at: str) -> bool:
    created = datetime.fromisoformat(created_at)
    return (datetime.utcnow() - created).total_seconds() > WEBLOGIN_TTL_SECONDS


@router.post("/telegram/login-request")
@limiter.limit("20/minute")
def telegram_login_request(request: Request):
    code = secrets.token_urlsafe(24)
    with get_db() as db:
        # Заодно подчищаем старые заброшенные коды — отдельного job под это нет.
        db.execute("DELETE FROM telegram_login_requests WHERE created_at < datetime('now', '-1 hour')")
        db.execute("INSERT INTO telegram_login_requests (code, status) VALUES (?, 'pending')", (code,))
    return {"code": code, "bot_url": f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=weblogin_{code}"}


@router.get("/telegram/login-status/{code}")
def telegram_login_status(code: str):
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM telegram_login_requests WHERE code=?", (code,)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Код не найден")
    if _weblogin_expired(row["created_at"]):
        raise HTTPException(410, "Код истёк, обновите страницу")
    if row["status"] != "confirmed":
        return {"status": "pending"}

    with get_db() as db:
        db.execute("DELETE FROM telegram_login_requests WHERE code=?", (code,))
    return {"status": "confirmed", "token": row["token"], "email": row["email"]}


@router.post("/telegram/login-confirm")
def telegram_login_confirm(data: WebloginConfirmIn, request: Request):
    _require_bot_secret(request)
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM telegram_login_requests WHERE code=?", (data.code,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Код не найден")
        if _weblogin_expired(row["created_at"]):
            raise HTTPException(410, "Код истёк")

        user = db.execute(
            "SELECT id, email FROM users WHERE telegram_id=?", (data.telegram_id,)
        ).fetchone()
        if not user:
            raise HTTPException(404, "Telegram-аккаунт не привязан ни к одному пользователю")

        token = make_token(user["id"], user["email"])
        db.execute(
            "UPDATE telegram_login_requests SET status='confirmed', token=?, email=? WHERE code=?",
            (token, user["email"], data.code)
        )
    return {"ok": True}
