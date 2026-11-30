# backend/database.py
import sqlite3
from contextlib import contextmanager
from config import DB_PATH


@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_db() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                email        TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                trial_used   INTEGER DEFAULT 0,
                bonus_days   INTEGER DEFAULT 0,
                ref_code     TEXT UNIQUE,
                referred_by  INTEGER,
                created_at   TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS subscriptions (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id      INTEGER NOT NULL,
                plan_id      TEXT,
                expires_at   TEXT,
                rw_uuid      TEXT,
                rw_username  TEXT,
                sub_url      TEXT,
                active       INTEGER DEFAULT 1,
                device_limit INTEGER DEFAULT 1,
                server_id    TEXT,
                updated_at   TEXT DEFAULT (datetime('now')),
                FOREIGN KEY(user_id) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS payments (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id      INTEGER NOT NULL,
                plan_id      TEXT,
                amount_rub   REAL,
                enot_order_id TEXT UNIQUE,
                status       TEXT DEFAULT 'pending',
                promo_code   TEXT,
                discount_pct INTEGER DEFAULT 0,
                refund_requested INTEGER DEFAULT 0,
                server_id    TEXT,
                created_at   TEXT DEFAULT (datetime('now')),
                paid_at      TEXT,
                FOREIGN KEY(user_id) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS promo_codes (
                code         TEXT PRIMARY KEY,
                discount_pct INTEGER NOT NULL,
                bonus_days   INTEGER DEFAULT 0,
                uses_left    INTEGER,
                expires_at   TEXT,
                created_at   TEXT DEFAULT (datetime('now'))
            );

            -- Кто уже погасил какой промокод на бонусные дни — чтобы нельзя
            -- было применить один и тот же код повторно и накрутить себе дни.
            CREATE TABLE IF NOT EXISTS promo_redemptions (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id      INTEGER NOT NULL,
                code         TEXT NOT NULL,
                redeemed_at  TEXT DEFAULT (datetime('now')),
                UNIQUE(user_id, code)
            );

            CREATE TABLE IF NOT EXISTS referrals (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                referrer_id  INTEGER NOT NULL,
                referred_id  INTEGER NOT NULL UNIQUE,
                bonus_given  INTEGER DEFAULT 0,
                created_at   TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS status_checks (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                checked_at   TEXT DEFAULT (datetime('now')),
                total_nodes  INTEGER,
                online_nodes INTEGER,
                latency_ms   INTEGER
            );

            CREATE TABLE IF NOT EXISTS trial_fingerprints (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                ip_hash      TEXT,
                device_hash  TEXT,
                user_id      INTEGER,
                created_at   TEXT DEFAULT (datetime('now'))
            );
            CREATE INDEX IF NOT EXISTS idx_trial_ip ON trial_fingerprints(ip_hash);
            CREATE INDEX IF NOT EXISTS idx_trial_device ON trial_fingerprints(device_hash);

            CREATE TABLE IF NOT EXISTS gift_codes (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                code            TEXT UNIQUE NOT NULL,
                plan_id         TEXT NOT NULL,
                buyer_user_id   INTEGER NOT NULL,
                enot_order_id   TEXT UNIQUE,
                status          TEXT DEFAULT 'pending',
                redeemed_by     INTEGER,
                paid_at         TEXT,
                redeemed_at     TEXT,
                created_at      TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS user_achievements (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id         INTEGER NOT NULL,
                achievement_id  TEXT NOT NULL,
                bonus_days      INTEGER DEFAULT 0,
                granted_at      TEXT DEFAULT (datetime('now')),
                UNIQUE(user_id, achievement_id)
            );

            CREATE TABLE IF NOT EXISTS reviews (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id         INTEGER NOT NULL UNIQUE,
                display_name    TEXT NOT NULL,
                rating          INTEGER NOT NULL,
                text            TEXT NOT NULL,
                plan_id         TEXT,
                status          TEXT DEFAULT 'pending',
                created_at      TEXT DEFAULT (datetime('now')),
                updated_at      TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS login_log (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id         INTEGER NOT NULL,
                date            TEXT NOT NULL,
                UNIQUE(user_id, date)
            );

            CREATE TABLE IF NOT EXISTS login_failures (
                email           TEXT PRIMARY KEY,
                fail_count      INTEGER DEFAULT 0,
                locked_until    TEXT,
                updated_at      TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS analytics_events (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                event       TEXT NOT NULL,
                meta        TEXT,
                ip_hash     TEXT,
                created_at  TEXT DEFAULT (datetime('now'))
            );
            CREATE INDEX IF NOT EXISTS idx_analytics_event ON analytics_events(event);
            CREATE INDEX IF NOT EXISTS idx_analytics_date  ON analytics_events(created_at);

            CREATE TABLE IF NOT EXISTS announcements (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                title       TEXT NOT NULL,
                body        TEXT NOT NULL,
                type        TEXT DEFAULT 'info',
                active      INTEGER DEFAULT 1,
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS blog_posts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                slug        TEXT UNIQUE NOT NULL,
                title       TEXT NOT NULL,
                excerpt     TEXT NOT NULL,
                body        TEXT NOT NULL,
                cover       TEXT DEFAULT '',
                tags        TEXT DEFAULT '',
                published   INTEGER DEFAULT 0,
                views       INTEGER DEFAULT 0,
                created_at  TEXT DEFAULT (datetime('now')),
                updated_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS support_tickets (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_user_id  INTEGER NOT NULL,
                tg_username TEXT DEFAULT '',
                tg_name     TEXT DEFAULT '',
                email       TEXT DEFAULT '',
                status      TEXT DEFAULT 'open',
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS support_messages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id   INTEGER NOT NULL,
                from_admin  INTEGER DEFAULT 0,
                text        TEXT NOT NULL,
                created_at  TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (ticket_id) REFERENCES support_tickets(id)
            );

            CREATE TABLE IF NOT EXISTS password_resets (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                token       TEXT UNIQUE NOT NULL,
                expires_at  TEXT NOT NULL,
                used        INTEGER DEFAULT 0,
                created_at  TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(id)
            );

            -- Вход на сайте через deep-link в Telegram-бот (без popup-виджета
            -- Telegram, который показывает свой выбор аккаунта): сайт создаёт
            -- одноразовый код, бот подтверждает его после /start weblogin_<code>,
            -- сайт узнаёт об этом через polling.
            CREATE TABLE IF NOT EXISTS telegram_login_requests (
                code        TEXT PRIMARY KEY,
                status      TEXT DEFAULT 'pending',
                token       TEXT,
                email       TEXT,
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS community_messages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                text        TEXT NOT NULL,
                deleted     INTEGER DEFAULT 0,
                created_at  TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
        """)
        # Миграция: добавляем недостающие колонки в старые БД.
        # Uvicorn поднимает несколько worker-процессов, и все они выполняют
        # init_db() при старте почти одновременно — если колонки ещё нет,
        # несколько воркеров могут одновременно решить, что нужно добавить
        # её, и один из ALTER TABLE упадёт с "duplicate column name".
        # Оборачиваем в try/except, а не считаем гонку ошибкой.
        def _add_column(table: str, coldef: str):
            try:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {coldef}")
            except sqlite3.OperationalError as e:
                if "duplicate column name" not in str(e):
                    raise

        cols = [c[1] for c in db.execute("PRAGMA table_info(users)").fetchall()]
        if "bonus_days" not in cols:
            _add_column("users", "bonus_days INTEGER DEFAULT 0")
        if "ref_code" not in cols:
            _add_column("users", "ref_code TEXT")
        if "referred_by" not in cols:
            _add_column("users", "referred_by INTEGER")
        if "chat_nickname" not in cols:
            _add_column("users", "chat_nickname TEXT")
        if "longest_streak" not in cols:
            _add_column("users", "longest_streak INTEGER DEFAULT 0")
        if "telegram_id" not in cols:
            # Без UNIQUE — SQLite не позволяет добавить UNIQUE через ALTER TABLE
            # ADD COLUMN, уникальность проверяется в коде перед привязкой.
            _add_column("users", "telegram_id INTEGER")
        db.execute("CREATE INDEX IF NOT EXISTS idx_users_telegram_id ON users(telegram_id)")

        pcols = [c[1] for c in db.execute("PRAGMA table_info(payments)").fetchall()]
        if "promo_code" not in pcols:
            _add_column("payments", "promo_code TEXT")
        if "discount_pct" not in pcols:
            _add_column("payments", "discount_pct INTEGER DEFAULT 0")
        if "refund_requested" not in pcols:
            _add_column("payments", "refund_requested INTEGER DEFAULT 0")
        if "server_id" not in pcols:
            _add_column("payments", "server_id TEXT")

        promocols = [c[1] for c in db.execute("PRAGMA table_info(promo_codes)").fetchall()]
        if "bonus_days" not in promocols:
            _add_column("promo_codes", "bonus_days INTEGER DEFAULT 0")

        scols = [c[1] for c in db.execute("PRAGMA table_info(subscriptions)").fetchall()]
        if "device_limit" not in scols:
            _add_column("subscriptions", "device_limit INTEGER DEFAULT 1")
        if "server_id" not in scols:
            _add_column("subscriptions", "server_id TEXT")
        if "reminder_sent_days" not in scols:
            _add_column("subscriptions", "reminder_sent_days INTEGER")

        # Генерируем ref_code для существующих пользователей без него
        import secrets
        users_without_code = db.execute(
            "SELECT id FROM users WHERE ref_code IS NULL"
        ).fetchall()
        for u in users_without_code:
            code = secrets.token_hex(4)
            db.execute("UPDATE users SET ref_code=? WHERE id=?", (code, u["id"]))


# ── Status history ──────────────────────────────────────────────────────

def record_status_check(total_nodes: int, online_nodes: int, latency_ms: int):
    with get_db() as db:
        db.execute("""
            INSERT INTO status_checks (total_nodes, online_nodes, latency_ms)
            VALUES (?, ?, ?)
        """, (total_nodes, online_nodes, latency_ms))
        # Храним только последние 90 дней
        db.execute("""
            DELETE FROM status_checks
            WHERE checked_at < datetime('now', '-90 days')
        """)


def get_uptime_pct(hours: int = 24) -> float:
    """Процент проверок за период, где все ноды были онлайн."""
    with get_db() as db:
        rows = db.execute(f"""
            SELECT total_nodes, online_nodes FROM status_checks
            WHERE checked_at > datetime('now', '-{hours} hours')
        """).fetchall()
    if not rows:
        return 100.0
    ok = sum(1 for r in rows if r["total_nodes"] > 0 and r["online_nodes"] == r["total_nodes"])
    return round(ok / len(rows) * 100, 2)


def get_daily_uptime(days: int = 90) -> list[dict]:
    """Для каждого из последних N дней — был ли простой (для полоски аптайма)."""
    with get_db() as db:
        rows = db.execute(f"""
            SELECT
                DATE(checked_at) as day,
                MIN(CASE WHEN total_nodes > 0 AND online_nodes = total_nodes THEN 1 ELSE 0 END) as all_ok
            FROM status_checks
            WHERE checked_at > datetime('now', '-{days} days')
            GROUP BY DATE(checked_at)
            ORDER BY day ASC
        """).fetchall()
    return [{"day": r["day"], "ok": bool(r["all_ok"])} for r in rows]


def get_avg_latency(hours: int = 1) -> int:
    with get_db() as db:
        row = db.execute(f"""
            SELECT AVG(latency_ms) FROM status_checks
            WHERE checked_at > datetime('now', '-{hours} hours') AND latency_ms IS NOT NULL
        """).fetchone()
    return int(row[0]) if row[0] is not None else 0


# ── Trial abuse prevention ─────────────────────────────────────────────────

TRIAL_IP_LIMIT = 4   # сколько триалов разрешено с одного IP (семья/офис за одним роутером)


def trial_already_used(ip_hash: str, device_hash: str = None) -> bool:
    """
    Проверяет, можно ли выдать пробный период.

    Логика смягчена для семей и офисов за одним роутером (общий внешний IP):
    - Жёсткая блокировка по устройству (device_hash) — тот же человек/браузер
      не получит второй триал.
    - По IP разрешаем до TRIAL_IP_LIMIT активаций — несколько членов семьи
      могут попробовать сервис, но массовый абуз с одного адреса отсекается.
    """
    with get_db() as db:
        # 1) То же устройство уже брало триал — отказ (защита от повторного абуза)
        if device_hash:
            same_device = db.execute("""
                SELECT 1 FROM trial_fingerprints
                WHERE device_hash IS NOT NULL AND device_hash=?
                LIMIT 1
            """, (device_hash,)).fetchone()
            if same_device:
                return True

        # 2) Слишком много триалов с одного IP — вероятный массовый абуз
        ip_count = db.execute("""
            SELECT COUNT(*) FROM trial_fingerprints WHERE ip_hash=?
        """, (ip_hash,)).fetchone()[0]
        if ip_count >= TRIAL_IP_LIMIT:
            return True

    return False


def record_trial_fingerprint(ip_hash: str, device_hash: str, user_id: int):
    with get_db() as db:
        db.execute("""
            INSERT INTO trial_fingerprints (ip_hash, device_hash, user_id)
            VALUES (?, ?, ?)
        """, (ip_hash, device_hash, user_id))


# ── Аналитика ────────────────────────────────────────────────────────────────
def track_event(event: str, meta: str = None, ip_hash: str = None):
    """Записывает аналитическое событие. Не бросает исключений — аналитика
    не должна ломать основной поток."""
    try:
        with get_db() as db:
            db.execute(
                "INSERT INTO analytics_events (event, meta, ip_hash) VALUES (?, ?, ?)",
                (event, meta, ip_hash),
            )
    except Exception:
        pass


def get_analytics_summary(days: int = 30) -> dict:
    """Сводка по событиям за период для админ-панели."""
    with get_db() as db:
        since = f"datetime('now', '-{int(days)} days')"

        # Всего по типам событий за период
        rows = db.execute(f"""
            SELECT event, COUNT(*) AS cnt
            FROM analytics_events
            WHERE created_at >= {since}
            GROUP BY event
        """).fetchall()
        by_event = {r["event"]: r["cnt"] for r in rows}

        # Уникальные посетители (по ip_hash) за период
        uniq = db.execute(f"""
            SELECT COUNT(DISTINCT ip_hash) AS cnt
            FROM analytics_events
            WHERE event='visit' AND created_at >= {since} AND ip_hash IS NOT NULL
        """).fetchone()["cnt"]

        # Динамика по дням (визиты, регистрации, оплаты)
        daily = db.execute(f"""
            SELECT date(created_at) AS day, event, COUNT(*) AS cnt
            FROM analytics_events
            WHERE created_at >= {since}
              AND event IN ('visit','register','payment_success','trial_activated')
            GROUP BY day, event
            ORDER BY day
        """).fetchall()

        days_map = {}
        for r in daily:
            d = r["day"]
            days_map.setdefault(d, {"visit": 0, "register": 0,
                                    "payment_success": 0, "trial_activated": 0})
            days_map[d][r["event"]] = r["cnt"]

        timeline = [{"day": d, **v} for d, v in sorted(days_map.items())]

        # Визиты по источнику (meta вида "ref:tgads" — метка рекламной кампании
        # из query-параметра ?ref=... на лендинге). Пусто у органики.
        ref_rows = db.execute(f"""
            SELECT meta, COUNT(*) AS cnt
            FROM analytics_events
            WHERE event='visit' AND created_at >= {since}
              AND meta IS NOT NULL AND meta LIKE 'ref:%'
            GROUP BY meta
            ORDER BY cnt DESC
        """).fetchall()
        by_ref = [{"ref": r["meta"][4:], "visits": r["cnt"]} for r in ref_rows]

        # Воронка
        visits   = by_event.get("visit", 0)
        regs     = by_event.get("register", 0)
        trials   = by_event.get("trial_activated", 0)
        payments = by_event.get("payment_success", 0)

        return {
            "period_days":  days,
            "unique_visitors": uniq,
            "totals": {
                "visits":           visits,
                "registrations":    regs,
                "trials":           trials,
                "payments":         payments,
            },
            "funnel": {
                "visit_to_reg_pct":   round(regs / visits * 100, 1) if visits else 0,
                "reg_to_trial_pct":   round(trials / regs * 100, 1) if regs else 0,
                "reg_to_pay_pct":     round(payments / regs * 100, 1) if regs else 0,
            },
            "by_event": by_event,
            "timeline": timeline,
            "by_ref": by_ref,
        }
