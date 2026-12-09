# DeployLens: one entry point for the laptop, Codespaces and CI.
# Native make on Windows cannot resolve /bin/bash; run it from Git Bash, whose bash is on PATH.
ifeq ($(OS),Windows_NT)
SHELL := bash
else
SHELL := /bin/bash
endif
.DEFAULT_GOAL := help

UV            ?= uv
MONGO_VERSION ?= 9.0
SEEDS         ?= 101,202,303
export MONGO_VERSION

.PHONY: help
help: ## Show the targets
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-18s\033[0m %s\n",$$1,$$2}'

# ---------------------------------------------------------------- dev loop
.PHONY: sync lint fmt typecheck test cov test-integration
sync: ## Install the Python environment
	$(UV) sync --all-groups

lint: ## ruff check + format check + mypy strict
	$(UV) run ruff check src tests
	$(UV) run ruff format --check src tests
	$(UV) run mypy src

fmt: ## Format and autofix
	$(UV) run ruff format src tests
	$(UV) run ruff check --fix src tests

test: ## Unit, property and golden tests (no MongoDB needed)
	$(UV) run pytest -m "not integration"

cov: ## Tests with branch coverage of the analysis package
	$(UV) run pytest -m "not integration" --cov=deploylens.analysis --cov-branch --cov-report=term-missing --cov-fail-under=90

test-integration: ## Integration tests against the lab (make up first)
	DEPLOYLENS_TEST_URI="mongodb://localhost:27017/?directConnection=true" \
	DEPLOYLENS_TEST_SHADOW_URI="mongodb://localhost:27030/?directConnection=true" \
	$(UV) run pytest -m integration

# ---------------------------------------------------------------- lab
.PHONY: up down demo eval eval-external baseline clean
up: ## Start the lab: target on :27017, shadow on :27030 (about 0.9 GB)
	$(UV) run deploylens lab up

down: ## Stop the lab and free its memory (keeps data; `deploylens lab down --volumes` deletes it)
	$(UV) run deploylens lab down

demo: ## Lab up, all 13 scenarios, scan, verify, HTML report in deploylens-out/
	$(UV) run deploylens lab demo

eval: ## Evaluation on held-out seeds; writes eval/results/
	$(UV) run deploylens eval --seeds $(SEEDS) --baseline

eval-external: ## MongoDB sample datasets + queries from MongoDB's own code (downloads 400 MB once); writes eval/external/
	bash scripts/load_sample_data.sh
	$(UV) run deploylens eval-external

baseline: ## Re-run only the LLM baseline on saved packs (no MongoDB needed)
	$(UV) run deploylens eval --baseline-only eval/results/baseline_packs

clean: ## Remove generated output
	rm -rf deploylens-out .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
