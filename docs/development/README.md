# Для разработчиков

BibleMessengerBot хранит корпус Библии и очередь публикаций в PostgreSQL. Telegram, MAX и ВКонтакте используют общие команды. Оператор управляет рассылками через FastAPI и React.

## Карта кода

| Задача | Вход и логика | С чего начать проверку |
|---|---|---|
| Команда, кнопка, права | `app/bot/{handlers,dispatch,common,menus}.py`, `locales/` | `tests/test_aiogram_contracts.py`, `tests/bot_patch.py` |
| Платформа | `app/platforms/`, `app/maxbot/`, `app/vkbot/` | `tests/test_max_bridge_postgres.py`, `tests/test_vk_bridge_postgres.py` |
| Корпус и лицензии | `app/catalog/multisource/`, `app/services/verification.py` | `tests/test_postgres_integration.py` |
| Подписка и доставка | `app/worker/{scheduler,delivery,composer}.py`, `app/services/scheduled_media.py` | `tests/test_worker_scheduler_postgres.py`, `tests/test_delivery_recovery_postgres.py` |
| Вложения и голос | `app/worker/{illustrator,speaker}.py`, `app/services/`, `app/data/` | `tests/test_image_quality.py`, `tests/test_neural_speech.py` |
| Панель и сеть | `app/web/api*.py`, `app/net/`, `admin-ui/src/` | `tests/test_panel_security.py`, `tests/test_net_routing.py`, `admin-ui/tests/` |
| БД и обновления | `app/db.py`, `sql/migrations/`, `deploy/`, `.github/workflows/` | `tests/test_cli_migration_integration.py`, `tests/test_auto_deploy.py` |

Для нового чата проверьте [VERSION](../../VERSION), [журнал релизов](../../CHANGELOG.md), `git status -sb` и `git log -10 --oneline`. Релиз и последний коммит могут различаться. Незавершённую работу сверяйте с [issues](https://github.com/Xsenus/BibleMessengerBot/issues) и [PR](https://github.com/Xsenus/BibleMessengerBot/pulls). Порядок передачи задачи — в [CONTRIBUTING](../../CONTRIBUTING.md#git-и-ревью).

По задаче откройте [схему](../reference/architecture.md), [устройство подсистем](systems.md), [добавление платформы](new-platform.md), [расширения](extending.md) или [план панели](admin-redesign.md). Для подготовленных чтений действуют [правила расписания](../features/prepared-schedules.md).

## Быстрый запуск

Python 3.12+, для панели Node.js 26 как в CI. Из корня после `python -m venv .venv` активируйте окружение через `source .venv/bin/activate` или `.\.venv\Scripts\Activate.ps1` в PowerShell.

```bash
python -m pip install -c constraints-linux.txt -r requirements-dev.txt -r requirements-test.txt
python -m pytest -q tests/test_net_routing.py
```

Укажите файл, `путь.py::имя_теста` или `-k выражение`. В Make доступно `make test TESTS=tests/test_net_routing.py`. Для всех доступных тестов выполните `python -m pytest -o addopts= -q -rs`. Без `RUN_DB_TESTS=1` интеграционные тесты пропускаются. Пропуски не входят в число успешных.

Для панели после `npm ci --prefix admin-ui` используйте `npm run dev --prefix admin-ui`. В dev-режиме `/api` проксируется на `127.0.0.1:8080`. Для проверки без сервера приложения запустите `npm test --prefix admin-ui -- tests/smoke.spec.js` с Chromium. При изменении API обновите `admin-ui/tests/fixtures.js`.

## PostgreSQL

Проверьте адрес, версию и роль **существующего тестового сервера**. Загрузите `TEST_DATABASE_URL` из защищённого окружения. Для совместимости pytest и нагрузочный скрипт также принимают `DATABASE_URL`, если тестовая переменная не задана. Не передавайте пароль аргументом, не печатайте строку подключения. На ILYA соблюдайте локальную политику из [AGENTS.md](../../AGENTS.md). Не запускайте установщик, `make dev-db` или Compose со службой БД для обычной разработки.

- Роли с `CREATEDB` нужен доступ к исходной БД. Тесты и замер рассылки создают рядом базы с уникальными именами и удаляют только свои. Для одного теста выполните `make dev-test TESTS=tests/test_cli_migration_integration.py` или задайте `RUN_DB_TESTS=1` и запустите pytest.
- Приложение и CLI читают `DATABASE_URL`. `python -m app.cli migrate --check` только читает состояние, код 3 означает ожидающие миграции. `migrate` применяет схему под блокировкой без повторного наполнения справочников. Для первоначальной установки используются `seed` и bootstrap. До миграций остановите подключённые обработчики. В production действует [штатное обновление](../operations/operations.md#обновление-кода).
- В отдельной подготовленной базе разработки `python -m app.cli stats` показывает состояние, `python scripts/chat_sim.py /status` имитирует чат и **пишет в БД**. Для запуска панели используйте `uvicorn app.web.main:app --host 127.0.0.1 --port 8080` с тестовым `ADMIN_API_KEY`. Команды служб — в [архитектуре](../reference/architecture.md).

## Перед PR

[CI](../../.github/workflows/ci.yml) задаёт матрицу и критерии. Выполните все доступные этапы, укажите пропуски и причины. На Linux для полной проверки нужны PostgreSQL (в CI 16), eSpeak NG, FFmpeg, Tesseract с английским и русским языками. В Windows для shell-проверок используйте Git Bash. POSIX-сценарии проходят на Linux.

```bash
ruff check .
mypy
git ls-files -z -- '*.sh' | xargs -0 -r -n1 bash -n
python -m compileall -q app tests scripts
git diff --check
```

Полный набор на Python 3.12 и 3.14 в чистом окружении после выбора тестовой БД. Подготовка голосов скачивает и проверяет веса по `AUDIO_MODELS_PATH`. Команды ниже для Bash, в PowerShell задайте флаги через `$env:RUN_DB_TESTS='1'` и `$env:RUN_NEURAL_TESTS='1'`.

```bash
python -m pip install -r requirements-neural.txt
python -m pip install -c constraints-linux.txt -r requirements-dev.txt -r requirements-test.txt
python -m pip check
python -m app.neural_audio_admin prepare
RUN_DB_TESTS=1 RUN_NEURAL_TESTS=1 python -m pytest -o addopts= -q -rs --cov=app
```

Порог покрытия 75 %. Для аудита используется версия Torch без суффикса CPU только в копии списка. Зависимости и ограничения групп обновлений — в [Dependabot](../../.github/dependabot.yml). Сохраняйте `+cpu` при ручном обновлении Torch, проверяйте голоса на обеих версиях Python. Меняйте pydantic-core вместе с Pydantic. Прежде чем снимать ограничения на Pydantic, multidict и mpmath, проверьте совместимость с aiogram, aiohttp и SymPy соответственно.

```bash
mkdir -p runtime-evidence
sed 's/+cpu$//' constraints-neural-linux.txt > runtime-evidence/neural-audit.txt
pip-audit --cache-dir runtime-evidence/audit-cache --no-deps --disable-pip --strict -r constraints-linux.txt -r runtime-evidence/neural-audit.txt
npm ci --prefix admin-ui
npm audit --prefix admin-ui --audit-level=moderate
(cd admin-ui && npx playwright install --with-deps chromium)
npm test --prefix admin-ui
```

Вместо установки браузера можно указать `PW_CHROMIUM_PATH`. Playwright собирает панель перед запуском preview и проверяет интерфейс на моках API, включая axe. В CI отдельный шаг `npm run build --prefix admin-ui` создаёт артефакт, `PANEL_PREBUILT=1` запускает тесты на нём без пересборки. Проверяйте со свободным портом 4173.

При наличии Docker проверьте все профили в чистом checkout с копией `.env.example` как `.env`, не перезаписывая рабочие настройки. Выполните `docker compose --profile '*' config --quiet` и `docker build .`. В CI образ проходит отдельные smoke-проверки с PostgreSQL и сканирование Trivy. [Приёмка](../operations/validation.md#матрица-приёмки) и [автодеплой](../operations/automatic-deploy.md) описаны отдельно.

`python scripts/release_audit.py` сохраняет отчёт в `runtime-evidence/offline/`, не меняя опубликованный `RELEASE-AUDIT.*`. Для аудита используйте чистую копию без файлов секретов. Результаты прошлых релизов не подтверждают текущую сборку.
