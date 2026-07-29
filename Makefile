.DEFAULT_GOAL := help
SHELL := /bin/bash
DOCKER_COMPOSE ?= $(shell if docker compose version >/dev/null 2>&1; then \
	echo "docker compose"; elif command -v docker-compose >/dev/null 2>&1; then \
	echo "docker-compose"; fi)

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

compose-check:
	@if [ -z "$(strip $(DOCKER_COMPOSE))" ]; then \
		echo "Docker Compose is required. Install the Docker Compose plugin or docker-compose."; \
		exit 1; \
	fi

up: compose-check ## Start the full stack; .env is optional
	$(DOCKER_COMPOSE) up -d --build
	@$(MAKE) --no-print-directory wait
	@echo "SREAgent is up:  http://localhost:3000"

.env:
	cp .env.example .env && echo "Wrote optional overrides to .env."

wait: ## Block until the API reports ready
	@for attempt in $$(seq 1 90); do \
		if curl -fsS localhost:8080/healthz >/dev/null 2>&1; then exit 0; fi; \
		sleep 2; \
	done; \
	echo "SREAgent did not become healthy within three minutes."; \
	$(DOCKER_COMPOSE) ps; \
	exit 1

evals: ## Replay recorded incidents against the copilot and score the answers
	$(DOCKER_COMPOSE) exec -T copilot python -m evals.run --cases evals/cases

llm-check: ## Show redacted model readiness; run the live test in Admin → LLM provider
	@curl -fsS http://127.0.0.1:8081/v1/llm/status

upgrade-management: ## Rebuild services; the API applies pending migrations automatically
	$(DOCKER_COMPOSE) up -d --build api monitor copilot web

logs: ## Tail everything
	$(DOCKER_COMPOSE) logs -f --tail=100

down: ## Stop, keep data
	$(DOCKER_COMPOSE) down

nuke: ## Stop and delete all data
	$(DOCKER_COMPOSE) down -v

.PHONY: help compose-check up wait evals llm-check upgrade-management logs down nuke

rules: ## Regenerate Prometheus SLO rules from the catalog and hot-reload
	$(DOCKER_COMPOSE) restart ruler
	@echo "Ruler restarted; it will regenerate rules and reload Prometheus."

users: ## Print the one-time owner setup token
	$(DOCKER_COMPOSE) logs bootstrap-secrets

target-env: ## Create the per-host target-runtime environment file
	@test -f deploy/target-runtime/.env || \
		cp deploy/target-runtime/.env.example deploy/target-runtime/.env
	@echo "Register the host in SREAgent → Servers, then paste its generated environment into deploy/target-runtime/.env."

target-config: compose-check ## Validate the target-runtime Compose model; .env is optional
	cd deploy/target-runtime && $(DOCKER_COMPOSE) config --quiet

target-up: ## Start host, container, log and OTLP collectors; .env is optional
	@$(MAKE) --no-print-directory target-config
	cd deploy/target-runtime && $(DOCKER_COMPOSE) up -d --build

target-logs: ## Follow target-runtime collector logs
	cd deploy/target-runtime && $(DOCKER_COMPOSE) logs -f --tail=100

target-down: ## Stop target-runtime collectors and retain their state
	cd deploy/target-runtime && $(DOCKER_COMPOSE) down

deploy/target-runtime/.env:
	cp deploy/target-runtime/.env.example $@
	@echo "Created $@. It starts safely with local defaults; replace the central endpoints before production use."

.PHONY: rules users target-env target-config target-up target-logs target-down
