.PHONY: install test test-unit test-integration test-idempotency test-retry test-webhooks test-race test-load lint mock ci clean

# Install all dependencies
install:
	pip install -e ".[all]"

# Run all tests (excluding load)
test:
	pytest tests/ -v --tb=short

# Run unit tests only
test-unit:
	pytest tests/unit/ -v

# Run all integration tests
test-integration:
	pytest tests/integration/ -v

# Run specific test suites
test-idempotency:
	pytest tests/integration/test_idempotency/ -v

test-retry:
	pytest tests/integration/test_timeout_retry/ -v

test-webhooks:
	pytest tests/integration/test_webhooks/ -v

# Run only the incident regression tests (the double-charge bug)
test-race:
	pytest -m incident_regression -v

# Run load tests (requires mock server running)
test-load:
	locust -f tests/load/locustfile.py --headless --host http://127.0.0.1:8901 -u 100 -r 20 --run-time 60s --csv=load-results --html=load-report.html

# Start mock acquirer server (for manual testing or load tests)
mock:
	uvicorn src.mock_acquirer.app:app --host 127.0.0.1 --port 8901 --reload

# Start webhook receiver (for manual testing)
webhook-receiver:
	uvicorn src.webhook_receiver.app:app --host 127.0.0.1 --port 8902 --reload

# Lint and type check
lint:
	ruff check src/ tests/
	ruff format --check src/ tests/

format:
	ruff format src/ tests/
	ruff check --fix src/ tests/

# Full CI pipeline locally
ci: lint test-unit test-integration

# Coverage report
coverage:
	pytest tests/ --cov=src --cov-report=html --cov-report=term-missing -v

# Clean generated files
clean:
	rm -rf .pytest_cache htmlcov .coverage *.xml load-results* load-report* allure-results
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
