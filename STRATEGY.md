# Test Strategy & Design Decisions

## 1. Overall Approach

This test suite is designed as a **post-incident regression suite** targeting the specific failure mode that caused the MercadoRápido double-charge disaster: a race condition where payment authorization requests were processed by the acquirer but their responses were delayed past the client timeout, triggering retries that created duplicate charges.

### Philosophy: Test the Behavior, Not the Implementation

Rather than testing internal code paths, we test the **observable behavior** of the payment authorization system from the perspective of its consumers (merchants and the gateway orchestrator). Every test asks a question a merchant would care about:

- "If I send the same payment twice, will I get charged twice?"
- "If a request times out, will the retry create a duplicate?"
- "Will I get exactly one webhook for each successful payment?"

### Test Pyramid Distribution

| Layer | Count | Purpose |
|---|---|---|
| **Unit tests** | ~15 | Retry policy logic, model validation (no network) |
| **Integration tests** | ~45 | Core scenarios against mock acquirer (idempotency, retry, webhooks) |
| **Load tests** | 2 scenarios | Retry storm simulation under concurrent load |

The pyramid is intentionally **heavy on integration tests** because the incident was a system-level race condition that unit tests alone could never catch. The double-charge bug only manifests when multiple components interact: the client timeout, the acquirer processing, the idempotency store, and the retry mechanism.

---

## 2. Framework Choice: pytest + FastAPI

**Why pytest over alternatives:**
- **Fixture system** — Session-scoped server lifecycle, per-test state reset, and dependency injection without boilerplate. The `autouse` fixture pattern ensures every test starts clean.
- **Parametrize** — Test the same logic across multiple scenarios (e.g., all retryable HTTP codes) without duplicating test functions.
- **pytest-asyncio** — Native async support for concurrent request tests (critical for race condition reproduction).
- **Ecosystem** — pytest-xdist for parallel execution, pytest-timeout for hung-test protection, pytest-html for reporting.

**Why FastAPI for the mock acquirer:**
- **Configurable at runtime** — The `/_admin/config` endpoint lets each test set specific behavior (timeouts, idempotency mode, error rates) without restarting the server. This is the key design decision that makes tests independent.
- **Background tasks** — Webhook dispatch runs as a BackgroundTask, mirroring real acquirer async notification patterns.
- **Async sleep** — Timeout simulation via `asyncio.sleep()` allows realistic delay injection without blocking the server.

**Why not Playwright/Cypress:** The bug is in backend retry logic, not UI. API-level tests are 10x faster, more deterministic, and directly target the failure mode.

---

## 3. Test Data & Isolation Strategy

### Per-Test Isolation

Every test is isolated through three mechanisms:

1. **Unique idempotency keys** — Each test generates its own `uuid.uuid4()` key, preventing cross-test interference in the idempotency store.
2. **Autouse state reset** — The `_reset_state` fixture calls `/_admin/reset` (acquirer) and `/reset` (webhook receiver) before AND after every test, clearing all state.
3. **Explicit behavior configuration** — Tests that need specific acquirer behavior (e.g., timeout mode) configure it at the start; the reset fixture restores defaults.

This design means tests can run in **any order** and in **parallel** without affecting each other.

### Data Factories

Factory functions generate realistic but predictable test data:
- `auth_request()` — Standard Visa authorization for $100
- `auth_request_stolen_card()` — Triggers hard decline (no retry)
- Card numbers follow recognizable patterns for debugging

We deliberately avoided using random data in core tests because **deterministic inputs make failures reproducible**.

---

## 4. Edge Case Prioritization

### Tier 1: Incident-Critical (Must Have)
These tests would have **directly prevented the double-charge bug**:

| Test | Why Critical |
|---|---|
| `test_timeout_after_processing_with_idempotency_single_charge` | **THE fix** — Proves idempotency prevents the exact incident scenario |
| `test_timeout_after_processing_without_idempotency_double_charge` | **THE bug** — Proves the failure mode exists without idempotency |
| `test_two_concurrent_requests_same_key_one_charge` | Race condition under concurrency |
| `test_same_key_same_request_returns_cached_response` | Basic idempotency contract |

### Tier 2: High Risk (Should Have)
Scenarios that could cause similar issues in production:

| Test | Risk |
|---|---|
| `test_ten_concurrent_requests_same_key_one_charge` | Extreme concurrency stress |
| `test_concurrent_with_slow_processing_one_charge` | Slow acquirer + parallel requests |
| `test_max_retries_exhausted_returns_error` | Retry loop termination |
| `test_idempotent_replay_no_extra_webhook` | Webhook deduplication on retry |

### Tier 3: Defense in Depth (Nice to Have)
Lower-probability but still important:

| Test | Justification |
|---|---|
| HTTP status code retry/no-retry matrix | Ensures soft vs hard decline handling |
| Webhook ordering and payload correctness | Merchant integration reliability |
| Overlength/malformed idempotency keys | Input validation edge cases |

### What We Deprioritized

- **Idempotency key expiration (TTL)** — Real-world concern but not related to the incident; would add complexity.
- **Multi-acquirer routing** — Stretch goal. The core idempotency logic is acquirer-agnostic.
- **3DS/redirect flows** — Out of scope per challenge constraints (card authorization only).
- **Database persistence of idempotency keys** — Our mock uses in-memory storage; persistence testing requires infrastructure we don't have.

---

## 5. Trade-offs

### Breadth vs. Depth
We chose **depth on the incident scenario** over breadth across all possible payment flows. The race condition tests (`test_race_conditions.py`) are the most complex in the suite, with multiple concurrent request patterns and careful timing assertions. We believe this is the right trade-off because:
- The incident cost $43K and damaged merchant trust
- Race conditions are notoriously hard to catch in production
- A shallow test across 50 scenarios is less valuable than deep coverage of the 5 scenarios that could cause financial loss

### Realism vs. Speed
- Mock servers use **subprocess** (not TestClient) for realistic TCP timeout behavior, at the cost of ~2s startup time.
- Webhook delivery uses **actual HTTP calls** between processes, not in-process callbacks.
- Trade-off: Tests take ~1-2s each vs. <100ms with in-process mocks, but catch real network-level bugs.

### Determinism vs. Chaos
- Core tests use **fixed configurations** (not random error injection) for reproducibility.
- Load tests add controlled chaos (outage simulation, retry storms) in a separate, non-blocking pipeline.
- We never use `time.sleep()` for synchronization in tests; instead we use polling with timeout (`wait_for_webhooks`).

---

## 6. What We'd Add With More Time

### Immediate Additions (Next Sprint)
1. **Idempotency key TTL tests** — Verify keys expire after 24h; reuse after expiry creates new authorization.
2. **Circuit breaker tests** — After N consecutive failures, stop retrying immediately (protect the acquirer).
3. **Exponential backoff timing assertions** — Verify actual delay durations match the policy (not just retry counts).
4. **Contract tests (OpenAPI)** — Auto-validate request/response schemas against a formal API spec.

### Medium-Term Additions
5. **Multi-acquirer profiles** — Test Stripe vs Adyen vs Braintree-specific timeout/idempotency behavior.
6. **Webhook signature verification tests** — Verify HMAC-SHA256 signatures are cryptographically correct.
7. **Database-backed idempotency** — Replace in-memory store with Redis/Postgres to test persistence edge cases (process crash between write and response).
8. **Chaos engineering integration** — Use toxiproxy to inject real network faults (packet loss, latency spikes).

### Long-Term Vision
9. **Production shadow testing** — Replay sanitized production traffic against the mock to find edge cases we haven't imagined.
10. **Mutation testing** — Use `mutmut` to verify our tests actually catch bugs (not just exercise code paths).

---

## 7. CI/CD Design

The pipeline follows a **fan-out/fan-in** pattern:

```
Push/PR → Lint → Unit Tests → [ Idempotency | Timeout/Retry | Webhooks ] → Summary
                                        (parallel integration jobs)
```

- **Three parallel integration jobs** reduce wall-clock time by ~3x.
- **Load tests run separately** (manual or weekly) to avoid slowing PR feedback.
- Each job uploads JUnit XML artifacts for GitHub's test summary tab.
- Tests are protected by `pytest-timeout` (30s default) to catch hung tests from actual race conditions in the test infrastructure itself.
