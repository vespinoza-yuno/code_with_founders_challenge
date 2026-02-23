Feature: Webhook Delivery
  As a payment gateway
  I need to deliver webhooks reliably and accurately
  So that merchants receive exactly one notification per payment event

  Background:
    Given a clean mock server state
    And the mock server is running
    And the webhook capture server is listening

  @p0 @webhook @catches_incident
  Scenario: HOOK-001 - Exactly 1 webhook per payment despite retries
    Given the mock server is configured for "response_lost" with timeout 8000ms
    And webhooks are configured to deliver to the capture server
    When a payment of "100.00" "USD" is submitted with idempotency key "hook-001"
    And the client times out after 5000ms
    And the same payment is retried with the same idempotency key
    Then the webhook capture server should receive exactly 1 webhook
    And the webhook should have status "AUTHORIZED"

  @p1 @webhook
  Scenario: HOOK-002 - Webhook payload contains correct payment details
    Given webhooks are configured to deliver to the capture server
    When a payment of "250.50" "EUR" is submitted
    And we wait for the webhook to be delivered
    Then the webhook payload should contain amount "250.50"
    And the webhook payload should contain currency "EUR"
    And the webhook payload should contain status "AUTHORIZED"
    And the webhook payload should contain a valid payment ID

  @p1 @webhook
  Scenario: HOOK-003 - Webhooks arrive in logical order
    Given webhooks are configured to deliver to the capture server
    When a payment of "100.00" "USD" is submitted
    And the payment is then captured
    Then the webhooks should arrive in order: "AUTHORIZED" then "CAPTURED"

  @p1 @webhook
  Scenario: HOOK-004 - Webhook retries on endpoint failure
    Given the webhook capture server is configured to fail 2 times then succeed
    And webhooks are configured to deliver to the capture server
    When a payment of "100.00" "USD" is submitted
    And we wait for webhook delivery retries
    Then the webhook should eventually be delivered
    And the webhook delivery should show 3 total attempts

  @p0 @webhook @catches_incident
  Scenario: HOOK-005 - No webhook for idempotent cache hits
    Given webhooks are configured to deliver to the capture server
    When a payment of "100.00" "USD" is submitted with idempotency key "hook-005"
    And the same payment is submitted again with idempotency key "hook-005"
    And we wait for webhook delivery
    Then the webhook capture server should receive exactly 1 webhook

  @p1 @webhook @catches_incident
  Scenario: HOOK-006 - Webhook delivered for late-resolved timeout payment
    Given the mock server is configured for "response_lost" with timeout 8000ms
    And webhooks are configured to deliver to the capture server
    When a payment of "100.00" "USD" is submitted with idempotency key "hook-006"
    And the client times out after 5000ms
    And we wait for the payment to be processed internally
    Then the webhook capture server should receive exactly 1 webhook
    And the webhook should have status "AUTHORIZED"
