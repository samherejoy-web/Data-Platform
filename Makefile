.PHONY: up down test-core lint-core

CORE = services/core
# The value of one variable in .env.
env = $$(grep '^$(1)=' .env | cut -d= -f2-)

.env:
	cp .env.example .env

up: .env
	docker compose up -d --build --wait

down:
	docker compose --profile search down

# The tests use the local PostgreSQL, so this target starts it.
# They make their own databases and drop them. They need the superuser for that.
test-core: .env
	docker compose up -d --wait postgres
	app="$(call env,PL_DATABASE_URL)"; owner="$(call env,PL_MIGRATION_DATABASE_URL)"; \
	password="$(call env,POSTGRES_PASSWORD)"; \
	cd $(CORE) && PL_TEST_DATABASE_URL="$$app" PL_TEST_MIGRATION_DATABASE_URL="$$owner" \
		PL_TEST_SUPERUSER_DATABASE_URL="postgresql+asyncpg://prooflead:$$password@127.0.0.1:5432/prooflead" \
		uv run --locked pytest -q

lint-core:
	cd $(CORE) && uv run --locked ruff check . \
		&& uv run --locked ruff format --check . \
		&& uv run --locked mypy --strict src
