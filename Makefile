.PHONY: help install lint test test-unit test-bdd test-load test-p0 mock-server clean report

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

install: ## Install all dependencies
	pip install -e ".[dev]"

lint: ## Run linter and formatter checks
	ruff check .
	ruff format --check .

format: ## Auto-format code
	ruff check --fix .
	ruff format .

test: ## Run full test suite (mock server + pytest + behave)
	pytest tests/ -m "not load" --timeout=30 -v --tb=short
	behave tests/features/ --no-capture

test-unit: ## Run only pytest unit/integration tests
	pytest tests/ -m "not load" --timeout=30 -v --tb=short

test-bdd: ## Run only Behave BDD scenarios
	behave tests/features/ --no-capture

test-load: ## Run load/stress tests (stretch goal)
	pytest tests/test_load.py -m "load" --timeout=120 -v --tb=short

test-p0: ## Run only P0 (critical) tests that catch the double-charge bug
	pytest tests/ -m "p0" --timeout=30 -v --tb=short

test-retry: ## Run only retry/timeout tests
	pytest tests/test_timeout_retry.py -v --tb=short

test-idempotency: ## Run only idempotency tests
	pytest tests/test_idempotency.py -v --tb=short

test-webhook: ## Run only webhook tests
	pytest tests/test_webhook.py -v --tb=short

test-state: ## Run only state transition tests
	pytest tests/test_state_transitions.py -v --tb=short

collect: ## Dry-run: collect all tests without executing
	pytest tests/ --collect-only -q
	behave tests/features/ --dry-run

mock-server: ## Start the mock payment API server
	python -m uvicorn mock_server.app:app --host 0.0.0.0 --port 8099 --reload

report: ## Generate Allure report (requires allure CLI)
	pytest tests/ -m "not load" --alluredir=allure-results --timeout=30
	allure generate allure-results -o allure-report --clean
	allure open allure-report

clean: ## Remove generated files
	rm -rf allure-results/ allure-report/ .pytest_cache/ .mypy_cache/ .ruff_cache/
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true

docker-build: ## Build Docker image
	docker compose build

docker-test: ## Run tests in Docker
	docker compose up --abort-on-container-exit --exit-code-from test-runner
