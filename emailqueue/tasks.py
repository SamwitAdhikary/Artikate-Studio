import logging
import time

from celery import shared_task, Task

from .models import DeadLetterJob
from .provider import ProviderError, send_via_provider
from .ratelimiter import SlidingWindowRateLimiter, RateLimitUnavailable

logger = logging.getLogger(__name__)

# How long to wait before re-checking the rate limit when it's currently
# full. Short, because this isn't "the job failed" — it's "try again
# very soon", and Celery's broker (Redis) queues it in the meantime.
RATE_LIMIT_RECHECK_SECONDS = 2

MAX_PROVIDER_RETRIES = 5


class DeadLetterTask(Task):
    """Base class that routes permanently-failed jobs to DeadLetterJob
    instead of letting Celery just log-and-drop them.
    """

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        DeadLetterJob.objects.create(
            task_name=self.name,
            args=list(args),
            kwargs=kwargs,
            error=str(exc),
            retries_attempted=self.request.retries,
        )
        logger.error("Dead-lettered %s (task_id=%s) after %s retries: %s",
                     self.name, task_id, self.request.retries, exc)


@shared_task(bind=True, base=DeadLetterTask, max_retries=MAX_PROVIDER_RETRIES)
def send_transactional_email(self, order_id, email, simulate_failures=0):
    """Send one transactional email, respecting the provider's rate
    limit and retrying transient provider failures with backoff.

    `simulate_failures`: used only by tests to force the first N
    attempts to fail before succeeding, proving the retry path works.
    """
    limiter = SlidingWindowRateLimiter()

    try:
        allowed = limiter.acquire()
    except RateLimitUnavailable:
        # Fail closed: if we can't confirm we're under the limit, we
        # do not guess. Re-enqueue as a fresh task call (NOT a Celery
        # "retry" — see DESIGN.md on why these are kept separate) so
        # this doesn't eat into the 5 real-failure retries below.
        logger.warning("Redis unavailable for rate limiting; deferring send for order=%s", order_id)
        send_transactional_email.apply_async(
            args=[order_id, email], kwargs={"simulate_failures": simulate_failures},
            countdown=RATE_LIMIT_RECHECK_SECONDS,
        )
        return

    if not allowed:
        # Over budget right now — re-enqueue a fresh call, not a retry.
        send_transactional_email.apply_async(
            args=[order_id, email], kwargs={"simulate_failures": simulate_failures},
            countdown=RATE_LIMIT_RECHECK_SECONDS,
        )
        return

    if self.request.retries < simulate_failures:
        # Test-only hook: pretend the provider rejected this attempt.
        raise self.retry(exc=ProviderError("simulated transient failure"),
                          countdown=2 ** self.request.retries)

    try:
        send_via_provider(email, order_id)
    except ProviderError as exc:
        raise self.retry(exc=exc, countdown=2 ** self.request.retries)

    limiter.redis.rpush("email:sent_log", time.time())
    logger.info("Sent email for order=%s attempt=%s", order_id, self.request.retries + 1)
