.PHONY: up down secrets web-role test-core lint-core web-packages test-web lint-web \
	prod-secrets prod-up prod-backup check-production

CORE = services/core
WEB = apps/web
WEB_MODULES = $(WEB)/node_modules/.package-lock.json
# The value of one variable in .env.
env = $$(grep '^$(1)=' .env | cut -d= -f2-)

.env:
	cp .env.example .env

# Makes the local secrets of the web app that are empty.
secrets: .env
	sh scripts/local-secrets.sh .env

# web-role runs first, because an old PostgreSQL volume does not have the role of the web app.
up: web-role
	docker compose up -d --build --wait

# Compose reads the whole file, also for "down". So each required value gets a text here,
# and this works without .env.
REQUIRED = $$(sed -n 's/.*$${\([A-Z0-9_]*\):?.*/\1=unused/p' compose.yaml)
down:
	env $(REQUIRED) docker compose --profile search down

# Makes the database role of the web app, or corrects its rights. You can run it again.
web-role: secrets
	docker compose up -d --wait postgres
	docker compose exec postgres sh /docker-entrypoint-initdb.d/web-role.sh

# The tests use the local PostgreSQL, storage and OpenSearch, so this target starts them.
# They make their own databases and bucket, and remove them. They need the superuser for that.
test-core: secrets
	docker compose --profile search up -d --wait postgres storage opensearch
	app="$(call env,PL_DATABASE_URL)"; owner="$(call env,PL_MIGRATION_DATABASE_URL)"; \
	password="$(call env,POSTGRES_PASSWORD)"; \
	access="$(call env,PL_S3_ACCESS_KEY)"; secret="$(call env,PL_S3_SECRET_KEY)"; \
	cd $(CORE) && PL_TEST_S3_ACCESS_KEY="$$access" PL_TEST_S3_SECRET_KEY="$$secret" \
		PL_TEST_DATABASE_URL="$$app" PL_TEST_MIGRATION_DATABASE_URL="$$owner" \
		PL_TEST_SUPERUSER_DATABASE_URL="postgresql+asyncpg://prooflead:$$password@127.0.0.1:5432/prooflead" \
		uv run --locked --all-extras pytest -q

lint-core:
	cd $(CORE) && uv run --locked --all-extras ruff check . \
		&& uv run --locked --all-extras ruff format --check . \
		&& uv run --locked --all-extras mypy --strict src

# Installs the packages again when the lock file changes. No package runs its install script.
$(WEB_MODULES): $(WEB)/package-lock.json
	cd $(WEB) && npm ci --ignore-scripts
	touch $@

# Makes the Prisma client each time, because a direct "npm ci" removes it.
web-packages: $(WEB_MODULES)
	cd $(WEB) && npm run generate

# Jest (it also starts the real core service), then the browser tests in groups.
# Each group makes its own database and drops it. PART is unit, flow, settings or rest. Without it, all run.
PART ?= all
test-web: secrets web-packages
	docker compose up -d --wait postgres valkey mail storage opensearch
	app="$(call env,PL_DATABASE_URL)"; owner="$(call env,PL_MIGRATION_DATABASE_URL)"; \
	password="$(call env,POSTGRES_PASSWORD)"; \
	export PL_TEST_S3_ACCESS_KEY="$(call env,PL_S3_ACCESS_KEY)" PL_TEST_S3_SECRET_KEY="$(call env,PL_S3_SECRET_KEY)"; \
	container="$$(docker compose ps -q postgres)"; \
	cd $(WEB) && export PL_TEST_POSTGRES_CONTAINER="$$container" PL_TEST_DATABASE_URL="$$app" PL_TEST_MIGRATION_DATABASE_URL="$$owner" \
		PL_TEST_SUPERUSER_DATABASE_URL="postgresql+asyncpg://prooflead:$$password@127.0.0.1:5432/prooflead" \
		&& case "$(PART)" in unit|all) node scripts/with-test-db.mjs npm test ;; esac \
		&& case "$(PART)" in unit) ;; *) npm run build \
			&& npx playwright install chromium \
			&& sh scripts/e2e.sh "$(PART)" ;; esac

lint-web: web-packages
	cd $(WEB) && npm run check-types && npm run check-lint && npm run check-format \
		&& npm run check-locale

# Production. Read docs/DEPLOY.md first.
prod-secrets:
	sh scripts/production-secrets.sh

# Also installs a new version. The migrations run before the app starts.
# The user of the database container must be able to read its two scripts.
prod-up:
	chmod a+r services/core/db/roles.sh apps/web/db/role.sh
	sh scripts/prod.sh up -d --build --wait

prod-backup:
	sh scripts/backup.sh

# Starts the production images on this computer, and removes them after the check.
check-production:
	sh scripts/check-production.sh
