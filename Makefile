.DEFAULT_GOAL := help
SHELL := /bin/bash

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

up: .env ## Start the full stack
	docker compose up -d --build
	@$(MAKE) --no-print-directory wait
	@echo "SREAgent is up:  http://localhost:3000"

.env:
	cp .env.example .env && echo "Wrote .env from .env.example — review the model plane settings."

wait: ## Block until the API reports ready
	@until curl -fsS localhost:8080/healthz >/dev/null 2>&1; do sleep 2; done

evals: ## Replay recorded incidents against the copilot and score the answers
	docker compose exec -T copilot python -m evals.run --cases evals/cases

llm-check: .env ## Validate the configured /v1 endpoint, API key and model
	docker compose run --rm --no-deps copilot python -m app.llm_check

upgrade-management: ## Apply managed-connections/alerting migration to an existing DB
	docker compose exec -T postgres \
		psql -v ON_ERROR_STOP=1 -U sreagent -d sreagent \
		< deploy/postgres/003_connections_alerting.sql

logs: ## Tail everything
	docker compose logs -f --tail=100

down: ## Stop, keep data
	docker compose down

nuke: ## Stop and delete all data
	docker compose down -v

.PHONY: help up wait evals llm-check upgrade-management logs down nuke

rules: ## Regenerate Prometheus SLO rules from the catalog and hot-reload
	docker compose restart ruler
	@echo "Ruler restarted; it will regenerate rules and reload Prometheus."

users: ## Print the bootstrap admin credentials
	docker compose logs api | grep -m1 "bootstrap administrator"

target-env: ## Create the per-host target-runtime environment file
	@test -f deploy/target-runtime/.env || \
		cp deploy/target-runtime/.env.example deploy/target-runtime/.env
	@echo "Review deploy/target-runtime/.env and set this host's stable TARGET_ID."

target-config: deploy/target-runtime/.env ## Validate the target-runtime Compose model
	docker compose --env-file deploy/target-runtime/.env \
		-f deploy/target-runtime/docker-compose.yml config --quiet

target-up: deploy/target-runtime/.env ## Start host, container, log and OTLP collectors
	@$(MAKE) --no-print-directory target-config
	docker compose --env-file deploy/target-runtime/.env \
		-f deploy/target-runtime/docker-compose.yml up -d

target-logs: ## Follow target-runtime collector logs
	docker compose --env-file deploy/target-runtime/.env \
		-f deploy/target-runtime/docker-compose.yml logs -f --tail=100

target-down: ## Stop target-runtime collectors and retain their state
	docker compose --env-file deploy/target-runtime/.env \
		-f deploy/target-runtime/docker-compose.yml down

deploy/target-runtime/.env:
	cp deploy/target-runtime/.env.example $@
	@echo "Created $@; set TARGET_ID and central endpoints, then rerun the command."
	@false

.PHONY: rules users target-env target-config target-up target-logs target-down
