# 🚗 Putevka Bot — Telegram-бот учёта путевых листов

Бот помогает **водителям** вносить данные по смене, а **администратору** — контролировать
расход топлива. Считает **накопительно за календарный месяц**: пробег с начала месяца,
нормативный расход с начала месяца, расчётный показатель и физический остаток в баке.

Стек: **Python 3.11+ · aiogram 3.x · SQLite (aiosqlite) · python-dotenv · pytest**.

---

## 1. Возможности

**Водитель**

| Действие | Команда | Кнопка |
|---|---|---|
| Приветствие и главное меню | `/start` | — |
| Новая смена (пошаговый ввод) | `/new_trip` | «🚗 Новая смена» |
| Последние смены + итоги месяца | `/my_trips` | «📊 Мои смены» |
| Текущий расчёт за месяц | `/current` | «📌 Текущий расчёт» |
| ⚠️ `/balance` — устаревший алиас `/current` (бот отвечает «Команда устарела, используйте /current») | `/balance` | — |
| Справка | `/help` | — |
| Отменить текущий ввод | `/cancel` | «🚫 Отмена» |

**Администратор** (только один пользователь, `ADMIN_TELEGRAM_ID`)

| Действие | Команда | Кнопка |
|---|---|---|
| Админ-панель | `/admin` | «⚙️ Админ-панель» |
| Статистика по всем водителям | `/stats` | «📈 Статистика» |
| Экспорт всех смен в CSV | `/export` | «📤 Экспорт CSV» |
| Список водителей и число смен | `/drivers` | «👥 Список водителей» |
| Изменить данные месяца (показания и остаток на начало месяца) | `/set_balance` | «✏️ Изменить данные месяца» |

Администратор может пользоваться и функциями водителя.

---

## 2. Структура проекта

```
putevka/
├── app/
│   ├── main.py                 # точка входа: python -m app.main
│   ├── bot.py                  # сборка Bot/Dispatcher, команды меню Telegram
│   ├── config.py               # Config + load_config (только из окружения/.env)
│   ├── constants.py            # роли, тексты кнопок, команды, префиксы callback
│   ├── exceptions.py           # AppError / ValidationError / AccessDeniedError ...
│   ├── health.py               # HealthMonitor: пульс в data/health.heartbeat (stdlib)
│   ├── db/
│   │   ├── database.py         # Database (протокол), SqliteDatabase, PostgresDatabase
│   │   ├── schema.py           # DDL + различия диалектов + '? → $n'
│   │   └── repositories/       # users.py, month_data.py, trips.py (async)
│   │                           # balances.py — ДЕПРЕКЕЙТ-алиас month_data
│   ├── models/domain.py        # dataclass-модели: UserAccount, Trip, MonthTotals...
│   ├── services/
│   │   ├── calculation.py      # формулы (чистые функции, Decimal)
│   │   ├── validation.py       # разбор чисел «120,5» / «120.5» + правила полей
│   │   ├── trip_service.py     # логика смены: черновик → сохранение → отчёт
│   │   ├── admin_service.py    # статистика, экспорт, правка остатка (+ guard роли)
│   │   ├── export.py           # CSV (utf-8-sig, разделитель «;»)
│   │   ├── reports.py          # все тексты интерфейса (HTML)
│   │   ├── clock.py            # часовая поясная база «текущего месяца»
│   │   └── container.py        # Services — DI-контейнер
│   ├── handlers/
│   │   ├── common.py           # /start, /help, /cancel
│   │   ├── driver.py           # wizard новой смены, /my_trips, /current (+ /balance)
│   │   ├── admin.py            # админ-панель и её экраны
│   │   └── guards.py           # «Недостаточно прав» + fallback-ответы
│   ├── middlewares/            # services, role, throttling, errors
│   ├── keyboards/              # reply.py (главное меню), inline.py (панель/подтверждение)
│   ├── filters/roles.py        # IsAdmin / IsDriver
│   └── states/fsm.py           # NewTripStates, AdminBalanceStates
├── migrations/                 # идемпотентная миграция 001 (runner: python -m migrations)
├── tests/                      # 314 pytest-теста, без обращения к Telegram API
├── data/                       # putevka.db + health.heartbeat (создаются автоматически)
├── requirements.txt
├── requirements-dev.txt
├── .env.example
├── Dockerfile
├── docker-compose.yml
└── pytest.ini
```

---

## 3. Быстрый старт

```bash
# 1. Виртуальное окружение
python -m venv venv
venv\Scripts\activate            # Windows
# source venv/bin/activate       # Linux / macOS

# 2. Зависимости
pip install -r requirements.txt

# 3. Настройки
copy .env.example .env           # Windows;  cp .env.example .env  — Linux/macOS
#   заполнить TELEGRAM_BOT_TOKEN и ADMIN_TELEGRAM_ID

# 4. Запуск
python -m app.main
```

Бот сам создаст `data/putevka.db` и таблицы. Остановка — `Ctrl+C`.

### Переменные окружения

| Переменная | Обязательно | По умолчанию | Назначение |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | ✅ | — | токен от [@BotFather](https://t.me/BotFather) |
| `ADMIN_TELEGRAM_ID` | ✅ | — | числовой Telegram ID единственного администратора |
| `DB_BACKEND` | ➖ | `sqlite` | `sqlite` или `postgres` |
| `DB_PATH` | ➖ | `data/putevka.db` | путь к файлу SQLite |
| `DATABASE_URL` | при postgres | — | `postgresql://user:pass@host:5432/db` |
| `TIMEZONE` | ➖ | `Europe/Moscow` | от неё зависят «текущий месяц» и дата смены |
| `LOG_LEVEL` | ➖ | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `THROTTLE_LIMIT`, `THROTTLE_PERIOD` | ➖ | `25`, `5.0` | антифлуд: сообщений за период на пользователя (`0` — выключить) |

---

## 4. Как получить ADMIN_TELEGRAM_ID

1. Создайте бота у [@BotFather](https://t.me/BotFather) (`/newbot`) и скопируйте токен в `TELEGRAM_BOT_TOKEN`.
2. Узнайте свой числов́ой Telegram ID любым способом:
   * напишите [@userinfobot](https://t.me/userinfobot) — он ответит `Id: 123456789`;
   * или [@getmyid_bot](https://t.me/getmyid_bot);
   * или запустите бота на пару минут и посмотрите лог: при первом вашем сообщении
     бот пишет в БД запись с ролью `driver`, а в логе видно `Старт: пользователь <ID>, роль driver`
     (затем поставьте `ADMIN_TELEGRAM_ID` и перезапустите — роль станет `admin`).
3. Пропишите `ADMIN_TELEGRAM_ID=123456789` в `.env` и **перезапустите** бота.

Роль пересчитывается при каждом обращении: если ID администратора поменяли в `.env`,
новый админ получает права после перезапуска, а старый снова становится водителем.

---

## 5. Как считает бот

Данные месяца (`odometer_start`, `start_balance`) вводятся **один раз за месяц**, смена —
только показания на конец, расход на 100 км и полученное топливо.

Накопительно за календарный месяц (`YYYY-MM` по `TIMEZONE`):

```
пробег_с_начала_месяца      = показания_на_конец_смены − показания_на_начало_месяца
нормативный_расход_месяца   = пробег_с_начала_месяца × расход_на_100_км ÷ 100
получено_за_месяц           = Σ received_fuel по сменам месяца (нарастающим итогом)
расчётный_показатель        = нормативный_расход_месяца − получено_за_месяц − остаток_на_начало_месяца
физический_остаток_в_баке   = остаток_на_начало_месяца + получено_за_месяц − нормативный_расход_месяца
```

**Инвариант:** `расчётный_показатель = −физический_остаток_в_баке`.

**Единый источник истины для `получено_за_месяц`** — `SUM(received_fuel)` по сменам
месяца (`TripsRepository.received_month_total`). Колонка `trips.received_fuel_month_total` —
это снимок на момент смены (для истории и CSV), в расчёте она не участвует: и экран
подтверждения (`preview`), и сохранение (`save`) берут значение из SUM.
`project_month_totals(..., previous_total=...)` принимает именно его.
**Deprecated:** вызов `project_month_totals` без `previous_total` (итог берётся из кэша
последней смены) оставлен только для обратной совместимости существующих вызовов и тестов;
новый код обязан передавать `previous_total` из SUM.

Семантика знака:

* `расчётный_показатель > 0` — возможен **перерасход или ошибка в данных**;
* `расчётный_показатель < 0` — топливо ещё есть (физический остаток в баке положительный);
* `расчётный_показатель = 0` — расходылись ровно по нормативу.

⚠️ **Расход на 100 км берётся из ТЕКУЩЕЙ смены** и применяется ко всему пробегу месяца
(осознанное требование: расход не усредняется по сменам).

Точность: **все литровые величины — 3 знака**, пробег (показания спидометра, пробег с начала
месяца) и расход на 100 км — **2 знака** (`Decimal` + `ROUND_HALF_UP`, без float-погрешностей).
Инвариант `расчётный_показатель = −физический_остаток` при этом сохраняется: обе величины
округляются с одинаковой точностью.
Если `расчётный_показатель > 0`, бот добавляет в отчёт строку
`⚠️ Возможен перерасход или ошибка в данных`, пишет `WARNING` в лог, но смену **сохраняет**
(блокировка ввода не предусмотрена).

### Пример (числа из ТЗ)

Показания на начало месяца `12 400` км, остаток в баке `20` л, расход `10` л/100 км.

| Смена | На конец, км | Пробег с начала месяца | Норматив | Получено за смену | Получено за месяц | Расчётный показатель | Физический остаток |
|---|---|---|---|---|---|---|---|
| 1 | 12 450 | 50 км | 5,000 л | 5 л | 5,000 л | 5 − 5 − 20 = **−20,000 л** | 20,000 л |
| 2 | 12 530 | 130 км | 13,000 л | 3 л | 8,000 л | 13 − 8 − 20 = **−15,000 л** | 15,000 л |

Если бы остаток на начало месяца был `5` л, а получено за месяц `5` л, то
`13 − 5 − 5 = +3` л — бот показал бы предупреждение о перерасходе.

### Пошаговый ввод смены

1. `🔢 Показания спидометра на начало месяца, км` — **только если** за текущий месяц данные ещё не заданы.
2. `⛽ Остаток топлива в баке на начало месяца <месяц>, л` — там же, только при первом вводе месяца.
3. `🔢 Показания спидометра на конец смены, км` (не меньше показаний начала месяца).
4. `⛽ Расход топлива на 100 км, л` (больше нуля, применяется ко всему пробегу месяца).
5. `🛢 Общее количество полученного топлива за смену, л` (если не получали — `0`).
6. Сводка (все показатели месяца + расчётный показатель + физический остаток) и кнопки
   `✅ Подтвердить`, `✏️ Изменить`, `🚫 Отмена`.
7. После подтверждения — отчёт по смене: дата и время, показания на конец смены,
   пробег с начала месяца, расход на 100 км (из текущей смены), нормативный расход с начала
   месяца, получено за смену, получено за месяц (нарастающим итогом), остаток на начало месяца,
   расчётный показатель, физический остаток в баке (справочно) и, при `расчётный_показатель > 0`,
   предупреждение о перерасходе.

### Валидация

* принимаются и точка, и запятая (`120.5` и `120,5`), пробелы (в т. ч. неразрывные) игнорируются;
* спидометр ≥ 0; конец ≥ начало (иначе ошибка и повторный вопрос **только по этому полю**);
* расход на 100 км > 0; полученное топливо ≥ 0; остаток на начало месяца ≥ 0;
* ошибка не сбрасывает диалог: FSM остаётся на текущем шаге;
* `✏️ Изменить` открывает список полей — меняется одно поле, затем снова показывается сводка;
* после сохранения смены данные месяца (`odometer_start`, `start_balance`) водителю недоступны —
  их правит только администратор через «Изменить данные месяца».

### Отчёт по смене (что показывает бот)

```
✅ Смена сохранена
🗓 Дата и время: 10.05.2026 08:30
🔢 Показания на конец смены: 12 530,00 км
🛣 Пробег с начала месяца: 130,00 км
⛽ Расход на 100 км (из текущей смены): 10,00 л
📐 Нормативный расход с начала месяца: 13,000 л
🛢 Получено топлива за смену: 3,000 л
🛢 Получено топлива за месяц (нарастающим итогом): 8,000 л
⛽ Остаток на начало месяца: 20,000 л
📌 Расчётный показатель: -15,000 л
🧮 Физический остаток в баке (справочно): 15,000 л
```

Если `расчётный_показатель > 0`, последней строкой добавляется
`⚠️ Возможен перерасход или ошибка в данных`.

### CSV-экспорт

Разделитель — `;`, кодировка — `utf-8-sig` (с BOM), дата — `дд.мм.гггг чч:мм`,
числа — с точкой как десятичным разделителем: литровые колонки с **3 знаками**,
километровые и `расход_на_100км_л` — с **2 знаками**. Колонки (в этом порядке):

```
user_id; username; дата; показания_на_конец_смены_км; пробег_с_начала_месяца_км;
расход_на_100км_л; нормативный_расход_с_начала_месяца_л; получено_за_смену_л;
получено_за_месяц_нарастающим_итогом_л; расчётный_показатель_л; физический_остаток_л
```

Из выгрузки убраны колонки старой модели: `пробег_км`, `нормативный_расход_л`,
`остаток_на_конец_л`, `получено_л` (последняя переименована в `получено_за_смену_л`).

---

## 6. Роли и безопасность (три уровня)

1. **`RoleMiddleware`** — регистрирует пользователя при первом сообщении
   (`role=driver`, при совпадении с `ADMIN_TELEGRAM_ID` — `admin`) и кладёт
   `account`, `role`, `is_admin` в контекст хэндлера.
2. **Фильтры `IsAdmin` / `IsDriver`** — каждый админ-хэндлер зарегистрирован с `IsAdmin`,
   а в `guards.py` есть встречные хэндлеры с `~IsAdmin` на админ-команды
   (`/admin`, `/stats`, `/export`, `/drivers`, `/set_balance`), кнопку «⚙️ Админ-панель»
   и callback-префикс `admin:`. Водитель получает **«⛔ Недостаточно прав»**,
   попытка пишется в лог (`WARNING`).
3. **`require_admin()` в `AdminService`** — даже при ошибке в хэндлере админ-методы
   бросают `AccessDeniedError` (тест `test_admin_service_blocks_every_method_for_driver`).

Дополнительно: у водителя в Reply-клавиатуре нет кнопки «Админ-панель»; запросы фильтруются
по `user_id` (`/my_trips`, `/current` — только свои смены); `ErrorNotifyMiddleware` логирует
traceback и не раскрывает внутренности; `ThrottlingMiddleware` ограничивает частоту сообщений;
бот отвечает только в личных сообщениях (корневой фильтр `dp.message.filter`).

---

## 7. Тесты

```bash
pip install -r requirements-dev.txt
python -m pytest                 # все тесты (314)
python -m pytest -v              # с именами
python -m pytest tests/test_calculation.py -v
```

Что покрыто (требования раздела «ТЕСТЫ»):

| Требование | Файл / тест |
|---|---|
| расчёт пробега с начала месяца | `test_calculation.py::test_distance_from_month_start_*` |
| нормативный расход с начала месяца | `test_calculation.py::test_norm_from_month_start_*`, `test_norm_uses_current_trip_rate_over_whole_month_distance` |
| получено за месяц (нарастающий итог) | `test_calculation.py::test_received_month_total_accumulates`, `test_trips_repository.py::test_received_month_total_sums_trips_of_month` |
| расчётный показатель по формуле ТЗ | `test_calculation.py::test_calc_indicator_follows_spec_formula`, `test_positive_indicator_means_overuse`, `test_negative_indicator_means_fuel_left_in_tank` |
| инвариант `расчётный_показатель = −физический_остаток` | `test_calculation.py::test_invariant_indicator_equals_negative_physical`, `test_trip_service.py::test_saved_trip_keeps_spec_invariant`, `test_export.py::test_csv_row_invariant_indicator_negative_physical` |
| предупреждение при `расчётный_показатель > 0` (+ WARNING в лог, сохранение не блокируется) | `test_trip_service.py::test_overuse_warns_but_saves`, `test_config_and_reports.py::test_trip_report_text_warns_on_positive_indicator`, `test_flow_integration.py::test_overuse_shows_warning_but_saves` |
| строки отчёта по смене | `test_config_and_reports.py::test_trip_report_text_shows_all_required_lines`, `test_flow_integration.py::test_report_after_save_shows_all_spec_lines` |
| `/current` и `/balance`-алиас с уведомлением | `test_config_and_reports.py::test_current_text_*`, `test_balance_text_is_alias_of_current`, `test_balance_deprecated_notice_mentions_current`, `test_flow_integration.py::test_help_and_cancel`, `test_bot_wiring.py::test_driver_commands_declared` |
| правка данных месяца без смен (пункт G) | `test_admin_service.py::test_set_start_balance_without_trips`, `test_flow_integration.py::test_admin_edit_month_data_without_trips_answers_clearly` |
| пересчёт при правке `start_balance` (новая смена не создаётся, обновляется последняя) | `test_admin_service.py::test_set_start_balance_recalculates_last_trip`, `test_flow_integration.py::test_admin_edit_balance_flow_end_to_end`, `test_trips_repository.py::test_update_month_snapshot_rewrites_cumulative_fields` |
| валидация «конец < начало месяца» | `test_validation.py::test_end_odometer_less_than_start_is_error`, `test_flow_integration.py::test_invalid_end_odometer_reasks_only_that_step` |
| CSV по ТЗ | `test_export.py::test_csv_headers_match_spec`, `test_csv_row_values`, `test_export_bytes_has_utf8_bom_and_semicolon` |
| водитель не получает доступ к админ-функциям | `test_access_roles.py` (фильтры, `require_admin`, все методы `AdminService`, наличие `IsAdmin` на хэндлерах, клавиатуры), `test_flow_integration.py::test_driver_cannot_use_admin_commands` |
| гонка при параллельном сохранении смен одного месяца (нарастающий итог не теряется) | `test_concurrency.py::test_two_parallel_trips_keep_cumulative_total`, `test_ten_parallel_trips_converge` |
| блокировка по ключу `(user_id, year_month)`, а не на всю БД | `test_concurrency.py::test_month_lock_is_per_key_not_global`, `test_other_driver_is_not_blocked_by_held_key_lock` |
| единый источник `получено_за_месяц` (SUM, а не кэш смены) | `test_concurrency.py::test_preview_and_save_use_single_source_of_truth`, `test_failed_save_rolls_back_month_data` |
| точность: литры — 3 знака, пробег и расход — 2 знака (инвариант сохраняется) | `test_calculation.py::test_norm_keeps_three_signs`, `test_round3d_rounds_half_up_to_three_signs`, `test_distance_stays_two_signs`, `test_invariant_holds_with_three_signs`, `test_config_and_reports.py::test_trip_report_litres_three_signs_km_two`, `test_export.py::test_csv_km_columns_two_signs_litre_columns_three`, `test_trips_repository.py::test_add_trip_keeps_three_signs_for_litres`, `test_validation.py::test_received_fuel_keeps_three_signs` |
| пограничный `расчётный_показатель = 0,004 л` даёт предупреждение (на 2 знаках его бы не было) | `test_calculation.py::test_small_positive_indicator_still_warns`, `test_trip_service.py::test_boundary_indicator_004_warns`, `test_admin_service.py::test_set_month_data_three_sign_boundary_keeps_warning` |
| пульс живости: heartbeat пишется, устаревает при ошибках и гасится при остановке | `test_health.py::test_start_writes_initial_heartbeat`, `test_failed_check_does_not_update_heartbeat`, `test_timeout_handled_as_failure`, `test_run_loop_stops_on_cancel`, `test_write_heartbeat_handles_unwritable_path`, `test_run_starts_and_stops_monitor` |

Тесты **не обращаются к Telegram API**: `RecordingSession` пишет вызовы Bot API в список,
а autouse-фикстура `_no_network` блокирует реальные HTTP-запросы.

Файлы: `test_calculation.py`, `test_validation.py`, `test_access_roles.py`,
`test_flow_integration.py`, `test_trip_service.py`, `test_admin_service.py`,
`test_repositories.py`, `test_trips_repository.py`, `test_export.py`,
`test_concurrency.py`, `test_config_and_reports.py`, `test_middlewares.py`,
`test_bot_wiring.py`, `conftest.py`.

---

## 8. Запуск в Docker

```bash
cp .env.example .env && nano .env
docker compose up -d --build
docker compose logs -f bot
```

Файл SQLite лежит в томе `./data`. Для PostgreSQL раскомментируйте сервис `postgres`
в `docker-compose.yml` и задайте `DB_BACKEND=postgres`,
`DATABASE_URL=postgresql://putevka:putevka@postgres:5432/putevka`.

---

## 9. Схема БД

```sql
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id BIGINT NOT NULL UNIQUE,
    username TEXT,
    first_name TEXT,
    role TEXT NOT NULL DEFAULT 'driver',
    created_at TEXT NOT NULL
);

CREATE TABLE month_data (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    year_month TEXT NOT NULL,
    odometer_start REAL NOT NULL DEFAULT 0,   -- показания спидометра на начало месяца
    start_balance REAL NOT NULL,              -- остаток топлива в баке на начало месяца
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (user_id, year_month)
);

CREATE TABLE trips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    year_month TEXT NOT NULL,
    odometer_end REAL NOT NULL,                        -- введённые показания смены
    distance_from_month_start REAL NOT NULL,           -- пробег с начала месяца
    fuel_per_100km REAL NOT NULL,                      -- расход текущей смены
    norm_consumption_from_month_start REAL NOT NULL,   -- норматив с начала месяца
    received_fuel REAL NOT NULL,                       -- получено за смену
    received_fuel_month_total REAL NOT NULL,           -- получено за месяц (нарастающе)
    calc_indicator REAL NOT NULL,                      -- расчётный показатель
    physical_remaining REAL NOT NULL                   -- физический остаток в баке
);
```

Индексы: `users(role)`, `month_data(user_id)`, `month_data(year_month)`,
`month_data(user_id, year_month) UNIQUE`, `trips(user_id)`, `trips(year_month)`,
`trips(user_id, year_month)`, `trips(created_at)`.

Показатели месяца в `trips` — **кэш на момент смены**: при правке данных месяца
администратором пересчитывается только последняя смена месяца
(`TripsRepository.update_month_snapshot`).

### Атомарность записи смены (`TripsRepository.month_write`)

Цепочка «SUM месяца → INSERT смены» выполняется под блокировкой по ключу
`(user_id, year_month)` и внутри транзакции БД, иначе две параллельные смены одного
месяца теряют нарастающий итог (обе прочитали одно и то же значение SUM).

* **SQLite:** `BEGIN IMMEDIATE … COMMIT` на общем соединении. На время этой секции
  записи сериализуются процессным write-lock'ом — **разные водители ждут друг друга
  на время записи (доли миллисекунды), но не на всё время `save()`**. Причина
  транспортная: `aiosqlite`-соединение одно на процесс, вторая одновременная
  транзакция на нём дала бы `cannot start a transaction within a transaction`.
* **PostgreSQL:** process-wide lock не используется — соединение из пула,
  `conn.transaction()` плюс `SELECT … FOR UPDATE` строки `month_data`
  (`MonthDataRepository.lock_for_write`, при отсутствии строки —
  `INSERT … ON CONFLICT (user_id, year_month) DO NOTHING` и повторный `FOR UPDATE`).
  Конфликтуют только одинаковые `(user_id, year_month)`.

Ошибка внутри блока (например, показания конца меньше начала месяца) откатывает и
смену, и созданную строку `month_data`.

---

## 9.1. Миграция схемы (001)

Старая схема (`month_balances` + «посменные» `trips`) переводится накопительной
идемпотентной миграцией — можно запускать и поверх живой БД, и повторно:

```bash
python -m migrations status        # какие миграции применены / ожидаются
python -m migrations migrate       # применить недостающие (идемпотентно)
python -m migrations rollback 000  # откат к старой схеме (сделайте копию файла БД!)
```

Свежая база создаётся ботом сразу по новой схеме (`init_schema`), миграция нужна только
для БД, созданной до перехода на накопительную модель.

Что делает `migrations/001_month_data_and_trips.py`:

1. `month_balances` → `month_data`: добавляет `odometer_start` и `created_at`, переносит строки,
   для существующих месяцев восстанавливает одометр как `MIN(start_odometer)` по сменам месяца;
2. пересобирает `trips` на накопительные поля и пересчитывает показатели по тем же
   функциям, что и сервисы (`app.services.calculation.month_snapshots`) — единый источник формул;
3. удаляет устаревшие колонки (`start_odometer`, `end_odometer`, `distance`, `norm_consumption`,
   `month_start_balance`, `remaining_fuel_end`).

Неконсистентные исторические строки (одометр конца меньше начала, расход ≤ 0) миграцию
не роняют: пробег и норматив такой смены берутся равными 0, событие пишется в лог.

---

## 10. Переход на PostgreSQL

Слой данных изолирован: репозитории пишут SQL только с плейсхолдерами `?`, читают колонки
по имени (`row["id"]`) и используют `INSERT ... ON CONFLICT (user_id, year_month) DO UPDATE`
— одинаково в SQLite ≥ 3.24 и PostgreSQL.

1. `pip install asyncpg` (можно добавить в `requirements.txt`).
2. В `.env`: `DB_BACKEND=postgres`, `DATABASE_URL=postgresql://user:pass@host:5432/db`.
3. Запустите бота: `PostgresDatabase.connect()` создаст пул, `init_schema()` выполнит
   PostgreSQL-вариант DDL (`BIGSERIAL PRIMARY KEY`, `DOUBLE PRECISION`),
   а `app/db/schema.py::translate_placeholders` превратит `?` в `$1, $2, …`.

Логика репозиториев не меняется. Проверяется тестами
`test_postgres_schema_uses_bigserial` и `test_placeholder_translation_for_postgres`.
Ограничение: вариант PostgreSQL не прогонялся на живой базе (нет экземпляра в CI) —
проверьте его на dev-сервере перед продакшеном.

Перенос данных: `sqlite3 data/putevka.db .dump > dump.sql`, поправить типы колонок, импортировать в `psql`.

---

## 11. Логи

Логи идут в stdout (`LOG_LEVEL` в `.env`). Полезные записи:

* `Старт: пользователь <ID>, роль driver|admin` — регистрация пользователей;
* `Записаны данные месяца: user_id=… YYYY-MM odometer_start=… км start_balance=… л`;
* `Смена сохранена: user_id=… trip_id=… пробег_с_начала_месяца=… км норматив=… л получено_за_месяц=… л расчётный_показатель=… л`;
* `Возможен перерасход или ошибка в данных: user_id=… trip_id=… YYYY-MM расчётный_показатель=… л (норматив=…, получено=…, остаток=…)` (`WARNING`);
* `ADMIN ACTION: …` (`WARNING`) — экспорт CSV и изменение данных месяца (со старым и новым значением и числом пересчитанных смен);
* `ACCESS DENIED: пользователь … вызвал админ-команду …` (`WARNING`);
* `Ошибка при обработке Message` + traceback (`ERROR`);
* `health-monitor запущен: interval=60 с, timeout=15.0 с, max_failures=3, файл=data/health.heartbeat` (`INFO`);
* `health: getMe не удался (N/M): <ошибка>` (`WARNING`) и, при `N >= M`,
  `health: heartbeat не обновляется N попыток подряд — внешний наблюдатель перезапустит сервис` (`WARNING`);
* `health: связь с Telegram восстановлена после N ошибок` (`INFO`) — только после серии ошибок;
* `health: не удалось записать heartbeat …` (`ERROR` + traceback) — недоступен диск;
* `health-monitor остановлен` (`INFO`) — корректное завершение.

---

## 12. Принятые допущения

1. **Данные месяца** (`odometer_start` — показания на начало месяца, `start_balance` — остаток
   топлива в баке на начало месяца) хранятся в `month_data (user_id, year_month)` и запрашиваются
   один раз за месяц. Водитель задаёт их при первой смене месяца; дальше правит только админ.
   Значения фиксируются в БД в момент подтверждения смены (при `🚫 Отмена` — не сохраняются).
   Именно поэтому в wizard'ах и в отчётах речь про «на начало месяца», а не про «на сейчас».
2. **Смена относится к месяцу по дате создания** (`YYYY-MM` считается по `TIMEZONE`,
   по умолчанию `Europe/Moscow`). Отдельного поля «дата начала смены» в ТЗ нет,
   поэтому ночная смена, «перешагнувшая» месяц, попадает в месяц фиксации в боте.
3. **Расчёт накопительный**: `пробег_с_начала_месяца` и `нормативный_расход_с_начала_месяца`
   считаются от показаний и остатка на начало месяца, `получено_за_месяц` — нарастающим итогом.
   Все показатели месяца кэшируются в строке смены. При правке данных месяца администратором
   **новая смена не создаётся**: пересчитывается кэш последней смены месяца
   (`Пересчитано смен: 1`), исторические строки остаются как были в момент ввода —
   иначе отчёт за уже закрытые смены «поплыл» бы задним числом.
4. **Перерасход не блокирует сохранение**: при `расчётный_показатель > 0` — предупреждение
   в отчёте + `WARNING` в лог.
5. **Округление** — `Decimal`, `ROUND_HALF_UP`: все литровые величины (`start_balance`,
   `received_fuel`, `received_fuel_month_total`, `norm_consumption_from_month_start`,
   `calc_indicator`, `physical_remaining`) — **3 знака**; пробег, показания спидометра и
   расход на 100 км — **2 знака**. Инвариант `calc_indicator = −physical_remaining`
   сохраняется, так как обе величины округляются с одинаковой точностью; в БД значения
   лежат как REAL. Ранее сохранённые смены не переоцениваются: в них физически лежат
   2 знака.
6. **Одна черновая смена на пользователя**: повторный `/new_trip` перезапускает ввод и
   затирает несохранённый черновик (сохранённые смены не трогаются).
7. **«✏️ Изменить»** спрашивает, какое поле поправить (диалог не сбрасывается), но поля
   данных месяца («показания на начало месяца», «остаток в баке на начало месяца») недоступны,
   если данные месяца уже сохранены — это зона админ-панели («Изменить данные месяца»).
8. **CSV**: разделитель `;`, кодировка `utf-8-sig` (Excel открывает кириллицу без настроек),
   дата `дд.мм.гггг чч:мм`, числа с точкой как десятичным разделителем. Порядок колонок —
   по ТЗ (см. §5 «CSV-экспорт»). Выгружаются все смены
   (без фильтра по месяцу), максимум `CSV_MAX_ROWS` строк.
9. **Список водителей** — пользователи с ролью `driver`; админ в счётчик водителей не входит.
   Число смен считается за выбранный месяц (по умолчанию текущий).
10. **Только личные сообщения**: групповые и канальные апдейты игнорируются (корневой фильтр).
11. **Секреты** — только из `.env`/окружения; токен и `ADMIN_TELEGRAM_ID` в коде отсутствуют.
    Если переменные не заданы, бот вежливо объясняет это и выходит с кодом 2.
12. **Админ один** (по ТЗ). Для нескольких админов достаточно заменить сравнение
    `telegram_id == admin_telegram_id` на проверку membership в `ADMIN_TELEGRAM_IDS`.
13. **HealthMonitor** (`app/health.py`) раз в `interval` (по умолчанию 60 с) делает реальный
    `bot.get_me()` и при успехе обновляет `data/health.heartbeat` — файл содержит unix-время
    записи. Первый heartbeat пишется сразу при старте, чтобы наблюдатель не перезапустил
    бота до первого `getMe`. При ошибках (сеть, таймаут `call_timeout`, разбор ответа) файл
    намеренно **не** обновляется — по его возрасту внешний systemd-таймер определяет
    «зависание» (которое не ловит `Restart=always`) и перезапускает сервис. Монитор не
    перезапускает себя, не бросает исключений наружу и использует только стандартную
    библиотеку (`asyncio`, `logging`, `time`, `pathlib`) — новых зависимостей нет.
    Порог возраста файла настраивается на стороне systemd (таймер), а не в коде бота.

---

## 13. Идеи для развития

* экспорт за выбранный месяц/водителя, XLSX;
* редактирование и удаление уже сохранённой смены с пересчётом месяца;
* прикрепление фото чеков/путевого листа;
* справочник норм расхода по моделям ТС;
* Alembic-миграции вместо `init_schema()`;
* Redis для FSM (`RedisStorage`), если инстансов несколько;
* webhooks вместо long polling (`aiogram.webhook.aiohttp_server`).

