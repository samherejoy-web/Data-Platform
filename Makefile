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

# The tests use the local PostgreSQL and storage, so this target starts them.
# They make their own databases and bucket, and remove them. They need the superuser for that.
test-core: .env
	docker compose up -d --wait postgres storage
	app="$(call env,PL_DATABASE_URL)"; owner="$(call env,PL_MIGRATION_DATABASE_URL)"; \
	password="$(call env,POSTGRES_PASSWORD)"; \
	access="$(call env,PL_S3_ACCESS_KEY)"; secret="$(call env,PL_S3_SECRET_KEY)"; \
	cd $(CORE) && PL_TEST_S3_ACCESS_KEY="$$access" PL_TEST_S3_SECRET_KEY="$$secret" \
		PL_TEST_DATABASE_URL="$$app" PL_TEST_MIGRATION_DATABASE_URL="$$owner" \
		PL_TEST_SUPERUSER_DATABASE_URL="postgresql+asyncpg://prooflead:$$password@127.0.0.1:5432/prooflead" \
		uv run --locked pytest -q

lint-core:
	cd $(CORE) && uv run --locked ruff check . \
		&& uv run --locked ruff format --check . \
		&& uv run --locked mypy --strict src
