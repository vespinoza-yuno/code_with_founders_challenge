Feature: Payment State Transitions
  As a payment gateway
  I need to enforce valid state transitions
  So that payments follow the correct lifecycle

  Background:
    Given a clean mock server state
    And the mock server is running
    And state transition validation is enabled

  @p1 @state
  Scenario Outline: Valid state transitions are accepted
    Given a payment exists with status "<initial_status>"
    When the payment action "<action>" is performed
    Then the payment status should be "<final_status>"

    Examples:
      | initial_status | action    | final_status |
      | PENDING        | authorize | AUTHORIZED   |
      | PENDING        | decline   | DECLINED     |
      | PENDING        | error     | ERROR        |
      | PENDING        | cancel    | CANCELED     |
      | AUTHORIZED     | capture   | CAPTURED     |
      | AUTHORIZED     | refund    | REFUNDED     |
      | AUTHORIZED     | cancel    | CANCELED     |
      | CAPTURED       | refund    | REFUNDED     |

  @p1 @state
  Scenario Outline: Invalid state transitions are rejected
    Given a payment exists with status "<initial_status>"
    When the payment action "<action>" is attempted
    Then the response should be 409 Conflict
    And the payment status should remain "<initial_status>"

    Examples:
      | initial_status | action    |
      | AUTHORIZED     | authorize |
      | DECLINED       | authorize |
      | DECLINED       | capture   |
      | CANCELED       | authorize |
      | REFUNDED       | capture   |
      | REFUNDED       | refund    |

  @p0 @state @catches_incident
  Scenario: Concurrent state transitions on same payment are serialized
    Given a payment exists with status "AUTHORIZED"
    When capture and cancel are attempted concurrently
    Then exactly 1 action should succeed
    And the other should receive 409 Conflict

  @p0 @state @catches_incident
  Scenario: Concurrent authorization attempts produce exactly 1 authorized payment
    When 5 concurrent authorization requests are sent for the same payment
    Then exactly 1 should be authorized
    And the rest should receive the cached result
