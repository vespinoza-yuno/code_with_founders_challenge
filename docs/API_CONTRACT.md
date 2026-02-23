# Payment Retry Mock Server - API Contract

## Overview

This document describes the API contract for the mock payment server used by the payment retry test suite. The mock server simulates a payment acquirer/processor and provides configurable behaviors for testing timeout, retry, idempotency, webhook, and state transition scenarios.

**Base URL:** `http://localhost:8080`

**Content-Type:** `application/json` (all requests and responses)

---

## Table of Contents

1. [Authentication](#authentication)
2. [Common Headers](#common-headers)
3. [Payment Endpoints](#payment-endpoints)
   - [Create Payment](#1-create-payment)
   - [Get Payment](#2-get-payment)
   - [Refund Payment](#3-refund-payment)
   - [Capture Payment](#4-capture-payment)
   - [Cancel Payment](#5-cancel-payment)
4. [Mock Control Endpoints](#mock-control-endpoints)
   - [Configure Scenario](#6-configure-scenario)
   - [Reset State](#7-reset-state)
   - [Get Request Log](#8-get-request-log)
   - [Get Request Count](#9-get-request-count)
   - [Get Delivered Webhooks](#10-get-delivered-webhooks)
5. [Idempotency](#idempotency)
6. [Test Scenarios](#test-scenarios)
7. [Payment State Machine](#payment-state-machine)
8. [Webhook Delivery](#webhook-delivery)
9. [Error Responses](#error-responses)

---

## Authentication

The mock server does not enforce authentication by default. For tests that require auth headers, include:

```
Authorization: Bearer test-api-key
```

---

## Common Headers

| Header | Required | Description |
|--------|----------|-------------|
| `Content-Type` | Yes | Must be `application/json` |
| `Idempotency-Key` | Recommended | Unique key for idempotent request handling (max 256 chars) |
| `X-Account-Id` | No | Account identifier for multi-tenant idempotency scoping |
| `X-Request-Id` | No | Client-generated request trace ID |

---

## Payment Endpoints

### 1. Create Payment

Creates a new payment or returns a cached result if the idempotency key matches a previous request.

**Endpoint:** `POST /v1/payments`

**Request Body:**

```json
{
  "amount": "100.00",
  "currency": "USD",
  "payment_method": {
    "type": "CARD",
    "card": {
      "number": "4111111111111111",
      "expiration_month": 12,
      "expiration_year": 30,
      "security_code": "123",
      "holder_name": "TEST USER"
    }
  },
  "idempotency_key": "unique-request-key-001",
  "merchant_reference": "order-12345",
  "customer": {
    "id": "cust_001",
    "email": "customer@example.com",
    "first_name": "John",
    "last_name": "Doe",
    "phone": "+1234567890"
  },
  "description": "Test payment for order 12345"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `amount` | string | Yes | Payment amount as a decimal string (e.g., `"100.00"`) |
| `currency` | string | Yes | ISO 4217 currency code (e.g., `"USD"`, `"EUR"`, `"MXN"`) |
| `payment_method` | object | Yes | Payment method details |
| `payment_method.type` | string | Yes | Payment method type: `"CARD"` |
| `payment_method.card` | object | Yes | Card details (when type is `"CARD"`) |
| `payment_method.card.number` | string | Yes | Card number (PAN) |
| `payment_method.card.expiration_month` | integer | Yes | Expiration month (1-12) |
| `payment_method.card.expiration_year` | integer | Yes | Expiration year (2-digit) |
| `payment_method.card.security_code` | string | Yes | CVV/CVC code |
| `payment_method.card.holder_name` | string | Yes | Cardholder name |
| `idempotency_key` | string | Recommended | Client-provided idempotency key (max 256 chars). If omitted, the server generates one. |
| `merchant_reference` | string | No | Merchant-defined reference for the payment |
| `customer` | object | No | Customer details |
| `customer.id` | string | No | Merchant's customer identifier |
| `customer.email` | string | No | Customer email address |
| `customer.first_name` | string | No | Customer first name |
| `customer.last_name` | string | No | Customer last name |
| `customer.phone` | string | No | Customer phone number |
| `description` | string | No | Human-readable description of the payment |

**Response (201 Created):**

```json
{
  "id": "pay_abc123def456",
  "status": "AUTHORIZED",
  "sub_status": "APPROVED",
  "amount": "100.00",
  "currency": "USD",
  "authorization_code": "AUTH-789012",
  "created_at": "2026-02-23T10:30:00Z",
  "idempotency_key": "unique-request-key-001",
  "merchant_reference": "order-12345",
  "transactions": [
    {
      "id": "txn_xyz789",
      "type": "AUTHORIZATION",
      "status": "APPROVED",
      "amount": "100.00",
      "currency": "USD",
      "created_at": "2026-02-23T10:30:00Z",
      "provider_status": "approved",
      "provider_reference": "prov-ref-001"
    }
  ]
}
```

| Field | Type | Description |
|-------|------|-------------|
| `id` | string | Unique payment identifier (format: `pay_*`) |
| `status` | string | Payment status (see [Payment Statuses](#payment-statuses)) |
| `sub_status` | string | Detailed sub-status (see [Payment Sub-Statuses](#payment-sub-statuses)) |
| `amount` | string | Payment amount |
| `currency` | string | Currency code |
| `authorization_code` | string | Authorization code from acquirer (present when AUTHORIZED) |
| `created_at` | string | ISO 8601 timestamp of payment creation |
| `idempotency_key` | string | The idempotency key used (client-provided or server-generated) |
| `merchant_reference` | string | Merchant reference if provided |
| `transactions` | array | List of transaction records |
| `transactions[].id` | string | Transaction identifier (format: `txn_*`) |
| `transactions[].type` | string | Transaction type: `AUTHORIZATION`, `CAPTURE`, `REFUND`, `CANCEL` |
| `transactions[].status` | string | Transaction status |
| `transactions[].amount` | string | Transaction amount |
| `transactions[].currency` | string | Transaction currency |
| `transactions[].created_at` | string | ISO 8601 timestamp |
| `transactions[].provider_status` | string | Raw status from provider |
| `transactions[].provider_reference` | string | Provider's reference ID |

---

### 2. Get Payment

Retrieves the current state of a payment by its ID.

**Endpoint:** `GET /v1/payments/{payment_id}`

**Path Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `payment_id` | string | The payment ID (e.g., `pay_abc123def456`) |

**Response (200 OK):**

Returns the same payment object structure as [Create Payment](#1-create-payment).

**Response (404 Not Found):**

```json
{
  "error": {
    "code": "PAYMENT_NOT_FOUND",
    "message": "Payment with ID 'pay_nonexistent' was not found"
  }
}
```

---

### 3. Refund Payment

Refunds a previously captured or authorized payment.

**Endpoint:** `POST /v1/payments/{payment_id}/refund`

**Path Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `payment_id` | string | The payment ID to refund |

**Request Body:**

```json
{
  "amount": "100.00",
  "currency": "USD",
  "reason": "REQUESTED_BY_CUSTOMER",
  "merchant_reference": "refund-order-12345"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `amount` | string | No | Amount to refund. If omitted, refunds the full amount. |
| `currency` | string | Conditional | Required if `amount` is provided |
| `reason` | string | No | Reason for refund: `REQUESTED_BY_CUSTOMER`, `DUPLICATE`, `FRAUDULENT`, `OTHER` |
| `merchant_reference` | string | No | Merchant reference for the refund |

**Response (200 OK):**

Returns the updated payment object with status `REFUNDED` and a new `REFUND` transaction in the `transactions` array.

**Response (409 Conflict):**

Returned when the payment is not in a refundable state (e.g., already refunded, declined, or pending).

```json
{
  "error": {
    "code": "INVALID_STATE_TRANSITION",
    "message": "Cannot refund payment in status DECLINED",
    "current_status": "DECLINED",
    "attempted_action": "refund"
  }
}
```

---

### 4. Capture Payment

Captures a previously authorized payment.

**Endpoint:** `POST /v1/payments/{payment_id}/capture`

**Path Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `payment_id` | string | The payment ID to capture |

**Request Body:**

```json
{
  "amount": "100.00",
  "currency": "USD",
  "merchant_reference": "capture-order-12345"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `amount` | string | Yes | Amount to capture |
| `currency` | string | Yes | Currency code |
| `merchant_reference` | string | No | Merchant reference for the capture |

**Response (200 OK):**

Returns the updated payment object with status `CAPTURED` and a new `CAPTURE` transaction in the `transactions` array.

**Response (409 Conflict):**

Returned when the payment is not in a capturable state.

```json
{
  "error": {
    "code": "INVALID_STATE_TRANSITION",
    "message": "Cannot capture payment in status CAPTURED",
    "current_status": "CAPTURED",
    "attempted_action": "capture"
  }
}
```

---

### 5. Cancel Payment

Cancels/voids an authorized payment before capture.

**Endpoint:** `POST /v1/payments/{payment_id}/cancel`

**Path Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `payment_id` | string | The payment ID to cancel |

**Request Body:**

```json
{
  "reason": "REQUESTED_BY_CUSTOMER",
  "merchant_reference": "cancel-order-12345"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `reason` | string | No | Reason for cancellation: `REQUESTED_BY_CUSTOMER`, `DUPLICATE`, `FRAUDULENT`, `OTHER` |
| `merchant_reference` | string | No | Merchant reference for the cancellation |

**Response (200 OK):**

Returns the updated payment object with status `CANCELED` and a new `CANCEL` transaction in the `transactions` array.

**Response (409 Conflict):**

Returned when the payment is not in a cancellable state.

---

## Mock Control Endpoints

These endpoints control the mock server's behavior for testing. They are not part of the real payment API.

### 6. Configure Scenario

Configures the mock server to simulate a specific test scenario.

**Endpoint:** `POST /v1/mock/configure`

**Request Body:**

```json
{
  "scenario": "response_lost",
  "timeout_ms": 15000,
  "fail_count": 0,
  "decline_code": null,
  "decline_type": null,
  "webhook_config": {
    "url": "http://localhost:9090/webhooks",
    "fail_count": 0,
    "retry_count": 3,
    "retry_interval_ms": 1000
  },
  "idempotency_ttl_seconds": 86400
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `scenario` | string | Yes | Scenario name (see [Test Scenarios](#test-scenarios)) |
| `timeout_ms` | integer | No | Simulated processing delay in milliseconds |
| `fail_count` | integer | No | Number of requests that should fail before succeeding |
| `decline_code` | string | No | Decline reason code (e.g., `"INSUFFICIENT_FUNDS"`, `"STOLEN_CARD"`) |
| `decline_type` | string | No | `"soft"` (retryable) or `"hard"` (non-retryable) |
| `webhook_config` | object | No | Webhook delivery configuration |
| `webhook_config.url` | string | No | URL to deliver webhooks to |
| `webhook_config.fail_count` | integer | No | Number of webhook delivery failures to simulate before succeeding |
| `webhook_config.retry_count` | integer | No | Maximum webhook delivery retry attempts |
| `webhook_config.retry_interval_ms` | integer | No | Interval between webhook delivery retries |
| `idempotency_ttl_seconds` | integer | No | Idempotency key TTL in seconds (default: 86400 = 24h) |

**Response (200 OK):**

```json
{
  "status": "configured",
  "scenario": "response_lost",
  "settings": {
    "timeout_ms": 15000,
    "fail_count": 0,
    "decline_code": null,
    "decline_type": null
  }
}
```

---

### 7. Reset State

Resets all mock server state including configured scenarios, stored payments, idempotency keys, request logs, and webhook records.

**Endpoint:** `POST /v1/mock/reset`

**Request Body:** None (empty body or `{}`)

**Response (200 OK):**

```json
{
  "status": "reset",
  "cleared": {
    "payments": 5,
    "idempotency_keys": 3,
    "request_log": 12,
    "webhooks": 2,
    "scenario": "normal"
  }
}
```

---

### 8. Get Request Log

Returns the complete log of all payment requests received by the mock server. Useful for verifying retry counts and request patterns.

**Endpoint:** `GET /v1/mock/requests`

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `idempotency_key` | string | Filter by idempotency key |
| `payment_id` | string | Filter by payment ID |
| `since` | string | ISO 8601 timestamp to filter from |

**Response (200 OK):**

```json
{
  "requests": [
    {
      "id": "req_001",
      "timestamp": "2026-02-23T10:30:00Z",
      "method": "POST",
      "path": "/v1/payments",
      "idempotency_key": "retry-001-key",
      "payload_hash": "sha256:abc123...",
      "response_status": 201,
      "response_time_ms": 150,
      "payment_id": "pay_abc123def456",
      "scenario_applied": "normal",
      "was_idempotent_hit": false
    },
    {
      "id": "req_002",
      "timestamp": "2026-02-23T10:30:05Z",
      "method": "POST",
      "path": "/v1/payments",
      "idempotency_key": "retry-001-key",
      "payload_hash": "sha256:abc123...",
      "response_status": 201,
      "response_time_ms": 5,
      "payment_id": "pay_abc123def456",
      "scenario_applied": "normal",
      "was_idempotent_hit": true
    }
  ],
  "total": 2
}
```

---

### 9. Get Request Count

Returns the count of requests received, optionally filtered.

**Endpoint:** `GET /v1/mock/requests/count`

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `idempotency_key` | string | Filter by idempotency key |
| `payment_id` | string | Filter by payment ID |
| `status` | string | Filter by payment status in response |

**Response (200 OK):**

```json
{
  "count": 4,
  "filter": {
    "idempotency_key": "retry-004-key"
  }
}
```

---

### 10. Get Delivered Webhooks

Returns all webhooks that have been delivered (or attempted) by the mock server.

**Endpoint:** `GET /v1/mock/webhooks`

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `payment_id` | string | Filter by payment ID |
| `status` | string | Filter by delivery status: `delivered`, `failed`, `pending` |

**Response (200 OK):**

```json
{
  "webhooks": [
    {
      "id": "whk_001",
      "payment_id": "pay_abc123def456",
      "event_type": "payment.authorized",
      "status": "delivered",
      "payload": {
        "id": "pay_abc123def456",
        "status": "AUTHORIZED",
        "sub_status": "APPROVED",
        "amount": "100.00",
        "currency": "USD"
      },
      "delivery_attempts": [
        {
          "attempt": 1,
          "timestamp": "2026-02-23T10:30:01Z",
          "response_status": 200,
          "success": true
        }
      ],
      "created_at": "2026-02-23T10:30:00Z",
      "delivered_at": "2026-02-23T10:30:01Z"
    }
  ],
  "total": 1
}
```

---

## Idempotency

The mock server enforces idempotency on the `POST /v1/payments` endpoint using the `Idempotency-Key` header or the `idempotency_key` field in the request body.

### Rules

1. **Same key + same payload** -- Returns the cached response from the original request. No new payment is created. HTTP status matches the original response.

2. **Same key + different payload** -- Returns `409 Conflict` with error code `IDEMPOTENCY_PAYLOAD_MISMATCH`. The payload comparison is based on a SHA-256 hash of the canonical JSON representation of the following fields: `amount`, `currency`, `payment_method`, `merchant_reference`.

3. **Missing key** -- The server generates a UUID v4 idempotency key and includes it in the response. The generated key functions identically to a client-provided key.

4. **Empty string key** -- Returns `400 Bad Request`. Idempotency keys must be non-empty.

5. **Key longer than 256 characters** -- Returns `400 Bad Request`.

6. **Key expiration** -- Idempotency keys expire after the configured TTL (default: 86400 seconds / 24 hours). After expiration, the same key can be reused to create a new payment.

7. **Multi-tenant scoping** -- When `X-Account-Id` is provided, idempotency keys are scoped per account. The same key used by different accounts creates independent payments.

### Idempotency During In-Flight Requests

When a request is still being processed and a retry with the same idempotency key arrives:

- If the original request has not yet produced a result, the retry receives a `202 Accepted` response with status `PENDING` and the same payment ID.
- Once the original request completes, subsequent retries return the final cached result.

---

## Test Scenarios

Configure these scenarios via `POST /v1/mock/configure`.

### `normal`

Default behavior. Payments are processed immediately and responses are returned without delay.

| Property | Value |
|----------|-------|
| Processing delay | None |
| Success rate | 100% |
| Response | Immediate |

### `response_lost`

The payment is processed and authorized internally, but the HTTP response is delayed beyond the client's timeout threshold. Simulates the scenario where the acquirer processes the payment but the response never reaches the gateway.

| Property | Value |
|----------|-------|
| Processing delay | `timeout_ms` (response delayed) |
| Payment created | Yes (internally authorized) |
| Response | Delayed beyond client timeout |
| Webhook | Delivered normally |

**Critical test case:** This is the primary double-charge scenario. If the retry creates a second payment instead of returning the idempotent cached result, a double-charge occurs.

### `never_reached`

The request never reaches the acquirer. The mock server holds the connection open for `timeout_ms` without processing anything. No payment is created.

| Property | Value |
|----------|-------|
| Processing delay | `timeout_ms` (connection held open) |
| Payment created | No |
| Response | None (timeout) |

**Expected behavior:** Retry is safe because no payment was created on the first attempt.

### `still_processing`

The payment is received and begins processing, but takes longer than the client's timeout to complete. The payment is in a `PENDING` state when the retry arrives.

| Property | Value |
|----------|-------|
| Processing delay | `timeout_ms` (slow processing) |
| Payment created | Yes (in PENDING state) |
| Response | Delayed beyond client timeout |

**Expected behavior:** Retry should return the in-flight payment (same ID) rather than creating a new one.

### `multiple_timeouts`

The first N requests (controlled by `fail_count`) time out. The request after `fail_count` failures succeeds normally.

| Property | Value |
|----------|-------|
| Failures before success | `fail_count` |
| Payment created | Only on the successful request |
| Response | Timeout for first N, then normal |

### `intermittent`

The first N requests (controlled by `fail_count`) fail with network-level errors (connection reset, TCP timeout). The request after `fail_count` failures succeeds normally.

| Property | Value |
|----------|-------|
| Failures before success | `fail_count` |
| Error type | Network errors (connection reset) |
| Payment created | Only on the successful request |

### `rate_limit`

Returns HTTP `429 Too Many Requests` with a `Retry-After` header. Used to test rate-limit handling and backoff behavior.

| Property | Value |
|----------|-------|
| HTTP status | 429 |
| Response header | `Retry-After: <seconds>` |
| Payment created | No |

**Response:**

```json
{
  "error": {
    "code": "RATE_LIMIT_EXCEEDED",
    "message": "Too many requests. Retry after the specified interval.",
    "retry_after_seconds": 5
  }
}
```

---

## Payment State Machine

### Payment Statuses

| Status | Description |
|--------|-------------|
| `PENDING` | Payment has been received and is being processed |
| `AUTHORIZED` | Payment has been authorized by the acquirer |
| `DECLINED` | Payment was declined by the acquirer |
| `ERROR` | An error occurred during processing |
| `CANCELED` | Payment was canceled/voided |
| `CAPTURED` | Authorized payment has been captured |
| `REFUNDED` | Payment has been refunded |

### Payment Sub-Statuses

| Sub-Status | Applicable Statuses | Description |
|------------|---------------------|-------------|
| `APPROVED` | AUTHORIZED, CAPTURED | Successfully processed |
| `INSUFFICIENT_FUNDS` | DECLINED | Soft decline - retryable |
| `STOLEN_CARD` | DECLINED | Hard decline - not retryable |
| `EXPIRED_CARD` | DECLINED | Hard decline - not retryable |
| `INVALID_CVV` | DECLINED | Soft decline - retryable |
| `DO_NOT_HONOR` | DECLINED | Hard decline - not retryable |
| `PROCESSING_ERROR` | ERROR | Transient error - retryable |
| `TIMEOUT` | ERROR | Processing timeout |
| `NETWORK_ERROR` | ERROR | Network connectivity issue |
| `REQUESTED_BY_CUSTOMER` | CANCELED, REFUNDED | Customer-initiated action |
| `DUPLICATE` | CANCELED, REFUNDED | Duplicate payment |
| `FRAUDULENT` | CANCELED, REFUNDED | Suspected fraud |

### Valid State Transitions

```
                        +----------+
                   +--->| DECLINED |
                   |    +----------+
                   |
  +--------+       |    +------------+       +----------+
  | PENDING |---+---+--->| AUTHORIZED |---+--->| CAPTURED |---+--->+----------+
  +--------+   |   |    +------------+   |   +----------+   |    | REFUNDED |
               |   |         |           |                  +--->+----------+
               |   |         +-----------+---+--->+----------+
               |   |                          |   | CANCELED |
               |   |                          +-->+----------+
               |   |    +-------+
               |   +--->| ERROR |
               |        +-------+
               |
               |        +----------+
               +------->| CANCELED |
                        +----------+
```

### Transition Table

| From | To | Trigger |
|------|----|---------|
| `PENDING` | `AUTHORIZED` | Payment authorized by acquirer |
| `PENDING` | `DECLINED` | Payment declined by acquirer |
| `PENDING` | `ERROR` | Processing error or timeout |
| `PENDING` | `CANCELED` | Canceled before processing completes |
| `AUTHORIZED` | `CAPTURED` | Capture request |
| `AUTHORIZED` | `REFUNDED` | Refund request (auth reversal) |
| `AUTHORIZED` | `CANCELED` | Cancel/void request |
| `CAPTURED` | `REFUNDED` | Refund request |

### Invalid Transitions

Any transition not listed in the table above is invalid and returns `409 Conflict`:

```json
{
  "error": {
    "code": "INVALID_STATE_TRANSITION",
    "message": "Cannot transition from DECLINED to AUTHORIZED",
    "current_status": "DECLINED",
    "attempted_action": "authorize",
    "valid_transitions": []
  }
}
```

**Examples of invalid transitions:**
- `AUTHORIZED` -> `AUTHORIZED` (cannot re-authorize)
- `DECLINED` -> `AUTHORIZED` (cannot authorize a declined payment)
- `DECLINED` -> `CAPTURED` (cannot capture a declined payment)
- `CANCELED` -> `AUTHORIZED` (cannot authorize a canceled payment)
- `REFUNDED` -> `CAPTURED` (cannot capture a refunded payment)
- `REFUNDED` -> `REFUNDED` (cannot refund again)

---

## Webhook Delivery

When webhooks are configured via `POST /v1/mock/configure`, the mock server delivers webhook notifications for payment state changes.

### Webhook Payload

```json
{
  "id": "whk_evt_001",
  "type": "payment.authorized",
  "created_at": "2026-02-23T10:30:01Z",
  "data": {
    "id": "pay_abc123def456",
    "status": "AUTHORIZED",
    "sub_status": "APPROVED",
    "amount": "100.00",
    "currency": "USD",
    "authorization_code": "AUTH-789012",
    "idempotency_key": "unique-request-key-001",
    "merchant_reference": "order-12345"
  }
}
```

### Webhook Event Types

| Event | Triggered When |
|-------|---------------|
| `payment.authorized` | Payment moves to AUTHORIZED |
| `payment.declined` | Payment moves to DECLINED |
| `payment.captured` | Payment moves to CAPTURED |
| `payment.refunded` | Payment moves to REFUNDED |
| `payment.canceled` | Payment moves to CANCELED |
| `payment.error` | Payment moves to ERROR |

### Webhook Delivery Rules

1. **Exactly once per state change** -- Each payment state transition triggers exactly one webhook. Idempotent cache hits do NOT trigger additional webhooks.

2. **Retry on failure** -- If the webhook endpoint returns a non-2xx response, the mock server retries delivery according to the configured `retry_count` and `retry_interval_ms`.

3. **Ordering** -- Webhooks for the same payment are delivered in the order the state transitions occurred (e.g., `payment.authorized` before `payment.captured`).

4. **Late-resolved payments** -- When a payment is authorized internally but the HTTP response was lost (the `response_lost` scenario), the webhook is still delivered based on the internal state change.

---

## Error Responses

All error responses follow a consistent format:

```json
{
  "error": {
    "code": "ERROR_CODE",
    "message": "Human-readable error description",
    ...additional fields depending on the error
  }
}
```

### Error Codes

| Code | HTTP Status | Description |
|------|-------------|-------------|
| `PAYMENT_NOT_FOUND` | 404 | The specified payment ID does not exist |
| `INVALID_STATE_TRANSITION` | 409 | The requested action is not valid for the current payment state |
| `IDEMPOTENCY_PAYLOAD_MISMATCH` | 409 | The idempotency key was used with a different payload |
| `INVALID_IDEMPOTENCY_KEY` | 400 | The idempotency key is empty or exceeds 256 characters |
| `INVALID_REQUEST` | 400 | The request body is malformed or missing required fields |
| `RATE_LIMIT_EXCEEDED` | 429 | Too many requests; retry after the specified interval |
| `INTERNAL_ERROR` | 500 | An unexpected error occurred in the mock server |

### HTTP Status Code Summary

| Status | Meaning |
|--------|---------|
| `200` | Success (GET, actions on existing payments) |
| `201` | Created (new payment) |
| `202` | Accepted (payment is still processing, retry hit in-flight request) |
| `400` | Bad Request (malformed input, invalid idempotency key) |
| `404` | Not Found (payment does not exist) |
| `409` | Conflict (invalid state transition, idempotency payload mismatch) |
| `429` | Too Many Requests (rate limited) |
| `500` | Internal Server Error |
