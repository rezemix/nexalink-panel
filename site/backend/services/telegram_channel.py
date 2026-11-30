# backend/services/telegram_channel.py
import httpx

from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHANNEL, SITE_URL, BRAND

TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"


async def post_to_channel(text: str, button: tuple[str, str] | None = None) -> bool:
    """Публикует сообщение в новостной канал. button = (текст кнопки, ссылка)."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHANNEL:
        return False

    payload = {
        "chat_id": TELEGRAM_CHANNEL,
        "text": text,
        "parse_mode": "HTML",
    }
    if button:
        label, url = button
        payload["reply_markup"] = {"inline_keyboard": [[{"text": label, "url": url}]]}

    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(f"{TELEGRAM_API}/sendMessage", json=payload, timeout=10)
        if resp.status_code != 200:
            print(f"[telegram_channel] sendMessage {resp.status_code}: {resp.text}")
        return resp.status_code == 200
    except Exception as e:
        print(f"[telegram_channel] error: {e}")
        return False


async def announce_blog_post(title: str, excerpt: str, slug: str) -> bool:
    text = f"📰 <b>{title}</b>\n\n{excerpt}"
    url = f"{SITE_URL}/blog/{slug}"
    return await post_to_channel(text, button=("Читать статью →", url))


async def announce_update(title: str, body: str, type_: str = "info") -> bool:
    icons = {"info": "ℹ️", "warning": "⚠️", "success": "✅", "promo": "🎁"}
    icon = icons.get(type_, "ℹ️")
    text = f"{icon} <b>{title}</b>\n\n{body}"
    return await post_to_channel(text, button=(f"Открыть {BRAND}", SITE_URL))
