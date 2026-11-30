# NEXALINK

Панель управления VPN-нодами на Xray, агент нод и сайт сервиса.
На этом коде работает бесплатный VPN [NEXALINK](https://nexalink.online);
Android-клиент — отдельный репозиторий [rezemix/nexalink-android](https://github.com/rezemix/nexalink-android).

- FastAPI + SQLite, один процесс, без Redis и Postgres
- агент на нодах — один файл на стандартной библиотеке Python
- протоколы: VLESS + WebSocket + TLS, VLESS + Reality, VLESS + XHTTP + TLS,
  Shadowsocks, Hysteria2
- цепочки нод: вход в одной стране, выход в другой; мост на Reality собирается сам
- бесплатная выдача доступа без регистрации (`POST /api/public/register`, лимит на IP)
- блокировка рекламы на нодах: собственный список из AdGuard DNS filter и RU AdList
  с белым списком крупных сервисов, пересобирается раз в сутки
- аудит злоупотреблений: дата-центры, перепродажа, поток регистраций
- 2FA (TOTP) для админки, fail2ban-пример в комплекте
- статистика: онлайн, активные пользователи, новые по источникам, трафик по нодам
- API пользователей и нод совместим с RemnaWave (см. ниже)

## Состав репозитория

```
nexalink-panel/
├── server/                 панель: FastAPI + SQLite
│   ├── app.py              точка входа
│   ├── core.py             сборка конфига ноды, учёт трафика, бэкапы, список рекламы
│   ├── api_users.py        /api/users… (формат RemnaWave)
│   ├── api_nodes.py        /api/nodes, /api/inbounds, /api/admin, 2FA
│   ├── api_agent.py        /api/agent/* для нод, /install/node.sh
│   ├── api_abuse.py        аудит злоупотреблений
│   ├── subscription.py     /sub/<shortUuid>[/base64|plain|singbox|clash|json]
│   ├── happ.py             профиль маршрутизации для Happ
│   ├── adlists.py          сборка списка блокировки рекламы
│   ├── protocols/          WS+TLS, Reality, XHTTP, gRPC, Hysteria2, Shadowsocks
│   └── static/             админка и вспомогательные страницы
├── agent/agent.py          агент ноды
├── site/                   сайт сервиса
│   ├── backend/            FastAPI: выдача доступа, кабинет, блог, чат, отзывы
│   └── frontend/           статические страницы
├── deploy/                 примеры systemd, nginx и fail2ban
└── docs/                   ARCHITECTURE.md — схема работы, API.md — описание API
```


## Совместимость с RemnaWave API

Пути и формат ответов повторяют RemnaWave, поэтому сайт и бот работают с панелью
без переписывания: меняются только `RW_URL` и `RW_TOKEN`. Все ответы завёрнуты в
конверт `{"response": …}`, авторизация — `Authorization: Bearer <token>`,
подходит как сессия админа (`s.…`), так и долгоживущий API-токен из `POST /api/tokens`.

| группа | что поддержано |
|---|---|
| пользователи | список с поиском и статусом, создание, изменение, удаление, поиск по логину и `shortUuid`, устройства HWID, массовый сброс трафика, действия `extend` / `enable` / `disable` / `reset-traffic` / `revoke` |
| ноды | список, создание, изменение, включение и выключение, смена токена, удаление, список протоколов |
| инбаунды | создание, изменение, удаление; протоколы WS+TLS, Reality, XHTTP, gRPC, Hysteria2, Shadowsocks; поля `listen_ip`, `link_address`, `exit_node`, `hidden`, `allowedUsers` |
| система | `GET /api/system/stats`, `GET /api/system/history?days=`, настройки панели |

Отличия от RemnaWave: нет сквадов (`activeInternalSquads` всегда пуст), нет биллинга
и платежей, статусы `LIMITED` и `EXPIRED` вычисляются из трафика и срока, а извне
выставляются только `ACTIVE` и `DISABLED`. Телеграм-поля и прочие необязательные поля
принимаются, но игнорируются — интеграция из-за них не падает.

Подробно: перечни эндпоинтов, поля ответов, поля настроек каждого протокола и примеры
`curl` — в [docs/API.md](docs/API.md).

## Как работает

```
клиент ──VLESS/WS/TLS──▶ вход (релей) ──VLESS/Reality──▶ выход ──▶ интернет
```

Панель хранит желаемое состояние, агент на ноде спрашивает его каждые несколько секунд
и применяет, если хеш изменился. Маршрутизация на релее fail-closed: трафик, который
не ушёл в цепочку, отбрасывается — иначе он выходил бы с адреса входа.

## Быстрый старт

### Панель

```bash
cd server
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

export PANEL_DATA=/var/lib/vpnpanel
export PANEL_PUBLIC_URL=http://127.0.0.1:8000
export ADMIN_USERNAME=admin
export ADMIN_PASSWORD='сложный-пароль'
uvicorn app:app --host 127.0.0.1 --port 8000
```

### Сайт

```bash
cd site/backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp ../../.env.example .env   # заполнить
uvicorn main:app --host 127.0.0.1 --port 8200
```

### Агент

```bash
install -m 0755 agent/agent.py /opt/vpnagent/agent.py
# /etc/vpnagent/agent.json: {"panel_url": "...", "token": "..."}
systemctl enable --now vpnagent
```

## Настройки

Всё, что секретно, читается из окружения — в коде значений по умолчанию нет.
Список переменных с пояснениями: [.env.example](.env.example).

| переменная | смысл |
|---|---|
| `PANEL_DATA` | каталог с базой SQLite |
| `PANEL_PUBLIC_URL` | адрес панели, из него строятся подписки |
| `SUB_PUBLIC_URL` | отдельный адрес подписок |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | первый админ при пустой базе |
| `TRUSTED_PROXIES` | прокси, которым доверяем `X-Real-IP` |
| `OUR_EXITS` | адреса выходных нод, исключаются из аудита |

## Безопасность

- `.env`, база, бэкапы и медиа не хранятся в репозитории.
- Панель слушает localhost, наружу — только через nginx; для админки включите TOTP
  и fail2ban (примеры в `deploy/`).
- Пароли пользователей не хранятся в открытом виде.
- В репозитории нет реальных адресов серверов и учётных данных.

## Лицензия

GNU General Public License v3.0 — см. [LICENSE](LICENSE).
