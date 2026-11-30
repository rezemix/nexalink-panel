"""
Фоновая проверка подписок, которые скоро истекают, и отправка email-
напоминания (services/email.py:send_expiring — шаблон уже существовал,
но раньше ничего его не вызывало, поэтому такие письма не уходили).

Uvicorn поднимает несколько worker-процессов (main.py: --workers 4), и в
каждом из них запускается свой экземпляр этого цикла. Чтобы не отправить
одно и то же напоминание по 4 раза, "занятие" подписки на конкретный порог
(3 или 1 день) делается атомарным UPDATE с проверкой rowcount — письмо
шлёт только тот воркер, который реально изменил строку.
"""
import asyncio
import logging
from datetime import datetime

from database import get_db
from config import PLANS
from services.email import send_expiring

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 6 * 3600
REMINDER_THRESHOLDS = (3, 1)  # напоминаем за 3 дня и за 1 день до истечения


async def _check_expiring_subscriptions():
    with get_db() as db:
        rows = db.execute("""
            SELECT s.id, s.plan_id, s.expires_at, u.email
            FROM subscriptions s JOIN users u ON u.id = s.user_id
            WHERE s.active = 1
        """).fetchall()

    now = datetime.utcnow()
    for row in rows:
        try:
            exp = datetime.fromisoformat(row["expires_at"])
        except (TypeError, ValueError):
            continue

        delta_seconds = (exp - now).total_seconds()
        if delta_seconds <= 0:
            continue  # уже истекла — это отдельная история, не "скоро истекает"
        days_left = int(-(-delta_seconds // 86400))  # округление вверх

        if days_left not in REMINDER_THRESHOLDS:
            continue

        # Атомарно "занимаем" это напоминание — если rowcount==0, значит его
        # уже отправил другой воркер (или этот же процесс на прошлом круге).
        with get_db() as db:
            cur = db.execute(
                "UPDATE subscriptions SET reminder_sent_days=? "
                "WHERE id=? AND (reminder_sent_days IS NULL OR reminder_sent_days != ?)",
                (days_left, row["id"], days_left),
            )
            claimed = cur.rowcount > 0

        if not claimed:
            continue

        plan = PLANS.get(row["plan_id"], {})
        plan_name = plan.get("name", row["plan_id"])
        try:
            await send_expiring(row["email"], plan_name, exp.strftime("%d.%m.%Y"), days_left)
        except Exception as e:
            logger.warning(f"Не удалось отправить напоминание об истечении на {row['email']}: {e}")


async def reminder_loop():
    while True:
        try:
            await _check_expiring_subscriptions()
        except Exception as e:
            logger.error(f"Ошибка в reminder_loop: {e}")
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
