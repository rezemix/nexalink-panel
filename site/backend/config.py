# backend/config.py
import os

# ── Бренд ─────────────────────────────────
BRAND       = "NEXALINK"
SITE_URL    = os.getenv("SITE_URL", "https://nexalink.online")

# ── Поддержка ─────────────────────────────
# TODO: вставь сюда ссылку на Telegram поддержки, например "https://t.me/nexalink_vpn_bot"
SUPPORT_URL = os.getenv("SUPPORT_URL", "https://t.me/nexalink_vpn_bot")

# Токен Telegram-бота (@nexalink_vpn_bot) — бэкенд использует его, чтобы
# доставлять ответы на тикеты поддержки пользователю в Telegram напрямую,
# независимо от того, откуда ответил админ: из бота или из веб-панели.
# Также используется для проверки подписи Telegram Login Widget (вход на сайт через Telegram).
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "nexalink_vpn_bot")

# Публичный новостной канал — бот является админом с правом публикации.
# Сюда автоматически постятся новые статьи блога и объявления.
TELEGRAM_CHANNEL = os.getenv("TELEGRAM_CHANNEL", "@nexalink_news")

# Общий секрет между ботом и бэкендом — только бот имеет право получить JWT
# по telegram_id без пароля (эндпоинт /auth/telegram-login). Без этого секрета
# кто угодно, зная telegram_id другого пользователя, мог бы выдать себе токен.
BOT_API_SECRET = os.getenv("BOT_API_SECRET", "")

# ── AI-чат поддержки ──────────────────────
# TODO: вставь ключ OpenAI API (https://platform.openai.com/api-keys)
OPENAI_API_KEY    = os.getenv("OPENAI_API_KEY", "")
SUPPORT_AI_MODEL  = os.getenv("SUPPORT_AI_MODEL", "gpt-4o-mini")

# ── RemnaWave ─────────────────────────────
RW_URL        = os.getenv("RW_URL",   "https://panel.nexalink.online")
RW_TOKEN      = os.getenv("RW_TOKEN", "")
RW_SQUAD_UUID = os.getenv("RW_SQUAD_UUID", "a9c8de9e-d897-464c-a408-fbc8852d0316")

# ── Enot.io ───────────────────────────────
# ── Lava.top ────────────────────────────────────────────────────────────────
LAVA_API_KEY        = os.getenv("LAVA_API_KEY",        "")   # ключ для запросов к lava.top
LAVA_WEBHOOK_SECRET = os.getenv("LAVA_WEBHOOK_SECRET", "")   # X-Api-Key заголовок от lava.top
LAVA_API_URL        = "https://gate.lava.top"
# Словарь plan_id -> product_id из личного кабинета lava.top
# Заполни после создания продуктов в ЛК: Интеграции -> Продукты
LAVA_PRODUCTS = {
    "1m":  os.getenv("LAVA_PRODUCT_1M",  "a9f76fe0-d9e5-43ed-87d3-e10a61d2bb97"),
    "3m":  os.getenv("LAVA_PRODUCT_3M",  "ff6a2633-247b-48d3-b2f3-80771de11a15"),
    "6m":  os.getenv("LAVA_PRODUCT_6M",  "684f4507-d6ed-48f7-b974-0cb2f77adbdb"),
    "1y":  os.getenv("LAVA_PRODUCT_1Y",  "669c73c7-0293-4c3f-ad99-7101a05685b8"),
}

# ── Email / SMTP ──────────────────────────────────────────────────────────────
SMTP_HOST     = os.getenv("SMTP_HOST",     "smtp.beget.ru")
SMTP_PORT     = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER     = os.getenv("SMTP_USER",     "info@nexalink.online")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")  # пароль вписать в .env
SMTP_FROM     = os.getenv("SMTP_FROM",     "NEXALINK <info@nexalink.online>")

# ── JWT ───────────────────────────────────
JWT_SECRET  = os.getenv("JWT_SECRET", "")
JWT_EXPIRE_HOURS = 72

# ── БД ────────────────────────────────────
DB_PATH     = os.getenv("DB_PATH", "nexalink.db")

# ── Тарифы ────────────────────────────────
# device_limit / traffic_gb — технические параметры для RemnaWave
# price_per_month — расчётная цена в месяц (для подписи "≈Х ₽/мес")
# badge, description, features, highlighted — маркетинговая подача на сайте,
# меняется здесь без правок верстки.
PLANS = {
    "trial": {
        "name": "Тестовый", "price_rub": 0, "days": 3, "traffic_gb": 10,
        "device_limit": 1, "is_trial": True,
        "badge": "Без карты",
        "description": "Проверьте скорость и стабильность перед оплатой",
        "price_per_month": None,
        "features": [
            "3 дня бесплатно",
            "готовая подписочная ссылка",
            "Android, iOS, Windows, macOS",
            "помощь с подключением",
            "1 устройство",
        ],
        "button_text": "Попробовать бесплатно",
        "highlighted": False,
    },

    "1m": {
        "name": "Старт", "price_rub": 179, "days": 30, "traffic_gb": 300,
        "device_limit": 2, "is_trial": False,
        "badge": "",
        "description": "Попробуй на месяц — без обязательств",
        "price_per_month": None,
        "features": [
            "до 2 устройств одновременно",
            "300 ГБ трафика в месяц",
            "4 сервера на выбор",
            "подключение за 2 минуты",
        ],
        "button_text": "Выбрать Старт",
        "highlighted": False,
    },

    "3m": {
        "name": "Оптимальный", "price_rub": 449, "days": 90, "traffic_gb": 999,
        "device_limit": 3, "is_trial": False,
        "badge": "Популярный",
        "description": "Оплати раз — забудь на 3 месяца",
        "price_per_month": 150,
        "features": [
            "до 3 устройств одновременно",
            "безлимитный трафик",
            "4 сервера на выбор",
            "экономия 16% vs помесячно",
        ],
        "button_text": "Выбрать Оптимальный",
        "highlighted": True,
    },

    "6m": {
        "name": "Максимум", "price_rub": 799, "days": 180, "traffic_gb": 999,
        "device_limit": 5, "is_trial": False,
        "badge": "Выгодно",
        "description": "Полгода без забот — подключи семью",
        "price_per_month": 133,
        "features": [
            "до 5 устройств одновременно",
            "безлимитный трафик",
            "4 сервера на выбор",
            "экономия 26% vs помесячно",
        ],
        "button_text": "Выбрать Максимум",
        "highlighted": False,
    },

    "1y": {
        "name": "Годовой", "price_rub": 1290, "days": 365, "traffic_gb": 999,
        "device_limit": 5, "is_trial": False,
        "badge": "Лучшая цена",
        "description": "Самый выгодный — платишь раз в год",
        "price_per_month": 108,
        "features": [
            "до 5 устройств одновременно",
            "безлимитный трафик",
            "4 сервера на выбор",
            "экономия 40% vs помесячно",
        ],
        "button_text": "Выбрать Годовой",
        "highlighted": False,
    },
}

# ── Гарантия возврата ─────────────────────
MONEY_BACK_DAYS = 14

# ── Реферальная программа ─────────────────
REFERRAL_BONUS_DAYS = 7   # дней рефереру за первую оплату приглашённого

# ── Отзывы ─────────────────────────────────
REVIEW_BONUS_DAYS = 5     # дней бонуса за отзыв, прошедший модерацию

# ── Администраторы ────────────────────────
# Email-адреса, которым доступна /api/admin/*
ADMIN_EMAILS = [e.strip() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()]
