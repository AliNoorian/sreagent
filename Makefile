.DEFAULT_GOAL := help
SHELL := /bin/bash

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

up: .env ## Start the full stack
	docker compose up -d --build
	@$(MAKE) --no-print-directory wait
	@echo "SRAgent is up:  http://localhost:3000"

.env:
	cp .env.example .env && echo "Wrote .env from .env.example — review the model plane settings."

wait: ## Block until the API reports ready
	@until curl -fsS localhost:8080/healthz >/dev/null 2>&1; do sleep 2; done

demo: up ## Start the stack plus a breakable sample app and seed 24h of history
	docker compose --profile demo up -d --build faultbox
	docker compose exec -T api python -m app.seed --hours 24
	@echo "Sample service 'checkout' is live. Break it with: make chaos KIND=latency"

chaos: ## Inject a fault into the demo app (KIND=latency|errors|leak|dependency)
	curl -fsS -XPOST localhost:8090/chaos/$(KIND) && echo "Injected $(KIND)."

apply: ## Reconcile catalog/ and dashboards/ into the running install
	docker compose exec -T api python -m app.provision apply /catalog

evals: ## Replay recorded incidents against the copilot and score the answers
	docker compose exec -T copilot python -m evals.run --cases evals/cases

logs: ## Tail everything
	docker compose logs -f --tail=100

down: ## Stop, keep data
	docker compose down

nuke: ## Stop and delete all data
	docker compose down -v

.PHONY: help up wait demo chaos apply evals logs down nuke

rules: ## Regenerate Prometheus SLO rules from the catalog and hot-reload
	docker compose exec -T ruler python -m ruler render --out /rules/slo.yml
	curl -fsS -XPOST localhost:9090/-/reload && echo "Prometheus reloaded."

users: ## Print the bootstrap admin credentials
	docker compose logs api | grep -m1 "bootstrap admin"

.PHONY: rules users
