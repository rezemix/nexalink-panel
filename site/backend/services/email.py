# backend/services/email.py
import os
import asyncio
import aiosmtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from config import SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SITE_URL, SUPPORT_URL

# ── HTML шаблон письма ────────────────────────────────────────────────────────

def _html(title: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
  body{{margin:0;padding:0;background:#f5f5f0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}}
  .wrap{{max-width:560px;margin:32px auto;background:#fff;border-radius:16px;overflow:hidden;box-shadow:0 2px 16px rgba(0,0,0,.06)}}
  .head{{background:#0a1f3a;padding:28px 32px;text-align:center}}
  .logo{{color:#fff;font-size:1.4rem;font-weight:700;letter-spacing:.05em}}
  .body{{padding:32px}}
  .title{{font-size:1.2rem;font-weight:700;color:#0a1f3a;margin:0 0 16px}}
  .text{{font-size:.95rem;color:#444;line-height:1.7;margin:0 0 16px}}
  .btn{{display:inline-block;background:#ee451b;color:#fff!important;text-decoration:none;
        padding:13px 28px;border-radius:8px;font-weight:600;font-size:.95rem;margin:8px 0 24px}}
  .info-box{{background:#f8f8f6;border-radius:10px;padding:16px 20px;margin:20px 0;font-size:.88rem;color:#555;line-height:1.7}}
  .info-box b{{color:#0a1f3a}}
  .foot{{padding:20px 32px;border-top:1px solid #f0ede8;font-size:.78rem;color:#999;text-align:center}}
  .foot a{{color:#ee451b;text-decoration:none}}
</style>
</head>
<body>
<div class="wrap">
  <div class="head"><div class="logo">🛰 NEXALINK</div></div>
  <div class="body">{body}</div>
  <div class="foot">
    Вопросы? <a href="{SUPPORT_URL}">Напишите в поддержку</a><br>
    <a href="{SITE_URL}/cabinet">Личный кабинет</a> · <a href="{SITE_URL}/oferta">Оферта</a>
  </div>
</div>
</body>
</html>"""


# ── Шаблоны писем ─────────────────────────────────────────────────────────────

def _tpl_activation(plan_name: str, expires_at: str, sub_url: str) -> tuple[str, str]:
    subject = "🚀 Ваша подписка NEXALINK активирована"
    body = f"""
<p class="title">Добро пожаловать на орбиту!</p>
<p class="text">Ваша подписка <b>{plan_name}</b> успешно активирована. Подключайтесь прямо сейчас — это займёт 2 минуты.</p>
<div class="info-box">
  <b>Тариф:</b> {plan_name}<br>
  <b>Действует до:</b> {expires_at}<br>
  <b>Ссылка подписки:</b><br>
  <span style="font-family:monospace;font-size:.82rem;word-break:break-all">{sub_url}</span>
</div>
<p class="text">Скопируйте ссылку подписки и вставьте в VPN-приложение (Happ, V2RayTun) — подписка добавится автоматически.</p>
<a class="btn" href="{SITE_URL}/cabinet">Открыть кабинет →</a>
<p class="text" style="font-size:.85rem;color:#888">Если что-то не получается — напишите в поддержку, поможем за пару минут.</p>
"""
    return subject, _html(subject, body)


def _tpl_payment_success(plan_name: str, amount: float, expires_at: str) -> tuple[str, str]:
    subject = "✅ Оплата NEXALINK прошла успешно"
    body = f"""
<p class="title">Оплата подтверждена</p>
<p class="text">Спасибо! Ваш платёж успешно обработан, подписка продлена.</p>
<div class="info-box">
  <b>Тариф:</b> {plan_name}<br>
  <b>Сумма:</b> {int(amount)} ₽<br>
  <b>Действует до:</b> {expires_at}
</div>
<a class="btn" href="{SITE_URL}/cabinet">Открыть кабинет →</a>
"""
    return subject, _html(subject, body)


def _tpl_expiring(plan_name: str, expires_at: str, days_left: int) -> tuple[str, str]:
    subject = f"⏳ Ваша подписка NEXALINK истекает через {days_left} дн."
    body = f"""
<p class="title">Подписка скоро закончится</p>
<p class="text">Ваша подписка <b>{plan_name}</b> истекает <b>{expires_at}</b> (через {days_left} {_days_word(days_left)}).</p>
<p class="text">Продлите сейчас — это займёт минуту, и вы не потеряете доступ.</p>
<a class="btn" href="{SITE_URL}/cabinet">Продлить подписку →</a>
<p class="text" style="font-size:.85rem;color:#888">Если у вас накопились бонусные дни — они автоматически добавятся при следующей оплате.</p>
"""
    return subject, _html(subject, body)


_ANN_ICON = {"info": "ℹ️", "warning": "⚠️", "success": "✅", "promo": "🎁"}


def _tpl_announcement(title: str, body: str, ann_type: str) -> tuple[str, str]:
    icon = _ANN_ICON.get(ann_type, "ℹ️")
    subject = f"{icon} {title}"
    html_body = f"""
<p class="title">{icon} {title}</p>
<p class="text">{body}</p>
<a class="btn" href="{SITE_URL}/cabinet">Открыть кабинет →</a>
"""
    return subject, _html(subject, html_body)


def _days_word(n: int) -> str:
    if 11 <= n % 100 <= 19:
        return "дней"
    r = n % 10
    if r == 1: return "день"
    if 2 <= r <= 4: return "дня"
    return "дней"


# ── Отправка ──────────────────────────────────────────────────────────────────

async def _send(to: str, subject: str, html: str) -> bool:
    if not SMTP_USER or not SMTP_PASSWORD:
        return False  # SMTP не настроен
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = SMTP_FROM
        msg["To"]      = to
        msg.attach(MIMEText(html, "html", "utf-8"))

        # Порт 465 = SSL, порт 587 = STARTTLS
        if SMTP_PORT == 465:
            await aiosmtplib.send(
                msg,
                hostname=SMTP_HOST,
                port=SMTP_PORT,
                username=SMTP_USER,
                password=SMTP_PASSWORD,
                use_tls=True,
            )
        else:
            await aiosmtplib.send(
                msg,
                hostname=SMTP_HOST,
                port=SMTP_PORT,
                username=SMTP_USER,
                password=SMTP_PASSWORD,
                start_tls=True,
            )
        return True
    except Exception as e:
        print(f"[EMAIL] Ошибка отправки на {to}: {e}")
        return False


def _send_sync(to: str, subject: str, html: str) -> bool:
    """Синхронная обёртка для вызова из синхронного кода."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # Внутри FastAPI — запускаем в отдельном потоке
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                future = pool.submit(asyncio.run, _send(to, subject, html))
                return future.result(timeout=15)
        else:
            return loop.run_until_complete(_send(to, subject, html))
    except Exception as e:
        print(f"[EMAIL] Ошибка: {e}")
        return False


# ── Публичный API ─────────────────────────────────────────────────────────────

async def send_activation(email: str, plan_name: str, expires_at: str, sub_url: str) -> bool:
    subject, html = _tpl_activation(plan_name, expires_at, sub_url)
    return await _send(email, subject, html)


async def send_payment_success(email: str, plan_name: str, amount: float, expires_at: str) -> bool:
    subject, html = _tpl_payment_success(plan_name, amount, expires_at)
    return await _send(email, subject, html)


async def send_expiring(email: str, plan_name: str, expires_at: str, days_left: int) -> bool:
    subject, html = _tpl_expiring(plan_name, expires_at, days_left)
    return await _send(email, subject, html)


async def send_announcement_to_all(title: str, body: str, ann_type: str = "info"):
    """Рассылка объявления всем пользователям по почте. Вызывается фоновой
    задачей — не блокирует ответ API. Шлём с ограничением одновременных
    отправок, чтобы не улететь в rate-limit у SMTP-провайдера."""
    from database import get_db  # локальный импорт — избегаем циклической зависимости

    with get_db() as db:
        emails = [r["email"] for r in db.execute("SELECT email FROM users").fetchall()]

    subject, html = _tpl_announcement(title, body, ann_type)
    semaphore = asyncio.Semaphore(5)

    async def _one(to: str):
        async with semaphore:
            await _send(to, subject, html)

    await asyncio.gather(*(_one(e) for e in emails), return_exceptions=True)
    print(f"[EMAIL] Объявление «{title}» отправлено {len(emails)} пользователям")
