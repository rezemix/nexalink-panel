# API

Панель отдаёт JSON по путям, совместимым с RemnaWave, поэтому сайт и бот работают
с ней без переписывания: достаточно поменять `RW_URL` и `RW_TOKEN`.

## Аутентификация

Заголовок `Authorization: Bearer <token>`. Подходят два вида токенов:

| токен | откуда | срок |
|---|---|---|
| сессия админа `s.…` | `POST /api/admin/login` | 72 часа |
| API-токен `…` (без префикса) | `POST /api/tokens` (нужна сессия админа) | бессрочно, отзывается вручную |

Все ответы завёрнуты в конверт RemnaWave:

```json
{ "response": { ... } }
```

Ошибки — обычный HTTP-код плюс `{"detail": "текст"}`.

## Пользователи

| метод | путь | назначение |
|---|---|---|
| GET | `/api/users?start=0&size=50&search=&status=` | список, постранично |
| POST | `/api/users` | создать |
| PATCH | `/api/users` | изменить по `uuid` или `username` |
| GET | `/api/users/{uuid}` | один пользователь |
| GET | `/api/users/by-username/{username}` | по логину |
| GET | `/api/users/by-short-uuid/{shortUuid}` | по короткому идентификатору |
| DELETE | `/api/users/{uuid}` | удалить |
| POST | `/api/users/{uuid}/actions/{action}` | `extend`, `enable`, `disable`, `reset-traffic`, `revoke` |
| POST | `/api/users/bulk/reset-traffic` | сбросить трафик пачке (`{"uuids": [...]}`) |
| GET | `/api/hwid/devices/{uuid}` | устройства пользователя |
| POST | `/api/hwid/devices/delete` | отвязать устройство |

Обязательные поля при создании: `username` (3–36 символов, латиница, цифры, `_`, `-`)
и `expireAt`. Остальное — по желанию.

Поля пользователя в ответе и что они значат:

| поле | смысл |
|---|---|
| `uuid`, `shortUuid` | идентификаторы; `shortUuid` — часть адреса подписки |
| `username` | логин |
| `status` | `ACTIVE` или `DISABLED`; `LIMITED` и `EXPIRED` вычисляются по трафику и сроку |
| `expireAt` | дата окончания, ISO 8601 |
| `trafficLimitBytes` | лимит трафика, 0 — без лимита |
| `trafficLimitStrategy` | `NO_RESET`, `DAY`, `WEEK`, `MONTH` |
| `usedTrafficBytes` | израсходовано в текущем периоде |
| `lifetimeUsedTrafficBytes` | израсходовано всего |
| `userTraffic.onlineAt` | последняя активность |
| `hwidDeviceLimit` | лимит устройств, `null` — как в настройках панели |
| `subscriptionUrl` | готовая ссылка подписки |
| `description` | свободный текст; при блокировке аудитом начинается с `blocked:` |
| `isOnline` | активность за последние 3 минуты |
| `activeInternalSquads` | всегда пустой массив — сквадов нет |

Принятые, но не сохраняемые поля RemnaWave (`email`, `telegramId`, `tag` и подобные)
молча игнорируются, чтобы интеграция не падала.

## Ноды

| метод | путь | назначение |
|---|---|---|
| GET | `/api/nodes` | список нод |
| POST | `/api/nodes` | создать: `name`, `address`, `countryCode` |
| GET | `/api/nodes/{uuid}` | одна нода |
| PATCH | `/api/nodes/{uuid}` | переименовать, сменить адрес и страну |
| POST | `/api/nodes/{uuid}/actions/{action}` | `enable`, `disable`, `rotate-token` |
| DELETE | `/api/nodes/{uuid}` | удалить |
| GET | `/api/protocols` | доступные протоколы и их поля |

Полезные поля ответа: `isNodeOnline` (агент на связи), `isSynced` (применён ли
текущий конфиг), `isDisabled`, `xrayVersion`, `agentVersion`, `usersOnline`,
`trafficUsedBytes`, `trafficTodayBytes`, `sysStats` (CPU, память, диск), `inbounds`.

## Инбаунды

| метод | путь |
|---|---|
| POST | `/api/nodes/{node_uuid}/inbounds` |
| PATCH | `/api/inbounds/{uuid}` |
| DELETE | `/api/inbounds/{uuid}` |

Тело создания: `protocol`, `port`, `remark`, `settings`. Порт уникален в пределах ноды.

Протоколы и их поля:

| протокол | поля `settings` |
|---|---|
| `vless_ws_tls` | `domain`, `path`, `fingerprint`, `cdn_domain`, `listen_ip`, `link_address`, `exit_node` |
| `vless_reality` | `sni`, `dest`, `flow`, `fingerprint`, `listen_ip`, `link_address`, `exit_node` |
| `vless_xhttp_tls` | `domain`, `path`, `mode`, `fingerprint`, `cdn_domain`, `uplink_get`, `exit_node` |
| `vless_grpc_tls` | `domain`, `path` (service name), `fingerprint`, `cdn_domain`, `exit_node` |
| `hysteria2` | `domain`, `sni`, `up_mbps`, `down_mbps`, `exit_socks` |
| `shadowsocks` | `method` |

Отдельно у любого инбаунда: `enabled`, `hidden` (не показывать в подписке),
`allowedUsers` (белый список UUID).

Если у инбаунда задан `exit_node`, трафик уходит в цепочку на эту ноду, а на релее
действует правило fail-closed: без доступного выхода вход не поднимается вовсе.

## Система

| путь | что отдаёт |
|---|---|
| `GET /api/system/stats` | счётчики по статусам, ноды, трафик |
| `GET /api/system/history?days=30` | дневная история трафика |
| `GET /api/settings` | настройки панели (лимиты, реклама, статистика) |
| `PATCH /api/settings` | изменить настройки (нужна сессия админа) |
| `POST /api/settings/adlists/refresh` | пересобрать список блокировки рекламы |

## Подписки

Это не RemnaWave-путь, но именно сюда ходят клиенты:

```
GET /sub/{shortUuid}            обычная подписка (base64)
GET /sub/{shortUuid}/plain      построчно
GET /sub/{shortUuid}/singbox    JSON для sing-box
GET /sub/{shortUuid}/clash      YAML для Clash
GET /sub/{shortUuid}/json       структурированный список
```

Заголовки: `subscription-userinfo` (трафик и срок), `profile-title`, `profile-update-interval`,
для Happ — `routing` с профилем маршрутизации (`happ://routing/add/…`).

## Чем это отличается от RemnaWave

- **Сквадов нет.** `activeInternalSquads` всегда пустой; разграничение — через
  `allowedUsers` на инбаунде.
- **Нет биллинга и платежей.** Продление — вручную или через `actions/extend`.
- **Статусы `LIMITED`/`EXPIRED` вычисляются** из трафика и срока; извне выставляется
  только `ACTIVE` или `DISABLED`.
- **Нет телеграм-полей пользователя** — бот сайта держит их у себя.
- **Нет истории переименований и аудита RemnaWave** — свой журнал в `abuse_actions`.
- **Одна база SQLite** вместо Postgres: проще ставить, но нет горизонтального масштабирования.

## Пример

```bash
TOKEN=...                                   # API-токен из /api/tokens
curl -s -H "Authorization: Bearer $TOKEN" https://panel.example.com/api/users?size=1

curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     https://panel.example.com/api/users \
     -d '{"username":"demo","expireAt":"2027-01-01T00:00:00Z","trafficLimitBytes":0}'
```
