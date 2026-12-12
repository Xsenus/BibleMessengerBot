.PHONY: test verify audit up down logs stats backup

test:
	python -m pytest -o addopts= -q -rs $(TESTS)

verify:
	bash verify.sh

audit:
	python scripts/release_audit.py

up:
	sudo bash install.sh

down:
	docker compose down

logs:
	docker compose logs -f bot worker admin

stats:
	docker compose run --rm --no-deps bootstrap python -m app.cli stats

backup:
	sudo bash backup.sh

# --- Разработка ---------------------------------------------------------------------------
.PHONY: dev-db dev-test lint typecheck chat selfcheck migrate-check loadtest panel monitoring rolling-update

dev-db:  ## только по прямому запросу отдельного сервера, вне обычной разработки
	@test "$$ALLOW_DB_CONTAINER" = 1 && test -n "$$POSTGRES_PASSWORD" || { echo "Separate database container requires explicit opt-in and POSTGRES_PASSWORD"; exit 1; }
	docker run -d --rm --name biblebot-dev-db -e POSTGRES_PASSWORD -e POSTGRES_USER=biblebot_ci -e POSTGRES_DB=biblebot_ci -p 127.0.0.1:5432:5432 postgres:16-alpine

dev-test:  ## существующий тестовый сервер, без запуска контейнеров
	@test -n "$$TEST_DATABASE_URL" || { echo "Set TEST_DATABASE_URL for an existing test server"; exit 1; }
	@DATABASE_URL="$$TEST_DATABASE_URL" RUN_DB_TESTS=1 python -m pytest -o addopts= -q -rs $(TESTS)

lint:
	ruff check .

typecheck:
	mypy

chat:  ## имитатор чата: make chat ARGS='"/read Ин 3:16" /bookmarks'
	python scripts/chat_sim.py $(ARGS)

selfcheck:  ## живая проверка баз, ключей, токенов и программ
	docker compose run --rm --no-deps bootstrap python -m app.selfcheck

migrate-check:  ## какие миграции ожидают (ничего не меняет)
	docker compose run --rm --no-deps bootstrap python -m app.cli migrate --check

loadtest:  ## замер пакетной рассылки на временной базе
	python -m scripts.loadtest_fanout

panel:  ## собрать веб-панель
	cd admin-ui && npm ci && npm run build

monitoring:  ## Prometheus + Grafana (профиль monitoring)
	docker compose --profile monitoring up -d prometheus grafana

rolling-update:
	bash deploy/rolling-update.sh
