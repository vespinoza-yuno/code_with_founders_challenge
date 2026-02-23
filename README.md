# Payment Retry Logic Test Suite

Automated test suite that catches and prevents double-charge bugs caused by payment retry logic race conditions.

Built in response to a production incident where 847 customers were double-charged ($43K in losses) due to a race condition: when authorization requests timed out but had actually succeeded (response lost in transit), the retry created a second charge.

## Quick Start

```bash
# Install
pip install -e "."

# Run full test suite
make test

# Run only P0 critical tests (catches the double-charge bug)
make test-p0

# Dry-run validation
make collect
```

## Project Structure

```
payment-retry-test-suite/
├── src/mock_server/          # FastAPI mock payment API
│   ├── app.py                # Application entry point
│   ├── routes/               # API endpoints (payments, webhooks, config)
│   ├── models/               # Pydantic models (payment, webhook)
│   ├── behaviors/            # Pluggable response behaviors
│   │   ├── timeout.py        # Timeout/delayed response simulation
│   │   ├── idempotency.py    # Key tracking & deduplication
│   │   ├── intermittent.py   # Fail-then-succeed patterns
│   │   └── rate_limit.py     # 429 response simulation
│   └── state.py              # In-memory state store
│
├── tests/
│   ├── conftest.py           # Shared fixtures, mock server lifecycle
│   ├── factories/            # Test data factories (payment, card, webhook)
│   ├── helpers/              # Retry client (SUT), webhook capture, assertions
│   ├── features/             # BDD Gherkin scenarios (Behave)
│   │   ├── timeout_retry.feature
│   │   ├── idempotency.feature
│   │   ├── webhook_delivery.feature
│   │   └── state_transitions.feature
│   ├── steps/                # Behave step definitions
│   ├── test_idempotency.py   # 10 tests: idempotency enforcement
│   ├── test_timeout_retry.py # 10 tests: timeout & retry behavior
│   ├── test_webhook.py       # 6 tests: webhook delivery
│   ├── test_state_transitions.py # 17 tests: state machine validation
│   └── test_load.py          # 4 tests: concurrency stress (stretch)
│
├── docs/API_CONTRACT.md      # Mock server API specification
├── STRATEGY.md               # Test strategy & design decisions
├── Makefile                  # Developer commands
├── pyproject.toml            # Dependencies & tool configuration
├── Dockerfile                # Container image
├── docker-compose.yml        # Mock server + test runner
└── .github/workflows/ci.yml  # GitHub Actions pipeline
```

## Test Categories

| Category | Tests | Priority | Description |
|----------|-------|----------|-------------|
| Idempotency | 10 | 5x P0 | Catches the double-charge bug directly |
| Timeout & Retry | 10 | 5x P0 | Models the exact failure mode |
| Webhook Delivery | 6 | 2x P0 | Ensures no phantom notifications |
| State Transitions | 17 | 2x P0 | Enforces valid payment lifecycle |
| Load / Concurrency | 4 | stretch | Validates behavior under stress |

**Total: 47 tests, 14 P0 (critical), 20 directly catch the incident.**

## The Bug (RETRY-002)

The core scenario this suite catches:

```
1. Client sends POST /v1/payments (amount: $100)
2. Acquirer receives request, authorizes payment -> AUTH123
3. HTTP response is lost in transit (network issue)
4. Client times out after 5 seconds
5. Client retries POST /v1/payments (same amount, same card)
6. WITHOUT idempotency: acquirer creates SECOND charge -> AUTH456
7. Customer is charged $200 instead of $100
```

**With proper idempotency enforcement** (what this suite validates):

```
5. Client retries POST /v1/payments (same idempotency key)
6. Server finds existing payment for this key -> returns AUTH123
7. Customer is charged exactly $100 (correct)
```

## Mock Server

The mock server simulates an acquirer with configurable behaviors:

| Scenario | Description | Simulates |
|----------|-------------|-----------|
| `normal` | Immediate success | Happy path |
| `response_lost` | Processes payment internally, delays HTTP response | THE BUG |
| `never_reached` | Hangs indefinitely | DNS/connection failure |
| `still_processing` | Slow response | Retry fires while original in-flight |
| `multiple_timeouts` | First N timeout, then succeed | Cascading failures |
| `intermittent` | First N return 500, then succeed | Flaky network |
| `rate_limit` | Returns 429 after threshold | Rate limiting |

### Configuration

```bash
# Configure scenario for the next test
curl -X POST http://localhost:8099/v1/mock/configure \
  -H "Content-Type: application/json" \
  -d '{"scenario": "response_lost", "delay_ms": 15000, "idempotency_enabled": true}'

# Reset all state
curl -X POST http://localhost:8099/v1/mock/reset

# Check request log
curl http://localhost:8099/v1/mock/requests/count
```

## Running Tests

### Individual Commands

```bash
make test              # Full suite (pytest + behave)
make test-unit         # Only pytest tests
make test-bdd          # Only Behave BDD scenarios
make test-p0           # Only P0 critical tests
make test-load         # Load tests (stretch goal)
make test-retry        # Only retry/timeout tests
make test-idempotency  # Only idempotency tests
make test-webhook      # Only webhook tests
make test-state        # Only state transition tests
```

### With Docker

```bash
docker compose up --abort-on-container-exit
```

### Generating Reports

```bash
make report  # Generates and opens Allure report
```

## CI/CD Pipeline

The GitHub Actions pipeline runs:

1. **Lint** - Ruff linter + formatter check
2. **Unit Tests** (pytest) - All tests except load, with Allure results
3. **BDD Tests** (Behave) - All feature scenarios
4. **Load Tests** - Only on main branch merges
5. **Allure Report** - Generated as downloadable artifact

## Key Technologies

| Tool | Purpose |
|------|---------|
| Python 3.12 | Runtime |
| FastAPI | Mock payment server |
| pytest | Test runner with async support |
| pytest-asyncio | Async test execution |
| pytest-xdist | Parallel test execution |
| Behave | BDD Gherkin scenarios |
| httpx | Async HTTP client |
| tenacity | Retry logic (SUT) |
| factory-boy / Faker | Test data generation |
| Allure | Test reporting |
| Pydantic | Data validation |

## Design Principles

1. **Test isolation**: Each test gets a clean server state via auto-reset fixture
2. **Unique keys**: Every test generates unique idempotency keys to prevent cross-test interference
3. **Event-driven waits**: Webhook capture uses asyncio.Event, not arbitrary sleeps
4. **Parallel-safe**: Tests can run with pytest-xdist (each gets its own mock server state)
5. **Dual verification**: Same behaviors tested via both pytest (technical) and Behave (BDD)

## Further Reading

- [API Contract](docs/API_CONTRACT.md) - Complete mock server API specification
- [Test Strategy](STRATEGY.md) - Prioritization rationale, risk matrix, trade-offs
