.PHONY: up down test-core lint-core

CORE = services/core

.env:
	cp .env.example .env

up: .env
	docker compose up -d --build --wait

down:
	docker compose --profile search down

# The tests use the local PostgreSQL, so this target starts it.
test-core: .env
	docker compose up -d --wait postgres
	url=$$(grep '^PL_DATABASE_URL=' .env | cut -d= -f2-); \
	cd $(CORE) && PL_TEST_DATABASE_URL="$$url" uv run --locked pytest -q

lint-core:
	cd $(CORE) && uv run --locked ruff check . \
		&& uv run --locked ruff format --check . \
		&& uv run --locked mypy --strict src
