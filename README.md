# NAB Anomaly Detection System

Системаиспользует телеметрию [Numenta Anomaly Benchmark](https://github.com/numenta/NAB),
хранит все метаданные и решения в PostgreSQL, сравнивает baseline этапа 2 с
комбинированным детектором «правила + модель», применяет политику действий с
учётом критичности и демонстрирует replay «норма → сбой → восстановление».

## Что реализовано

- **Этап 2 — данные и baseline**
  - загрузка и валидация датасета, регулярная сетка, аудит пропусков, отчёт о
    разрывах, оценка суточной сезонности, сырые и комбинированные окна разметки;
  - хронологическое разбиение train / validation / test = 30% / 30% / 40%;
  - baseline на rolling robust-z с той же политикой действий и эпизодов.
- **Этап 3 — комбинированный детектор и действия**
  - пять причинных robust-z признаков: короткий уровень, длинный уровень,
    первая разность, сезонный остаток и отклонение уровня;
  - peaks-over-threshold GPD-модели хвоста по каждому признаку и
    `evidence = max(-log10 p)`;
  - калибровка вероятности на validation (isotonic с гладким fallback для
    контрольных рядов без аномалий в validation);
  - движок действий `SKIP` / `WARNING` / `INCIDENT` с подтверждением `k=2`,
    хвостом эпизода 48 точек, выходом с гистерезисом 0.6, не более одним
    warning и одним incident на эпизод, немедленным `INCIDENT` при критическом
    evidence и порогами с учётом criticality;
  - сохранение в PostgreSQL рядов, наблюдений, параметров, эпизодов, решений,
    алертов, инженеров, результатов проверок, логов, статистики качества и
    разметки.
- **Этап 4 — оценка, отчёты и сервис**
  - event-level TP/FP/FN, recall, precision, F1, ложные срабатывания за 24 ч,
    задержка от сырого onset и стоимость в `у.е.`;
  - пилотный benchmark + отдельный stress-отчёт;
  - графики, `reports/final_report.md`, `reports/metrics.json`,
    `reports/data_audit.*`, `reports/demo_log.txt`;
  - replay-демонстрация и потоковый endpoint FastAPI с проверками качества
    данных и достаточности истории;
  - веб-dashboard с графиками, алертами, кнопками workflow, операционными KPI,
    статистикой качества, ручной точкой и живым автообновлением;
  - интерактивный workflow алертов: взять в работу, подтвердить реальный сбой
    или ложную тревогу, диагностика, закрытие, журнал и оперативная статистика;
  - аутентификация дежурного инженера по сессии (одна роль);
  - развёртывание через Docker Compose: PostgreSQL + FastAPI + nginx.

## Быстрый старт

Самый простой вариант — Docker Compose (нужны Docker Desktop/Engine с плагином
Compose; Python и PostgreSQL на хосте не требуются):

```bash
git clone <your-repo-url> nab-anomaly-system
cd nab-anomaly-system
cp .env.example .env          # затем измените NAB_SECRET_KEY и пароли демо-аккаунтов
docker compose up --build -d  # первый запуск скачает NAB и обучит детекторы
# dashboard: http://127.0.0.1:8081
```

Первая сборка/запуск может занять несколько минут: контейнер клонирует датасет
NAB (~350 МБ), выполняет аудит, обучает детекторы и заполняет PostgreSQL.
Прогресс:

```bash
docker compose logs -f app
```

Для локального запуска через Python смотрите пошаговую инструкцию в
[`ИНСТРУКЦИЯ.md`](ИНСТРУКЦИЯ.md). Кратко:

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e .

# PostgreSQL должен быть запущен; база создаётся автоматически.
# Задайте PGUSER/PGPASSWORD, если значения по умолчанию не подходят.
python -m nab_system.cli pipeline   # при первом запуске клонирует NAB, обучает, оценивает
python -m nab_system.cli demo
python -m nab_system.cli report
pytest -q

# Dashboard + API (открывается на http://127.0.0.1:8000)
python -m nab_system.cli serve --host 127.0.0.1 --port 8000
```

Те же команды доступны через скрипты:

```bash
python scripts/init_db.py --reset
python scripts/run_audit.py
python scripts/run_pipeline.py
python scripts/run_service_demo.py
```

Пакет устанавливается в editable-режиме (`pip install -e .`) и предоставляет
консольную команду `nab-anomaly`.

## Окружение

- Python 3.9+ (рекомендуется 3.11/3.12) или Docker;
- PostgreSQL 16 (локальный сервис или контейнер `db` в Compose);
- подключение по умолчанию: `localhost:5432`, база `nab_anomaly`,
  пользователь = `PGUSER` или текущий пользователь ОС, пустой пароль. База
  создаётся автоматически; роль PostgreSQL должна уже существовать;
- переопределение: `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`;
- переменные веб-сервиса и авторизации: `NAB_SECRET_KEY` (стабильный случайный
  секрет), `NAB_COOKIE_SECURE`, `NAB_OPERATOR_LOGIN/PASSWORD`,
  `NAB_ADMIN_LOGIN/PASSWORD`, `NAB_RUN_PIPELINE` (только для Compose).

Docker Compose читает `.env`; локальный запуск Python читает только реальные
переменные окружения. При необходимости экспортируйте их в shell перед
`serve`.

Зависимости Python: см. `requirements.txt` и `pyproject.toml`.

## Структура проекта

```
backend/                     backend-приложение
  src/nab_system/
    api/                     HTTP-слой FastAPI
      app.py                 создание приложения, middleware, static
      dependencies.py        сессия, текущий пользователь, роли
      schemas.py             Pydantic-модели запросов
      routes/                маршруты: pages, alerts, admin, reports, system
    analytics/               ML и офлайн-аналитика
      data_loader.py         загрузка NAB, регулярная сетка, разметка
      audit.py               аудит данных и сезонности
      features.py            пакетные и онлайн-признаки
      detector.py            детектор и калибровка evidence
      actions.py             автомат эпизодов и дедупликация
      baseline.py            baseline этапа 2
      evaluator.py           event-level и point-level метрики
      pipeline.py            train/evaluate/persist
      reports.py             графики и итоговый отчёт
    core/                    конфиг, БД, аутентификация
    infrastructure/          PostgreSQL, CSV/PDF, JasperReports, schema.sql
    services/                сценарии приложения
      replay.py              replay-демо и обработка ручных точек
      alerts.py              выборка алертов для dashboard
      reports.py             подготовка CSV/PDF-отчётов
    web/                     серверный рендеринг
      templates.py           загрузка HTML-шаблонов
      views.py               HTML dashboard и partials
      charts.py              PNG-графики
    cli.py                   интерфейс командной строки
frontend/                    frontend-ассеты
  templates/                 dashboard.html, login.html
  static/css/                dashboard.css
  static/js/                 dashboard.js
config.yaml                  пороги, split, benchmark и stress-ряды, демо
scripts/                     тонкие точки входа
docker/                      конфиг nginx и entrypoint контейнера
Dockerfile, docker-compose.yml
tests/                       unit-тесты
reports/                     сгенерированные отчёты и графики
artifacts/detectors/         сериализованные детекторы
data/processed/              размеченные ряды для проверки
logs/                        лог pipeline
```

## Модель базы данных

Схема соответствует паспорту задания. Используются 11 таблиц:

| таблица | назначение |
|---|---|
| `time_series` | метаданные ряда, категория, criticality, шаг |
| `observations` | значения на регулярной сетке, флаг интерполяции, split |
| `detection_params` | калиброванные пороги и настройки эпизодов по ряду |
| `deviation_episodes` | начало/конец эпизода, пиковый evidence, флаги warning/incident |
| `decisions` | evidence, калиброванная вероятность и действие по наблюдению |
| `alerts` | алерты WARNING/INCIDENT, назначенный инженер, лимит реакции |
| `duty_engineers` | пользователи dashboard: логин, PBKDF2-хеш, роль, на дежурстве |
| `check_results` | результаты проверок алертов инженером |
| `log_entries` | журнал аудита рядов и алертов |
| `quality_stats` | TP/FP/FN, recall, precision, F1, FP/24h, стоимость |
| `label_windows` | комбинированные окна NAB и сырые onset-метки |

В исходном паспорте исправлены две ссылки: `log_entries.alert_id` ссылается на
`alerts` (а не на `duty_engineers`), а `check_results.engineer_id` ссылается на
`duty_engineers` (а не на `engineers`). Добавлены два поля аудита:
`time_series.criticality` / `category` и `observations.split` / `is_imputed`.
В `duty_engineers` добавлены auth-колонки (`login`, `password_hash`, `role`,
`is_active`), поэтому исходный паспорт с 11 таблицами сохранён.

## Детектор и политика действий

Для каждого наблюдения детектор вычисляет пять масштабно-независимых признаков.
Модели хвоста обучаются только на нормальных точках train, исключая размеченные
окна и warm-up-префикс. Evidence — максимальная хвостовая неожиданность по
пяти признакам. Validation калибрует evidence в `P(аномалии)`.

Операционные пороги evidence по criticality:

| criticality | WARNING | INCIDENT |
|---|---:|---:|
| 1 | 7.0 | 9.0 |
| 2 | 6.0 | 8.0 |
| 3 | 5.0 | 7.0 |
| 4 | 4.5 | 6.5 |
| 5 | 4.0 | 6.0 |

Теоретические стоимостные пороги паспорта (`p = 0.14` и `p = 0.50`)
переводятся в эти пороги evidence, а затем в калиброванные вероятности по
каждому ряду; и то, и другое хранится в `detection_params`.

Эпизод начинается после `k=2` подряд точек выше warning-порога. Обычно эпизод
начинается с `WARNING` после `k=2` точек выше warning-порога. Если точка сразу
превышает incident-порог, система создаёт `INCIDENT` немедленно, не ожидая
`WARNING` или подтверждения оператора; иначе активный эпизод эскалируется до
одного `INCIDENT`. Эпизод завершается после 48 точек ниже
`0.6 × warning_threshold`. Повторные алерты внутри одного эпизода подавляются.

## Результаты

Последний пилотный запуск (`reports/metrics.json`):

| метрика | combined | rolling-z baseline |
|---|---:|---:|
| recall | 0.833 | 1.000 |
| precision | 1.000 | 0.231 |
| худший FP / 24h | 0.000 | 1.371 |
| стоимость, у.е. | 18.0 | 72.0 |
| p95 задержки | 1 ms | 1 ms |

Все четыре критерия успеха выполняются: recall ≥ 0.80, precision ≥ 0.70,
FP ≤ 2 на ряд за 24 ч и p95 задержки < 1 с. Одно пилотное окно
(`ec2_network_in_5abac7`) не обнаружено, потому что его evidence остаётся ниже
warning-порога.

Stress-набор (`machine_temperature`, `nyc_taxi`, `speed_t4013`,
`Twitter_volume_AMZN`, `exchange-4_cpm_results`, `ec2_cpu_utilization_24ae8d`)
отчитывается отдельно; его агрегированные recall/precision — 0.786 / 0.379,
стоимость — 98.0 у.е. Эти ряды нестационарны или имеют очень широкие
контекстные метки, поэтому они не входят в критерии приёмки пилота.

## Демонстрация

```bash
python -m nab_system.cli demo
```

Replay использует `ec2_request_latency_system_failure` вокруг первого сбоя в
test. Показывается нормальная работа, немедленный `INCIDENT` в 22:36, когда
evidence пересекает критический порог, и восстановление после закрытия эпизода
в 02:46. Полный вывод записывается в `reports/demo_log.txt`.

## HTTP-сервис

```bash
python -m nab_system.cli serve --port 8000
# или: python scripts/serve.py --port 8000
```

Откройте `http://127.0.0.1:8000/` для dashboard. Создаются два демо-аккаунта
(переопределяются через `NAB_OPERATOR_LOGIN/PASSWORD` и
`NAB_ADMIN_LOGIN/PASSWORD`):

| логин | пароль | роль | доступ |
|---|---|---|---|
| `operator` | `demo-operator` | дежурный инженер | dashboard, API, workflow алертов |
| `admin` | `demo-admin` | администратор | dashboard, API, `/observe`, workflow алертов |

Endpoints:

- `GET /` — HTML dashboard (нужен логин, автообновление каждые 10 с);
  query: `page`, `status`, `alert_type`, `series`, `chart_series`;
  `series` фильтрует историю алертов, `chart_series` выбирает ряд графика;
- `GET /dashboard/partials` — HTML-фрагменты KPI/алертов/пагинации
  для живых обновлений; те же query-параметры, что у `/`;
- `GET /chart/{series}.png` — график с test-разметкой, действиями и evidence;
- `GET /login`, `POST /login`, `GET /logout` — аутентификация по сессии;
- `GET /health` — публичный статус сервиса;
- `GET /me` — текущий пользователь;
- `GET /series` — известные ряды;
- `POST /observe` — `{"series": "...", "timestamp": "...", "value": 12.3}`,
  только администратор;
- `GET /alerts?limit=50` — последние алерты с результатами проверок;
- `GET /alerts/{id}` — детали алерта и записи его журнала;
- `POST /alerts/{id}/ack` — взять алерт в работу (дежурный инженер);
- `POST /alerts/{id}/check` — результат проверки дежурного инженера
  `{"is_real_fault": true|false, "comment": "...", "diagnostics": "..."}`;
  реальный сбой переводит алерт в `ACKNOWLEDGED`, ложная тревога — в `CLOSED`;
- `POST /alerts/{id}/close` — закрыть подтверждённый алерт после диагностики;
- `GET /stats?limit=100` — статистика качества;
- `GET /stats/operational` — живые счётчики алертов и проверок.

Сессии подписываются через `itsdangerous` и хранятся в HttpOnly SameSite=Lax
cookie. Пароли используют PBKDF2-HMAC-SHA256 (260k итераций, соль на
пользователя). В задании одна роль: `operator` (дежурный инженер); остальные
аккаунты отключаются при старте.

### Ручная точка и обработка алертов

Дежурный инженер может отправить одну точку с dashboard или через
`POST /observe`. Сервис загружает детектор, прогревает онлайн-состояние по
последним наблюдениям, проверяет timestamp/значение, проверяет достаточность
истории, вычисляет признаки/evidence/вероятность, применяет политику действий
и сохраняет наблюдение, решение, эпизод и алерт. Дубликат timestamp отклоняется
с `409`; не конечное значение — с `400`; при недостатке истории возвращается
`SKIP` с `data_quality.enough_history=false`. Timestamps должны быть
последовательными; одна точка может вернуть `SKIP`, потому что эпизоду нужно
`k=2` подтверждённые точки.

Обработка следует предложенной схеме:

1. новое наблюдение (ряд, время, значение) и окно предыдущих значений;
2. проверка полноты/корректности и гейт `min_history`;
3. anomaly score; ниже порога → `SKIP`;
4. немедленное превышение incident-порога → сразу `INCIDENT`;
5. иначе устойчивое отклонение (`k=2`) выше warning-порога → `WARNING`,
   затем одна эскалация в `INCIDENT`, если эпизод достигает incident-порога;
6. warning/incident логируется, эпизод помечается
   `warning_sent`/`incident_sent`, инцидент сохраняется со статусом `OPEN`;
7. дежурный инженер берёт алерт в работу и отправляет результат проверки;
8. реальный сбой → `confirmed`, диагностика/устранение, затем закрытие;
   ложная тревога → `false_alarm` и закрытие;
9. оперативная статистика и журнал обновляются, окно передаётся следующему
   наблюдению.

В схеме есть одна противоречивая ветка: и «выраженное отклонение», и
«устойчивое отклонение» ведут к `INCIDENT`, хотя отдельный узел `WARNING`
существует. Реализация разрешает это так: критический evidence сразу создаёт
`INCIDENT` (подтверждение оператора для создания не требуется); некритический
устойчивый evidence создаёт `WARNING`, затем одна эскалация в `INCIDENT`, если
эпизод достигает критического порога. Веб-workflow не зависит от этого выбора
политики.

Dashboard показывает очередь алертов, сначала новые по времени события
(`observations.ts`), по 10 алертов на страницу с пагинацией и фильтрами по
статусу (`ACTIVE`/`OPEN`/`ACKNOWLEDGED`/`CLOSED`), типу
(`WARNING`/`INCIDENT`) и ряду. В заголовке отображается видимый диапазон и
общее число. Качество детекции убрано из dashboard и блока отчётов; метрики
доступны через `GET /stats` и `reports/final_report.md`. Действия: `В работу`,
`Реальный сбой`, `Ложная тревога` и `Закрыть` (дежурный инженер).
Автоматические пилотные проверки хранятся как исторические `check_results`:
подтверждённые алерты помечаются `ACKNOWLEDGED`, ложные тревоги — `CLOSED`.
Новые ручные алерты начинаются со статуса `OPEN`. Dashboard обновляет KPI,
алерты и статистику каждые 10 с, график — каждые 30 с; ручная точка обновляет
график и таблицы сразу.

Продолжающийся сбой — это один эпизод: пока он активен, новые высокие значения
возвращают `SKIP` с `reason="внутри активного эпизода"` и не создают
дубликаты алертов. Эпизод завершается после `end_after` низких точек; затем
новая аномалия может создать новый алерт. Это намеренная дедупликация, а не
потеря данных: каждая новая точка всё равно обновляет график, журнал решений и
счётчики.

Первый вызов для ряда загружает его детектор и прогревает онлайн-состояние по
последним наблюдениям из базы. Для осмысленных потоковых решений используйте
последовательные timestamps.

## Docker + nginx

```bash
cp .env.example .env
# отредактируйте .env: измените NAB_SECRET_KEY и все демо-пароли
docker compose up --build
# dashboard: http://127.0.0.1:8081
```

Контейнер `app` ждёт PostgreSQL, затем запускает uvicorn за nginx. При
`NAB_RUN_PIPELINE=auto` (по умолчанию) pipeline запускается только если база
или детекторы отсутствуют. Установите `NAB_RUN_PIPELINE=1`, чтобы принудительно
сбросить и перезапустить, или `0`, чтобы пропустить. Данные, артефакты, отчёты
и логи хранятся в именованных volumes; данные PostgreSQL — в `pgdata`. Чтобы
скопировать сгенерированные отчёты из volume:

```bash
docker compose cp app:/app/reports/final_report.md ./final_report.md
docker compose exec app ls /app/reports
```

Для публичного развёртывания завершайте TLS на nginx (или балансировщике),
установите `NAB_COOKIE_SECURE=1`, используйте сильный случайный
`NAB_SECRET_KEY` и смените все пароли по умолчанию до открытия порта 8081.

## Воспроизводимость

`seed` зафиксирован в `config.yaml`. Pipeline по умолчанию сбрасывает схему;
используйте `--no-reset`, чтобы дописывать данные. Каждый запуск перезаписывает
`reports/metrics.json`, `reports/final_report.md`, файлы аудита, графики,
размеченные ряды и сериализованные детекторы.

## Ограничения

- GPD-модель хвоста предполагает, что train репрезентативен; сильные изменения
  режима дают ложные срабатывания (см. stress-отчёт).
- Сырые метки NAB используются для onset, а комбинированные окна — для
  маскирования и сопоставления. Контекстные аномалии могут начинаться до test;
  такие окна относятся к split, содержащему их onset.
- Сервис однопроцессный и держит runtime-состояние в памяти. Production-
  развёртывание использовало бы общее хранилище состояния и очередь.
- Auth намеренно небольшой: нет регистрации, сброса пароля, CSRF-токена,
  rate limiting и MFA. Dashboard и конфиг nginx по умолчанию работают по HTTP;
  перед публичным доступом добавьте TLS и `NAB_COOKIE_SECURE=1`.
- Демо-пароли перезаписываются из env при старте, поэтому меняйте их вместе с
  `NAB_SECRET_KEY` и перезапускайте приложение.
