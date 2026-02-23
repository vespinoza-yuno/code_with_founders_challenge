# Payment Retry Logic — Automated Test Suite

Comprehensive test suite for Yuno's payment authorization retry logic, built in response to the MercadoRápido double-charge incident where a race condition in automatic retry logic caused 847 customers to be charged twice.

## Quick Start

```bash
# 1. Install dependencies
pip install -e ".[all]"

# 2. Run all tests (one command)
make test

# 3. Run only the incident regression tests
make test-race
```

## Architecture

```
┌─────────────────┐     HTTP      ┌─────────────────────┐     HTTP      ┌─────────────────┐
│  Test Suite      │ ──────────── │  Mock Acquirer       │ ──────────── │  Webhook         │
│  (pytest)        │              │  (FastAPI :8901)     │   webhook    │  Receiver        │
│                  │   authorize  │                      │   delivery   │  (FastAPI :8902) │
│  - Idempotency   │              │  - Configurable      │              │                  │
│  - Retry/Timeout │              │    behavior          │              │  - Stores         │
│  - Webhooks      │              │  - Idempotency store │              │    webhooks      │
│  - Load          │              │  - Transaction ledger│              │  - Query API     │
└─────────────────┘              └─────────────────────┘              └─────────────────┘
        │                                 │
        │                                 │
        ▼                                 ▼
┌─────────────────┐              ┌─────────────────────┐
│  Payment Gateway │              │  /_admin/* endpoints │
│  Client (SUT)    │              │  - Configure behavior│
│  - Retry logic   │              │  - Reset state       │
│  - Idempotency   │              │  - Inspect ledger    │
└─────────────────┘              └─────────────────────┘
```

**How it works:** Tests start mock servers as subprocesses, configure their behavior per-test via admin endpoints, send authorization requests, and assert on responses, transaction ledger state, and webhook deliveries. Each test resets all state for perfect isolation.

## Test Suites

| Suite | Location | Markers | What It Tests |
|---|---|---|---|
| **Unit** | `tests/unit/` | — | Retry policy logic, model validation |
| **Idempotency** | `tests/integration/test_idempotency/` | `idempotency` | Same-key dedup, concurrent requests, key validation |
| **Timeout & Retry** | `tests/integration/test_timeout_retry/` | `retry`, `timeout`, `race_condition`, `incident_regression` | Timeout scenarios, retry behavior, **the double-charge bug** |
| **Webhooks** | `tests/integration/test_webhooks/` | `webhook` | Delivery correctness, payload validation, ordering, dedup |
| **Load** | `tests/load/` | `load` | Baseline perf, retry storm simulation |

## Running Tests

```bash
# All tests (excluding load)
make test

# Individual suites
make test-unit
make test-idempotency
make test-retry
make test-webhooks

# The incident regression tests (proves the bug and the fix)
make test-race

# With coverage report
make coverage

# Load tests (starts mock servers, runs locust)
make test-load

# Lint
make lint

# Full CI pipeline locally
make ci
```

### Running Specific Tests

```bash
# Run by marker
pytest -m incident_regression -v
pytest -m "idempotency and race_condition" -v

# Run a specific test file
pytest tests/integration/test_timeout_retry/test_race_conditions.py -v

# Run a specific test
pytest tests/integration/test_idempotency/test_single_charge.py::test_same_key_same_request_returns_cached_response -v
```

## Key Test Files

### The Incident Tests (`test_race_conditions.py`)
The most critical file in the suite. Contains tests that:
1. **Reproduce the bug** — `test_timeout_after_processing_without_idempotency_double_charge` proves that without idempotency enforcement, the timeout-after-processing scenario creates duplicate charges.
2. **Verify the fix** — `test_timeout_after_processing_with_idempotency_single_charge` proves that with idempotency enforcement, exactly one charge is created even when the response is delayed past the client timeout.

### Mock Acquirer Configuration
Each test configures the mock acquirer's behavior via `configure_acquirer()`:

```python
def test_example(configure_acquirer, api_client):
    # Configure the bug scenario
    configure_acquirer(
        timeout_after_processing=True,  # Process payment, then delay response
        response_delay_ms=15000,        # 15s delay (past 10s client timeout)
        idempotency_mode="enforce",     # Enable idempotency protection
    )
    # ... test assertions
```

## Project Structure

```
├── src/
│   ├── contracts/          # Shared Pydantic models (API contract)
│   ├── mock_acquirer/      # Configurable mock acquirer server
│   ├── webhook_receiver/   # Webhook collection server for assertions
│   └── payment_gateway/    # Gateway client with retry logic (SUT)
├── tests/
│   ├── unit/               # Pure logic tests
│   ├── integration/        # Tests against mock servers
│   ├── load/               # Locust load test scenarios
│   ├── factories/          # Test data generation
│   └── helpers/            # API client, assertions, waiters, concurrency
├── .github/workflows/      # CI/CD pipelines
├── STRATEGY.md             # Test strategy & design decisions
├── Makefile                # Developer shortcuts
└── pyproject.toml          # Dependencies & pytest config
```

## CI/CD

The GitHub Actions pipeline runs on every push/PR:

1. **Lint** — ruff check & format
2. **Unit Tests** — Fast, no network
3. **Integration Tests** (3 parallel jobs):
   - Idempotency suite
   - Timeout & Retry suite
   - Webhook suite
4. **Summary** — Aggregated results

Load tests run separately via manual dispatch or weekly schedule.

## Requirements

- Python 3.11+
- Dependencies managed via `pyproject.toml`

## Design Decisions

See [STRATEGY.md](STRATEGY.md) for the complete test strategy, prioritization rationale, trade-offs, and future roadmap.
