Feature: Timeout and Retry Behavior
  As a payment gateway
  I need to handle timeout scenarios correctly
  So that customers are never double-charged

  Background:
    Given a clean mock server state
    And the mock server is running

  @p0 @retry @catches_incident
  Scenario: RETRY-001 - Request never reached acquirer allows safe retry
    Given the mock server is configured for "never_reached" with timeout 30000ms
    When a payment of "100.00" "USD" is submitted with idempotency key "retry-001-key"
    And the client times out after 5000ms
    And the mock server is reconfigured for "normal" mode
    And the same payment is retried with the same idempotency key
    Then exactly 1 payment should be authorized
    And no double-charge should occur

  @p0 @retry @catches_incident @the_bug
  Scenario: RETRY-002 - Request succeeded but response lost causes no double-charge
    Given the mock server is configured for "response_lost" with timeout 15000ms
    When a payment of "100.00" "USD" is submitted with idempotency key "retry-002-key"
    And the client times out after 5000ms
    And the same payment is retried with the same idempotency key
    Then the retry should return the original authorized payment
    And the mock server should show exactly 1 authorized payment
    And no double-charge should occur

  @p0 @retry @catches_incident
  Scenario: RETRY-003 - Still processing when retry fires causes no race condition
    Given the mock server is configured for "still_processing" with timeout 15000ms
    When a payment of "100.00" "USD" is submitted with idempotency key "retry-003-key"
    And the client times out after 5000ms
    And the same payment is retried immediately
    Then both requests should resolve to the same payment
    And exactly 1 payment should exist in the system

  @p1 @retry @catches_incident
  Scenario: RETRY-004 - Multiple consecutive timeouts produce exactly 1 authorization
    Given the mock server is configured for "multiple_timeouts" with fail_count 3
    When a payment of "100.00" "USD" is submitted 4 times with the same idempotency key
    Then only the last attempt should succeed
    And exactly 1 authorized payment should exist
    And the mock server should show 4 requests received

  @p1 @retry
  Scenario: RETRY-005 - Retry count limit stops after max attempts
    Given the mock server is configured for "never_reached" with timeout 30000ms
    And the retry client is configured with max_retries 3
    When a payment of "100.00" "USD" is submitted
    Then the client should give up after 3 attempts
    And the payment should be in ERROR state

  @p2 @retry
  Scenario: RETRY-006 - Exponential backoff timing verification
    Given the mock server is configured for "multiple_timeouts" with fail_count 3
    And the retry client is configured with backoff_base 1000ms
    When a payment of "100.00" "USD" is submitted with retries enabled
    Then the retry intervals should follow exponential backoff
    And the intervals should be approximately 1000ms, 2000ms, 4000ms

  @p1 @retry
  Scenario: RETRY-007 - Soft decline allows retry
    Given the mock server is configured to return soft decline "INSUFFICIENT_FUNDS"
    When a payment of "100.00" "USD" is submitted
    And the payment is retried
    Then the retry should be accepted
    And the response should indicate the decline reason

  @p1 @retry
  Scenario: RETRY-008 - Hard decline prevents retry
    Given the mock server is configured to return hard decline "STOLEN_CARD"
    When a payment of "100.00" "USD" is submitted
    Then the payment should be declined
    And retrying should return the cached decline response
    And no new payment should be created

  @p0 @retry @catches_incident
  Scenario: RETRY-009 - Timeout then late success response causes no duplicate
    Given the mock server is configured for "response_lost" with timeout 8000ms
    When a payment of "100.00" "USD" is submitted with idempotency key "retry-009-key"
    And the client times out after 5000ms
    And we wait for the delayed response to complete
    And the same payment is retried with the same idempotency key
    Then exactly 1 authorized payment should exist
    And the retry should return the same payment ID

  @p2 @retry
  Scenario: RETRY-010 - Network partition recovery uses idempotency to prevent duplicates
    Given the mock server is configured for "intermittent" with fail_count 2
    When a payment of "100.00" "USD" is submitted with idempotency key "retry-010-key"
    And the first 2 attempts fail with network errors
    And the payment is retried a 3rd time with the same idempotency key
    Then the 3rd attempt should succeed
    And exactly 1 payment should be authorized
