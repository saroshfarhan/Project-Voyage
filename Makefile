COMPOSE = docker-compose -f infra/docker/docker-compose.yml

# ─── One command to rule them all ────────────────────────────────────────────

.PHONY: up
up: check ## Run unit tests then start the full stack (fails fast if tests break)
	cp -n .env.example .env 2>/dev/null || true
	$(COMPOSE) up --build

.PHONY: up-fast
up-fast: ## Start the stack immediately without running tests first
	cp -n .env.example .env 2>/dev/null || true
	$(COMPOSE) up --build

.PHONY: up-detached
up-detached: check ## Run tests then start everything in background
	cp -n .env.example .env 2>/dev/null || true
	$(COMPOSE) up --build -d

.PHONY: check
check: ## Fast pre-flight: run unit tests without Docker (needs: make install)
	@echo "▶ Running unit tests..."
	@if [ -d backend/.venv ]; then \
		cd backend && uv run pytest tests/unit/ -q --tb=short --no-header; \
	else \
		echo "  ⚠  Skipped — run 'make install' once to enable pre-flight tests."; \
	fi
	@echo ""

.PHONY: down
down: ## Stop all services
	$(COMPOSE) down

.PHONY: reset
reset: ## Stop all services, wipe all volumes, remove dangling images (fresh start)
	$(COMPOSE) down -v
	docker image prune -f

# ─── Individual services ──────────────────────────────────────────────────────

.PHONY: infra
infra: ## Start only infrastructure (DB, Redis, Redpanda) — useful for local dev
	$(COMPOSE) up -d postgres redis redpanda

.PHONY: logs
logs: ## Tail logs for all services
	$(COMPOSE) logs -f

.PHONY: logs-api
logs-api: ## Tail API logs only
	$(COMPOSE) logs -f api

.PHONY: logs-worker
logs-worker: ## Tail worker logs only
	$(COMPOSE) logs -f worker

.PHONY: logs-frontend
logs-frontend: ## Tail frontend logs only
	$(COMPOSE) logs -f frontend

# ─── Testing (no Docker needed for unit tests) ────────────────────────────────

.PHONY: test
test: ## Run unit tests (verbose, with coverage report)
	cd backend && uv run pytest tests/unit/ -v

.PHONY: test-cov
test-cov: ## Run tests with full coverage breakdown
	cd backend && uv run pytest tests/unit/ -v --cov=app --cov=ingestion --cov-report=term-missing

.PHONY: test-integration
test-integration: ## Run integration tests (requires infra to be running: make infra)
	cd backend && uv run pytest tests/integration/ -v

# ─── Dev setup ────────────────────────────────────────────────────────────────

.PHONY: install
install: ## Install Python deps into backend/.venv (for IDE support + local tests)
	cd backend && uv sync

# ─── Utilities ────────────────────────────────────────────────────────────────

.PHONY: shell-api
shell-api: ## Open a shell inside the running API container
	$(COMPOSE) exec api /bin/sh

.PHONY: shell-db
shell-db: ## Open psql inside the running Postgres container
	$(COMPOSE) exec postgres psql -U voyage -d voyage

.PHONY: migrate
migrate: ## Run DB migrations manually
	$(COMPOSE) exec api alembic upgrade head

.PHONY: help
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

.DEFAULT_GOAL := help
