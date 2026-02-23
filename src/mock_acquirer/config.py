"""Configurable behavior model for the mock acquirer server."""


from pydantic import BaseModel, Field


class AcquirerBehavior(BaseModel):
    """Controls how the mock acquirer responds to authorization requests.

    Every field has a sensible default so that a freshly-created instance
    behaves like a simple "always-approve" acquirer with no latency.
    """

    # --- Latency ---------------------------------------------------------
    response_delay_ms: int = Field(
        default=0,
        ge=0,
        description="Fixed delay in milliseconds added before every response.",
    )
    response_delay_jitter_ms: int = Field(
        default=0,
        ge=0,
        description="Random jitter in milliseconds added on top of the fixed delay.",
    )
    timeout_on_first_attempt: bool = Field(
        default=False,
        description="Timeout on attempt 1, succeed on retry.",
    )
    timeout_on_all_attempts: bool = Field(
        default=False,
        description="Never respond (sleep 60s to exceed any client timeout).",
    )
    timeout_after_processing: bool = Field(
        default=False,
        description=(
            "KEY BUG SCENARIO: Process the payment then delay the response "
            "past the client timeout."
        ),
    )

    # --- Idempotency -----------------------------------------------------
    idempotency_mode: str = Field(
        default="enforce",
        pattern=r"^(enforce|ignore|return_different)$",
        description='One of "enforce", "ignore", or "return_different".',
    )

    # --- Response behavior -----------------------------------------------
    force_status: str | None = Field(
        default=None,
        description='Force a specific status: "authorized", "declined", or "failed".',
    )
    force_decline_reason: str | None = Field(
        default=None,
        description="Force a specific decline reason when status is declined.",
    )
    error_rate_percent: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        description="Percentage of requests that randomly return a 'failed' status.",
    )
    decline_rate_percent: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        description="Percentage of requests that randomly return a 'declined' status.",
    )
    force_http_status: int | None = Field(
        default=None,
        ge=100,
        le=599,
        description="Return this HTTP status code instead of the normal response.",
    )

    # --- Webhook ---------------------------------------------------------
    webhook_url: str | None = Field(
        default=None,
        description="URL to deliver webhook notifications to.",
    )
    webhook_delay_ms: int = Field(
        default=100,
        ge=0,
        description="Delay in milliseconds before sending the webhook.",
    )
    webhook_duplicate_count: int = Field(
        default=1,
        ge=1,
        description="Number of webhook copies to deliver (simulates duplicates).",
    )
    webhook_enabled: bool = Field(
        default=True,
        description="Master switch for webhook delivery.",
    )
    webhook_fail_delivery: bool = Field(
        default=False,
        description="Simulate a webhook delivery failure (do not actually send).",
    )

    # --- Acquirer profile (stretch) --------------------------------------
    acquirer_profile: str | None = Field(
        default=None,
        description="Named acquirer profile for preconfigured behavior sets.",
    )
