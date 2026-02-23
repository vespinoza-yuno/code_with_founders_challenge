Feature: Idempotency Enforcement
  As a payment gateway
  I need to enforce idempotency on payment requests
  So that duplicate submissions never create duplicate charges

  Background:
    Given a clean mock server state
    And the mock server is running
    And idempotency enforcement is enabled

  @p0 @idempotency @catches_incident
  Scenario: IDEMP-001 - Same key and payload returns cached result with single charge
    When a payment of "100.00" "USD" is submitted with idempotency key "idemp-001"
    And the same payment is submitted again with idempotency key "idemp-001"
    Then both responses should have the same payment ID
    And both responses should have status "AUTHORIZED"
    And exactly 1 payment should exist in the system

  @p0 @idempotency @catches_incident
  Scenario: IDEMP-002 - Same key with different amount returns 409 Conflict
    When a payment of "100.00" "USD" is submitted with idempotency key "idemp-002"
    And a payment of "200.00" "USD" is submitted with idempotency key "idemp-002"
    Then the second response should be 409 Conflict
    And the error should mention "payload mismatch"

  @p0 @idempotency @catches_incident
  Scenario: IDEMP-003 - Same key with different currency returns 409 Conflict
    When a payment of "100.00" "USD" is submitted with idempotency key "idemp-003"
    And a payment of "100.00" "EUR" is submitted with idempotency key "idemp-003"
    Then the second response should be 409 Conflict

  @p1 @idempotency
  Scenario: IDEMP-004 - Missing idempotency key generates server-side key
    When a payment of "100.00" "USD" is submitted without an idempotency key
    Then the response should include a server-generated idempotency key
    And the payment should be authorized

  @p2 @idempotency
  Scenario: IDEMP-005 - Malformed idempotency keys are rejected
    When a payment is submitted with an empty idempotency key
    Then the response should be 400 Bad Request
    When a payment is submitted with an idempotency key longer than 256 characters
    Then the response should be 400 Bad Request

  @p1 @idempotency
  Scenario: IDEMP-006 - Expired idempotency key allows new payment
    Given the idempotency TTL is set to 1 second
    When a payment of "100.00" "USD" is submitted with idempotency key "idemp-006"
    And we wait 2 seconds for the key to expire
    And a payment of "100.00" "USD" is submitted with idempotency key "idemp-006"
    Then 2 separate payments should exist in the system

  @p1 @idempotency
  Scenario: IDEMP-007 - Key reuse after decline returns cached decline
    Given the mock server is configured to decline payments
    When a payment of "100.00" "USD" is submitted with idempotency key "idemp-007"
    Then the response should have status "DECLINED"
    When the mock server is reconfigured for "normal" mode
    And a payment of "100.00" "USD" is submitted with idempotency key "idemp-007"
    Then the response should still be "DECLINED" from cache

  @p0 @idempotency @catches_incident
  Scenario: IDEMP-008 - Key reuse after timeout resolves correctly
    Given the mock server is configured for "response_lost" with timeout 8000ms
    When a payment of "100.00" "USD" is submitted with idempotency key "idemp-008"
    And the client times out after 5000ms
    And the mock server is reconfigured for "normal" mode
    And a payment of "100.00" "USD" is submitted with idempotency key "idemp-008"
    Then the response should return the original authorized payment
    And exactly 1 payment should exist

  @p0 @idempotency @catches_incident
  Scenario: IDEMP-009 - Concurrent submissions with same key produce exactly 1 payment
    When 10 concurrent payments of "100.00" "USD" are submitted with idempotency key "idemp-009"
    Then exactly 1 payment should be authorized
    And all 10 responses should reference the same payment ID

  @p2 @idempotency
  Scenario: IDEMP-010 - Same key across different accounts creates independent payments
    When a payment of "100.00" "USD" is submitted with idempotency key "idemp-010" for account "acct_001"
    And a payment of "100.00" "USD" is submitted with idempotency key "idemp-010" for account "acct_002"
    Then 2 separate payments should exist
    And each payment should belong to its respective account
