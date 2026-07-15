"""Stand-in for the real third-party email API (SES/Sendgrid/etc).
Isolated in its own module so it's the one place that would be swapped
for a real HTTP call, and the one place tests monkeypatch to inject
failures.
"""


class ProviderError(Exception):
    """Raised when the (simulated) provider rejects/fails a send."""


def send_via_provider(to_email: str, order_id: str) -> None:
    # Real implementation would call the provider's HTTP API here.
    # No-op success path for the assessment.
    return None
