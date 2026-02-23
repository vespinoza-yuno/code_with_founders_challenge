# Payment Retry Test Suite -- Strategy Document

> **Suite version:** 1.0.0
> **Last updated:** 2026-02-23
> **Scope:** Automated testing for payment retry logic, idempotency enforcement, and double-charge prevention

---

## 1. Executive Summary

On an undisclosed date, MercadoRapido -- a major merchant processing thousands of daily
transactions -- experienced a production incident in which 847 customers were charged
twice for the same purchase, resulting in approximately $43,000 in financial losses. The
root cause was a race condition in payment retry logic: when authorization requests timed
out but had actually succeeded at the acquirer (with the HTTP response lost in transit),
the gateway's retry mechanism created a second charge because it had no way to detect that
the first charge had already been authorized.

This test suite was purpose-built to catch and prevent this exact class of bug. It
validates that:

- **Idempotency enforcement** prevents duplicate charges when retries occur after timeouts.
- **Retry logic** correctly distinguishes between "request never reached" and "response lost" scenarios.
- **Webhook delivery** emits exactly one notification per payment event, even during retry storms.
- **State machine transitions** reject invalid operations and serialize concurrent mutations.
- **Load and concurrency** do not degrade correctness guarantees under stress.

The suite contains **47 tests** across 5 categories, executed through both pytest (for
technical correctness and async support) and Behave (for stakeholder-readable BDD
specifications). All tests run against a FastAPI-based mock payment server that provides
deterministic, reproducible failure scenarios without external dependencies.

---

## 2. Incident Analysis

### 2.1 Timeline of the MercadoRapido Incident

| Phase | Description |
|-------|-------------|
| **T+0** | Customer submits a card payment through MercadoRapido's checkout. |
| **T+2s** | The authorization request reaches the acquirer and is approved. The acquirer debits the cardholder. |
| **T+2.1s** | The HTTP response carrying the authorization confirmation is lost in transit (network interruption, TCP reset, or load balancer timeout). |
| **T+5s** | The gateway's client-side timeout fires. The gateway concludes the request "failed." |
| **T+5.5s** | The retry logic submits a second authorization request with a **new** payment ID (no idempotency key, or idempotency not enforced). |
| **T+7s** | The acquirer processes the second request as a brand-new charge. The cardholder is now debited twice. |
| **T+72h** | Customer complaints and reconciliation reports reveal 847 instances of double-charging. |

### 2.2 Root Cause

The failure was a **response-lost timeout** scenario. The authorization request succeeded
at the acquirer, but the HTTP response never reached the payment gateway. From the
gateway's perspective, the request had "failed," so it retried -- creating a second,
independent charge.

This is distinct from a "request never reached" timeout, where retrying is inherently
safe because the acquirer never processed the original request.

### 2.3 Why Existing Safeguards Failed

| Safeguard | Failure Mode |
|-----------|-------------|
| **Idempotency keys** | Either not sent on retry, or the server did not enforce deduplication. The retry was treated as a new payment. |
| **Pre-retry state check** | The gateway did not query the payment status before retrying. A simple GET to check whether the original payment existed would have prevented the duplicate. |
| **Webhook correlation** | The acquirer sent a webhook confirming the first authorization, but the gateway did not correlate it with the pending retry, so both the webhook-confirmed payment and the retry-created payment coexisted. |
| **Concurrency locking** | No per-idempotency-key lock existed. Under concurrent retry scenarios, multiple threads could simultaneously see "key is new" and each create a payment. |

### 2.4 Impact

| Metric | Value |
|--------|-------|
| Customers affected | 847 |
| Total financial loss | ~$43,000 USD |
| Time to detection | 72 hours |
| Resolution method | Manual refund of duplicate charges |
| Reputational impact | Customer trust erosion, support ticket surge |

---

## 3. Test Strategy and Prioritization

### 3.1 Priority Framework

Every test in this suite is assigned a priority level based on how directly it addresses
the double-charge incident and its variants.

| Priority | Count | Criteria | Examples |
|----------|-------|----------|----------|
| **P0** | 14 | Directly catches the double-charge bug or its race-condition variants. A regression in any P0 test means the incident can recur in production. | RETRY-002, IDEMP-001, IDEMP-008, IDEMP-009, HOOK-001, HOOK-005, concurrent state transitions |
| **P1** | 18 | Important edge cases and defensive coverage. These tests catch related failure modes that could lead to data corruption or incorrect behavior under adversarial conditions. | IDEMP-004, IDEMP-006, IDEMP-007, RETRY-004 through RETRY-008, HOOK-002 through HOOK-004, valid/invalid state transitions |
| **P2** | 15 | Extended resilience coverage. These tests validate backoff timing, malformed input handling, cross-account isolation, network partition recovery, and load behavior. | IDEMP-005, IDEMP-010, RETRY-006, RETRY-010, LOAD-001 through LOAD-004 |

The `make test-p0` target runs only the 14 P0 tests, providing a fast feedback loop
(under 30 seconds) for CI gatekeeping on every commit.

### 3.2 Risk Matrix

| Risk | Probability | Impact | Test Coverage | Residual Risk |
|------|------------|--------|---------------|---------------|
| **Double-charge on retry (THE BUG)** | Medium | Critical ($$$) | RETRY-002, IDEMP-001, IDEMP-008, IDEMP-009, HOOK-001 | Low -- covered by 5+ P0 tests modeling the exact failure mode |
| **Race condition on concurrent retries** | Medium | Critical | IDEMP-009, RETRY-003, LOAD-002, LOAD-004, concurrent state transitions | Low -- per-key locking validated under 10-50 concurrent requests |
| **Idempotency key collision** | Low | High | IDEMP-002, IDEMP-003, IDEMP-010 | Low -- payload hash comparison detects mismatches; cross-account isolation verified |
| **Webhook storm after incident** | Medium | Medium | HOOK-001, HOOK-005, HOOK-006 | Medium -- webhook retry mechanics tested but not under extreme volume |
| **State machine corruption** | Low | High | 8 valid transitions, 6 invalid transitions, 2 concurrent transitions | Low -- comprehensive parametrized coverage of transition matrix |
| **Cascade failure under load** | Medium | High | LOAD-001, LOAD-003, LOAD-004 | Medium -- bounded by CI resources; real-world sustained load not simulated |

### 3.3 Test Category Rationale

#### Category 1: Idempotency Enforcement (10 tests)

**Why:** Idempotency is the primary defense against double-charging. If the gateway
correctly enforces "same key + same payload = same result," the retry can never create a
duplicate charge.

**Relation to incident:** The MercadoRapido gateway either did not send idempotency keys
on retry or did not enforce them server-side. Tests IDEMP-001 through IDEMP-003 validate
core deduplication. IDEMP-008 recreates the exact incident scenario (timeout with response
lost, then retry with same key). IDEMP-009 validates the concurrent race condition where
multiple retries arrive simultaneously.

| Test ID | Priority | Description |
|---------|----------|-------------|
| IDEMP-001 | P0 | Same key + same payload returns cached result, single charge |
| IDEMP-002 | P0 | Same key + different amount returns 409 Conflict |
| IDEMP-003 | P0 | Same key + different currency returns 409 Conflict |
| IDEMP-004 | P1 | Missing key triggers server-side key generation |
| IDEMP-005 | P2 | Malformed keys (empty, oversized) rejected with 400 |
| IDEMP-006 | P1 | Expired key allows new payment after TTL |
| IDEMP-007 | P1 | Key reuse after decline returns cached decline |
| IDEMP-008 | P0 | Key reuse after timeout resolves to original authorization |
| IDEMP-009 | P0 | 10 concurrent submissions with same key produce exactly 1 payment |
| IDEMP-010 | P2 | Same key across different accounts creates independent payments |

#### Category 2: Timeout and Retry Behavior (10 tests)

**Why:** This category models the exact failure mode that caused the incident. The mock
server simulates four distinct timeout scenarios: `never_reached`, `response_lost`,
`still_processing`, and `multiple_timeouts`. Each scenario exercises a different branch
of the retry decision tree.

**Relation to incident:** RETRY-002 is tagged `@the_bug` -- it is the single most
important test in the suite. It configures the mock server with `response_lost` (payment
is AUTHORIZED in state, but HTTP response is delayed beyond client timeout), then verifies
that retrying with the same idempotency key returns the original authorization rather than
creating a second charge.

| Test ID | Priority | Description |
|---------|----------|-------------|
| RETRY-001 | P0 | Request never reached acquirer -- safe retry |
| RETRY-002 | P0 | Response lost after successful authorization -- NO double-charge |
| RETRY-003 | P0 | Still processing when retry fires -- no race condition |
| RETRY-004 | P0 | Multiple consecutive timeouts produce exactly 1 authorization |
| RETRY-005 | P1 | Retry count limit stops after max attempts |
| RETRY-006 | P2 | Exponential backoff timing verification |
| RETRY-007 | P1 | Soft decline allows retry |
| RETRY-008 | P1 | Hard decline prevents retry |
| RETRY-009 | P0 | Timeout then late success response -- no duplicate |
| RETRY-010 | P2 | Network partition recovery with idempotency |

#### Category 3: Webhook Delivery (6 tests)

**Why:** Webhooks are how merchants learn about payment outcomes. During the incident,
duplicate charges would have generated duplicate webhooks, compounding the confusion and
making reconciliation harder.

**Relation to incident:** HOOK-001 verifies that despite retry activity, the merchant
receives exactly one webhook per payment event. HOOK-005 ensures that idempotent cache
hits (duplicate requests) do not trigger additional webhooks. HOOK-006 confirms that even
when the HTTP response is lost, the webhook is still delivered for the authorized payment.

| Test ID | Priority | Description |
|---------|----------|-------------|
| HOOK-001 | P0 | Exactly 1 webhook per payment despite retries |
| HOOK-002 | P1 | Webhook payload contains correct payment details |
| HOOK-003 | P1 | Webhooks arrive in logical order (AUTHORIZED before CAPTURED) |
| HOOK-004 | P1 | Webhook retries on endpoint failure |
| HOOK-005 | P0 | No webhook emitted for idempotent cache hits |
| HOOK-006 | P1 | Webhook delivered for late-resolved timeout payment |

#### Category 4: State Transitions (17 tests)

**Why:** The payment state machine (`PENDING -> AUTHORIZED -> CAPTURED -> REFUNDED`, etc.)
must enforce valid transitions and reject invalid ones. Without this, a double-charge
could also manifest as a payment that is simultaneously CAPTURED and CANCELED, or a
DECLINED payment that is erroneously REFUNDED.

**Relation to incident:** The concurrent state transition tests (P0) verify that
simultaneous capture and cancel operations on the same payment are serialized -- exactly
one succeeds and the other receives 409 Conflict. This prevents a variant of the
double-charge where both a capture and a retry-induced re-authorization occur
concurrently.

| Test Group | Count | Priority | Description |
|-----------|-------|----------|-------------|
| Valid transitions | 9 | P1 | 8 parametrized + 1 explicit: PENDING to AUTHORIZED/DECLINED/ERROR/CANCELED, AUTHORIZED to CAPTURED/REFUNDED/CANCELED, CAPTURED to REFUNDED |
| Invalid transitions | 6 | P1 | Parametrized: DECLINED to CAPTURED/REFUNDED, CANCELED to CAPTURED/REFUNDED, REFUNDED to CAPTURED/REFUNDED |
| Concurrent transitions | 2 | P0 | Concurrent capture+cancel serialized; concurrent authorizations produce exactly 1 payment |

#### Category 5: Load and Concurrency (4 tests)

**Why:** Correctness under single-request conditions is necessary but not sufficient. The
MercadoRapido incident occurred under normal production load, where concurrent requests
exposed the race condition. These tests validate that idempotency, deduplication, and
state isolation hold under high concurrency.

**Relation to incident:** LOAD-002 hammers the idempotency lock with 50 concurrent
requests using the same key -- any weakness in the locking strategy will surface here.
LOAD-004 mixes same-key and different-key requests to ensure the idempotency store
correctly differentiates between payments that should be deduplicated and those that should
be independent.

| Test ID | Priority | Description |
|---------|----------|-------------|
| LOAD-001 | P2 | 100 concurrent payments with unique keys -- exactly 100 authorizations |
| LOAD-002 | P2 | 50 concurrent requests with same key -- exactly 1 authorization |
| LOAD-003 | P2 | 20% timeout rate over 50 requests -- no cascade failure |
| LOAD-004 | P2 | Idempotency store consistency under mixed concurrent load |

---

## 4. Architecture Decisions

### 4.1 Why pytest + Behave (Dual Framework)?

This suite uses two complementary test frameworks targeting the same behaviors from
different angles.

| Framework | Purpose | Strengths |
|-----------|---------|-----------|
| **pytest** | Technical correctness | Native async/await support via `pytest-asyncio`; parametrize for state transition matrix; markers for priority-based filtering (`-m p0`); timeout enforcement; xdist for parallel execution; Allure reporting integration |
| **Behave** | Stakeholder-readable specifications | Gherkin feature files that non-engineers can read and validate; `@catches_incident` and `@the_bug` tags link scenarios directly to the incident; natural-language scenarios serve as living documentation |

The pytest tests are the primary CI gate. The Behave scenarios provide traceability for
auditors and stakeholders who need to verify that specific incident scenarios are covered
without reading Python code.

Both frameworks share the same mock server, factories, and assertion helpers. The Behave
step definitions (`tests/steps/`) delegate to the same `PaymentRetryClient`,
`WebhookCaptureServer`, and `build_payment_request` utilities used by the pytest tests.

### 4.2 Why a FastAPI Mock Server?

The test suite runs against a custom FastAPI mock payment server (`src/mock_server/`)
rather than a real acquirer or a third-party mock service. This decision was driven by
four requirements:

| Requirement | How the Mock Server Satisfies It |
|-------------|----------------------------------|
| **Deterministic failure simulation** | The `response_lost` scenario creates the payment in state, then delays the HTTP response beyond the client timeout -- recreating the exact conditions of the incident. No real acquirer provides this level of control. |
| **Zero external dependencies** | The mock server runs in-process (started by a pytest session fixture) or as a Docker container. CI/CD pipelines require no network access, API keys, or sandbox accounts. |
| **Per-test configurability** | The `/v1/mock/configure` endpoint accepts scenario parameters (timeout, delay, fail count, idempotency toggle, webhook URL) via REST, allowing each test to set up its own failure conditions without restarting the server. |
| **In-memory state for speed** | All payments, idempotency entries, and webhook deliveries are stored in a singleton `ServerState` object, reset before each test via the `reset_mock_state` autouse fixture. A full test run completes in seconds, not minutes. |

The mock server implements four configurable behavior modules:

```
src/mock_server/behaviors/
    idempotency.py    -- Per-key locking, payload hash comparison, cached response replay
    timeout.py        -- never_reached, response_lost, still_processing, multiple_timeouts
    intermittent.py   -- First N requests fail with 502, then succeed
    rate_limit.py     -- Counter-based 429 responses after threshold
```

### 4.3 Design Patterns Used

| Pattern | Implementation | Purpose |
|---------|---------------|---------|
| **Factory pattern** | `tests/factories/payment_factory.py`, `card_factory.py`, `webhook_factory.py` | Generate realistic, configurable test data. `build_payment_request()` produces minimal or maximal payloads with unique idempotency keys. `TestCard` dataclasses provide deterministic card data for specific scenarios (approved, declined, 3DS). |
| **Fixture-based lifecycle management** | `tests/conftest.py` | Session-scoped mock server startup/teardown. Per-test state reset via autouse fixture. Per-test webhook capture server with auto-assigned ports. |
| **Event-driven waits** | `WebhookCaptureServer.wait_for_webhook()` | Uses `asyncio.Event` for notification-based waiting instead of arbitrary `sleep()` calls. Timeouts are explicit and bounded. |
| **Per-test state isolation** | `reset_mock_state` autouse fixture | Every test starts with a clean `ServerState` (payments, idempotency store, request log, webhook queue). This eliminates cross-test contamination. |
| **System Under Test (SUT) pattern** | `tests/helpers/retry_client.py` | `PaymentRetryClient` implements the retry logic (with tenacity-based exponential backoff) that a real payment gateway would use. Tests exercise this client, not raw HTTP calls, to validate retry behavior end-to-end. |
| **Custom assertion helpers** | `tests/helpers/assertions.py` | Domain-specific assertions (`assert_no_double_charge`, `assert_idempotent_responses`, `assert_webhook_count`) produce clear, incident-specific error messages on failure. |

### 4.4 Mock Server Scenario Modes

The following table documents each scenario mode available via `/v1/mock/configure`:

| Scenario | Behavior | Use Case |
|----------|----------|----------|
| `normal` | Immediate success (AUTHORIZED) or forced status | Happy path, idempotency cache hits, decline testing |
| `never_reached` | Hangs indefinitely; no payment created | DNS failure, connection refused -- safe retry |
| `response_lost` | Payment created as AUTHORIZED in state; HTTP response delayed beyond client timeout | **The incident scenario.** Acquirer processed the charge but gateway never received confirmation. |
| `still_processing` | HTTP response delayed (no payment pre-created) | Slow acquirer; client times out while request is in-flight |
| `multiple_timeouts` | First N requests timeout, then succeed | Transient infrastructure issues clearing after N attempts |
| `intermittent` | First N requests return 502, then succeed | Acquirer returning transient errors |
| `rate_limit` | Returns 429 after threshold requests | Acquirer rate limiting during high traffic |

---

## 5. Trade-offs and Limitations

### 5.1 What We Test vs. What We Do Not

| We Test | We Do Not Test | Rationale |
|---------|---------------|-----------|
| Retry logic correctness (backoff, limits, soft/hard decline) | Actual acquirer integration (Stripe, Adyen, etc.) | Mock server gives deterministic, fast, reproducible tests. Acquirer-specific behavior varies and requires separate contract tests. |
| Idempotency enforcement (deduplication, conflict detection, TTL) | Database-level idempotency constraints | The mock uses in-memory state with asyncio locks. Real production systems use database unique constraints or distributed locks -- those require integration tests against real infrastructure. |
| Webhook delivery correctness (count, payload, ordering) | Network stack behavior (TLS, DNS, proxy) | The webhook capture server runs on localhost. Real webhook delivery involves DNS resolution, TLS handshake, retries through CDN/proxy layers. |
| State transition validity (allowed/disallowed, serialization) | Database persistence and recovery after crash | In-memory state is lost on restart. Production systems must survive process crashes mid-transition. |
| Concurrency up to 100 simultaneous requests | Sustained production load (thousands of TPS) | CI environments have bounded resources. Real load testing requires dedicated infrastructure (e.g., Locust cluster). |

### 5.2 Known Limitations

1. **In-process mock server.** The mock server runs in a background thread within the
   pytest process. This means requests travel through the Python runtime, not through a
   real network stack. TCP-level failures (RST packets, half-open connections) are not
   simulated. A future enhancement would introduce toxiproxy between the test client and
   the mock server.

2. **Load tests bounded by CI resources.** The load tests (`LOAD-001` through `LOAD-004`)
   use up to 100 concurrent async requests, which is sufficient to expose race conditions
   but does not validate behavior at production-scale throughput. The `[load]` optional
   dependency includes Locust for more realistic load testing, but this is not yet
   integrated into the standard CI pipeline.

3. **Webhook delivery timing is approximate.** The `WebhookCaptureServer` uses
   `asyncio.Event` for notification, but webhook delivery from the mock server happens
   via a background task with configurable delay. Tests use `wait_for_webhook(timeout=N)`
   with generous timeouts, but timing-sensitive assertions could become flaky on slow CI
   runners.

4. **No multi-region simulation.** The incident occurred in a single-region deployment,
   but a multi-region variant (where retries hit a different region's idempotency store)
   is architecturally possible. This would require a distributed test setup beyond the
   scope of this suite.

5. **Idempotency TTL testing uses sleep.** Test `IDEMP-006` waits 2 seconds for a 1-second
   TTL to expire. This is the only test that relies on wall-clock time for correctness.
   On overloaded CI runners, this could occasionally produce false passes or false failures.

---

## 6. Coverage Analysis

### 6.1 Test Coverage vs. Incident

The following table identifies which tests would have directly caught the MercadoRapido
double-charge bug (or its immediate symptoms) had they existed before the incident.

| Test ID | How It Catches the Bug |
|---------|----------------------|
| **RETRY-002** | Recreates the exact scenario: `response_lost` timeout followed by retry. Asserts the retry returns the original AUTHORIZED payment and that only one payment exists. This is the single most critical test in the suite. |
| **IDEMP-001** | Validates core idempotency: same key + same payload returns cached result. If this fails, every retry is a potential double-charge. |
| **IDEMP-008** | Key reuse after timeout: configures `response_lost`, lets the client timeout, then retries with the same key. Verifies the idempotency store was populated by the first (timed-out) request. |
| **IDEMP-009** | Concurrent submissions race condition: 10 simultaneous requests with the same key must produce exactly 1 payment. Without per-key locking, multiple payments would be created. |
| **HOOK-001** | Detects the webhook side-effect: despite retries, only 1 webhook should be delivered. A double-charge would trigger 2 webhooks. |
| **HOOK-005** | Idempotent cache hits must not emit webhooks. Without this, retries would flood the merchant with duplicate notifications. |

### 6.2 Extended Coverage Matrix

| Incident Variant | Tests Covering It | Coverage Level |
|-----------------|-------------------|----------------|
| Response lost, single retry | RETRY-002, IDEMP-008 | Full |
| Response lost, multiple retries | RETRY-004, RETRY-009 | Full |
| Concurrent retries (race condition) | IDEMP-009, RETRY-003, LOAD-002, LOAD-004 | Full |
| Soft decline then retry | RETRY-007 | Partial (single scenario) |
| Hard decline cached across retries | RETRY-008, IDEMP-007 | Full |
| Webhook duplication during retries | HOOK-001, HOOK-005 | Full |
| State corruption from concurrent operations | Concurrent state transition tests | Full |
| Cascade failure under partial outage | LOAD-003 | Partial (bounded concurrency) |

### 6.3 Gap Analysis

| Gap | Why It Exists | Mitigation |
|-----|--------------|------------|
| **Database-level idempotency** | Requires a real database (PostgreSQL, Redis) with unique constraints and distributed locks. The mock uses in-memory asyncio locks. | Separate integration test suite against staging database. |
| **Multi-region race conditions** | Requires deploying the idempotency store across multiple regions with replication lag. | Future work: multi-region simulation using Docker Compose with network partitioning. |
| **Long-running timeout scenarios (>30s)** | Bounded by pytest's 30-second default timeout and CI job limits. | The `test-load` Makefile target allows 120-second timeouts for extended scenarios. |
| **Real TLS/network failures** | Mock server runs over localhost HTTP. No TLS, no real TCP failures. | Future work: toxiproxy integration for network-level fault injection. |
| **Acquirer-specific response codes** | Mock server returns generic statuses. Real acquirers have hundreds of proprietary decline codes. | Future work: contract tests against acquirer sandbox environments. |
| **Mutation testing** | No automated verification that tests fail when production code is mutated. | Future work: integrate mutmut or cosmic-ray for mutation testing. |

---

## 7. Future Work

The following enhancements are planned or under consideration, ordered by expected impact.

### 7.1 Chaos Engineering Integration (toxiproxy)

Introduce [toxiproxy](https://github.com/Shopify/toxiproxy) between the test client and
the mock server to simulate real network-level failures:

- TCP connection resets mid-response
- Bandwidth throttling
- Latency injection with jitter
- Packet corruption

This would close the gap between the in-process mock and real-world network conditions.

### 7.2 Contract Testing Against Real Acquirer APIs

Build provider contract tests (using Pact or direct sandbox calls) to verify that:

- Acquirer sandbox responses match the schemas assumed by the mock server
- Idempotency key handling matches the mock's behavior
- Decline codes and error responses are correctly modeled

### 7.3 Performance Benchmarking Dashboard

Integrate Locust (already an optional dependency) to run sustained load tests and publish
results to a dashboard:

- Transactions per second at various concurrency levels
- P50/P95/P99 latency under load
- Idempotency lock contention metrics
- Error rate under degraded conditions

### 7.4 Mutation Testing

Introduce mutation testing (mutmut, cosmic-ray) to verify test effectiveness:

- Mutate the idempotency check logic and confirm tests fail
- Mutate the state transition validation and confirm tests detect it
- Target a mutation score of >90% for P0 test coverage

### 7.5 Multi-Region Simulation

Deploy the mock server in a multi-container Docker Compose setup with separate idempotency
stores per region, simulating:

- Replication lag between regions
- Failover from region A to region B mid-transaction
- Split-brain scenarios where both regions accept the same idempotency key

---

## 8. Running the Suite

### 8.1 Quick Reference

```bash
make install          # Install all dependencies (pip install -e ".[dev]")
make test             # Run full suite: pytest (excluding load) + Behave
make test-p0          # Run only P0 critical tests (fast CI gate, <30s)
make test-unit        # Run only pytest tests (no Behave)
make test-bdd         # Run only Behave BDD scenarios
make test-load        # Run load/stress tests (120s timeout)
make test-retry       # Run only timeout/retry tests
make test-idempotency # Run only idempotency tests
make test-webhook     # Run only webhook tests
make test-state       # Run only state transition tests
make collect          # Dry-run: collect all tests without executing
make report           # Generate and open Allure HTML report
make lint             # Run ruff linter and formatter checks
make clean            # Remove generated files and caches
```

### 8.2 Docker Execution

```bash
make docker-build     # Build Docker image
make docker-test      # Run full suite in Docker (mock-server + test-runner)
```

The `docker-compose.yml` starts the mock server as a service with a health check, then
runs the test-runner container which depends on mock-server readiness. Allure results are
volume-mounted for extraction.

### 8.3 CI/CD Integration

Recommended CI pipeline stages:

```
1. Lint          -> make lint
2. P0 Gate       -> make test-p0          # Fast, blocks merge on failure
3. Full Suite    -> make test             # Comprehensive, runs on merge queue
4. Load Tests    -> make test-load        # Periodic (nightly or weekly)
5. Report        -> make report           # Artifact upload
```

The P0 gate runs 14 tests in under 30 seconds and should block any pull request that
introduces a regression in double-charge prevention.

### 8.4 Test Markers

Tests can be filtered using pytest markers:

```bash
pytest tests/ -m "p0"                      # Only P0 critical tests
pytest tests/ -m "p0 and idempotency"      # P0 idempotency tests only
pytest tests/ -m "not load and not slow"   # Everything except load/slow
pytest tests/ -m "retry or idempotency"    # Retry + idempotency categories
```

Available markers are defined in `pyproject.toml`:

| Marker | Description |
|--------|-------------|
| `p0` | Critical priority -- catches the double-charge bug |
| `p1` | High priority -- important edge cases |
| `p2` | Medium priority -- defensive coverage |
| `idempotency` | Idempotency enforcement tests |
| `retry` | Timeout and retry behavior tests |
| `webhook` | Webhook delivery tests |
| `state` | State transition tests |
| `load` | Load and concurrency tests |
| `slow` | Tests that take >5 seconds |

---

## Appendix A: Test ID Reference

Complete list of all 47 tests with their IDs, priorities, and categories.

| ID | Priority | Category | Description |
|----|----------|----------|-------------|
| IDEMP-001 | P0 | Idempotency | Same key + same payload returns cached result |
| IDEMP-002 | P0 | Idempotency | Same key + different amount returns 409 |
| IDEMP-003 | P0 | Idempotency | Same key + different currency returns 409 |
| IDEMP-004 | P1 | Idempotency | Missing key generates server-side key |
| IDEMP-005 | P2 | Idempotency | Malformed keys rejected |
| IDEMP-006 | P1 | Idempotency | Expired key allows new payment |
| IDEMP-007 | P1 | Idempotency | Key reuse after decline returns cached decline |
| IDEMP-008 | P0 | Idempotency | Key reuse after timeout resolves correctly |
| IDEMP-009 | P0 | Idempotency | Concurrent submissions produce exactly 1 payment |
| IDEMP-010 | P2 | Idempotency | Cross-account key independence |
| RETRY-001 | P0 | Retry | Request never reached -- safe retry |
| RETRY-002 | P0 | Retry | Response lost -- NO double-charge |
| RETRY-003 | P0 | Retry | Still processing -- no race condition |
| RETRY-004 | P0 | Retry | Multiple timeouts -- exactly 1 authorization |
| RETRY-005 | P1 | Retry | Retry count limit |
| RETRY-006 | P2 | Retry | Exponential backoff timing |
| RETRY-007 | P1 | Retry | Soft decline allows retry |
| RETRY-008 | P1 | Retry | Hard decline prevents retry |
| RETRY-009 | P0 | Retry | Timeout then late success -- no duplicate |
| RETRY-010 | P2 | Retry | Network partition recovery |
| HOOK-001 | P0 | Webhook | Exactly 1 webhook despite retries |
| HOOK-002 | P1 | Webhook | Webhook payload accuracy |
| HOOK-003 | P1 | Webhook | Webhook logical ordering |
| HOOK-004 | P1 | Webhook | Webhook retries on endpoint failure |
| HOOK-005 | P0 | Webhook | No webhook for cache hits |
| HOOK-006 | P1 | Webhook | Webhook for late-resolved timeout |
| STATE-VT-01 | P1 | State | PENDING to AUTHORIZED |
| STATE-VT-02 | P1 | State | PENDING to DECLINED |
| STATE-VT-03 | P1 | State | PENDING to ERROR |
| STATE-VT-04 | P1 | State | PENDING to CANCELED |
| STATE-VT-05 | P1 | State | AUTHORIZED to CAPTURED |
| STATE-VT-06 | P1 | State | AUTHORIZED to REFUNDED |
| STATE-VT-07 | P1 | State | AUTHORIZED to CANCELED |
| STATE-VT-08 | P1 | State | CAPTURED to REFUNDED |
| STATE-VT-09 | P1 | State | PENDING to AUTHORIZED (explicit) |
| STATE-IT-01 | P1 | State | DECLINED to CAPTURED (rejected) |
| STATE-IT-02 | P1 | State | DECLINED to REFUNDED (rejected) |
| STATE-IT-03 | P1 | State | CANCELED to CAPTURED (rejected) |
| STATE-IT-04 | P1 | State | CANCELED to REFUNDED (rejected) |
| STATE-IT-05 | P1 | State | REFUNDED to CAPTURED (rejected) |
| STATE-IT-06 | P1 | State | REFUNDED to REFUNDED (rejected) |
| STATE-CC-01 | P0 | State | Concurrent capture + cancel serialized |
| STATE-CC-02 | P0 | State | Concurrent authorizations produce 1 payment |
| LOAD-001 | P2 | Load | 100 concurrent unique-key payments |
| LOAD-002 | P2 | Load | 50 concurrent same-key requests |
| LOAD-003 | P2 | Load | Sustained 20% timeout rate -- no cascade |
| LOAD-004 | P2 | Load | Mixed concurrent load -- store consistency |

---

## Appendix B: Project Structure

```
payment-retry-test-suite/
    src/
        mock_server/
            app.py                     # FastAPI entry point, lifespan management
            state.py                   # Singleton in-memory state store
            models/
                payment.py             # PaymentRecord, PaymentStatus, state machine
                webhook.py             # WebhookPayload model
            routes/
                payments.py            # POST/GET payments, refund, capture, cancel
                config.py              # /v1/mock/configure, /v1/mock/reset
                webhooks.py            # Background webhook delivery task
            behaviors/
                idempotency.py         # Per-key locking, payload hash, cached replay
                timeout.py             # 4 timeout scenarios (the core of the bug)
                intermittent.py        # Transient 502 failures
                rate_limit.py          # Counter-based 429 responses
    tests/
        conftest.py                    # Fixtures: server lifecycle, clients, factories
        test_idempotency.py            # 10 idempotency tests
        test_timeout_retry.py          # 10 timeout/retry tests
        test_webhook.py                # 6 webhook tests
        test_state_transitions.py      # 17 state transition tests (parametrized)
        test_load.py                   # 4 load/concurrency tests
        factories/
            payment_factory.py         # build_payment_request, unique_idempotency_key
            card_factory.py            # TestCard dataclasses, scenario cards
            webhook_factory.py         # build_webhook_payload, webhook_for_status
        helpers/
            retry_client.py            # PaymentRetryClient (SUT) with tenacity
            webhook_capture.py         # aiohttp-based webhook capture server
            assertions.py              # Domain-specific assertion helpers
        features/
            idempotency.feature        # 10 Behave scenarios
            timeout_retry.feature      # 10 Behave scenarios
            webhook_delivery.feature   # 6 Behave scenarios
            state_transitions.feature  # Scenario outlines for state matrix
            environment.py             # Behave hooks
        steps/
            common_steps.py            # Shared Given/When/Then steps
            retry_steps.py             # Retry-specific steps
            idempotency_steps.py       # Idempotency-specific steps
            webhook_steps.py           # Webhook-specific steps
    Makefile                           # Build, test, lint, report targets
    pyproject.toml                     # Dependencies, pytest config, markers
    Dockerfile                         # Container image for CI
    docker-compose.yml                 # Mock server + test runner services
    behave.ini                         # Behave configuration
```
