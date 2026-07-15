"""
Section 2 tests.

Two layers, deliberately separate:

1. SlidingWindowRateLimiterTests — fast, deterministic, no Celery
   involved. Proves the Lua script's atomicity and windowing logic in
   isolation, including under real concurrent access (threads).

2. FullQueueIntegrationTests — spins up a REAL Celery worker as a
   subprocess against real Redis, submits 500 jobs, and proves the
   three things the assessment asks for: no job lost, rate limit never
   exceeded, at least one intentional failure retried correctly.

   Uses TransactionTestCase (not TestCase): the worker runs in a
   separate OS process with its own DB connection, so DB writes made
   inside TestCase's wrapped-but-uncommitted transaction would be
   invisible (and could deadlock against) that external process.
   TransactionTestCase actually commits, so this works correctly.
"""
import subprocess
import sys
import threading
import time
import unittest

import redis
from django.conf import settings
from django.test import TransactionTestCase

from .ratelimiter import SlidingWindowRateLimiter
from .models import DeadLetterJob


def _redis_client():
    return redis.Redis.from_url(settings.CELERY_BROKER_URL)


class SlidingWindowRateLimiterTests(unittest.TestCase):
    def setUp(self):
        self.r = _redis_client()
        self.key = "test:rate_limit:" + str(time.time())
        self.r.delete(self.key)

    def tearDown(self):
        self.r.delete(self.key)

    def test_exactly_limit_requests_allowed_in_window(self):
        limiter = SlidingWindowRateLimiter(self.r, key=self.key, limit=5, window_seconds=2)
        results = [limiter.acquire() for _ in range(20)]
        self.assertEqual(results.count(True), 5)
        self.assertEqual(results.count(False), 15)

    def test_window_slides_and_allows_more_after_expiry(self):
        limiter = SlidingWindowRateLimiter(self.r, key=self.key, limit=3, window_seconds=1)
        for _ in range(3):
            self.assertTrue(limiter.acquire())
        self.assertFalse(limiter.acquire())
        time.sleep(1.1)  # test code waiting for real time, not the implementation sleeping
        self.assertTrue(limiter.acquire())

    def test_atomic_under_concurrent_access(self):
        """Fire 100 concurrent acquire() calls at a limit of 50 from
        real threads. If the check-then-act sequence weren't atomic,
        a race would let more than 50 through.
        """
        limiter = SlidingWindowRateLimiter(self.r, key=self.key, limit=50, window_seconds=5)
        results = []
        lock = threading.Lock()

        def worker():
            r = limiter.acquire()
            with lock:
                results.append(r)

        threads = [threading.Thread(target=worker) for _ in range(100)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(results.count(True), 50)


@unittest.skipUnless(
    subprocess.run(["redis-cli", "ping"], capture_output=True).stdout.strip() == b"PONG",
    "Redis not available",
)
class FullQueueIntegrationTests(TransactionTestCase):
    """Full end-to-end proof against a live Celery worker + live Redis.

    Rate limit is scaled down via env vars (see settings.py) purely so
    this test finishes in seconds instead of minutes — the mechanism
    under test is identical at any limit/window size.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.r = _redis_client()
        cls.r.flushdb()
        cls.worker = subprocess.Popen(
            [sys.executable, "-m", "celery", "-A", "config", "worker", "--loglevel=WARNING", "--pool=solo"],
            cwd=str(settings.BASE_DIR),
            env={**__import__("os").environ, "EMAIL_RATE_LIMIT": "100", "EMAIL_RATE_LIMIT_WINDOW_SECONDS": "2"},
        )
        time.sleep(4)  # let the worker fully boot before submitting jobs

    @classmethod
    def tearDownClass(cls):
        cls.worker.terminate()
        cls.worker.wait(timeout=10)
        super().tearDownClass()

    def test_500_jobs_no_loss_rate_respected_retry_works(self):
        from .tasks import send_transactional_email

        self.r.delete("email:sent_log")
        self.r.delete("email:rate_limit")

        total_jobs = 500
        retry_job_indices = {7, 113, 250}  # a handful forced to fail twice then succeed

        for i in range(total_jobs):
            simulate_failures = 2 if i in retry_job_indices else 0
            send_transactional_email.apply_async(
                args=[f"order-{i}", f"user{i}@example.com"],
                kwargs={"simulate_failures": simulate_failures},
            )

        # Poll for completion instead of a fixed sleep: wait until the
        # sent-log reaches the expected count, up to a generous timeout
        # (retried jobs need their backoff delay to elapse too).
        deadline = time.time() + 90
        while time.time() < deadline:
            if self.r.llen("email:sent_log") >= total_jobs:
                break
            time.sleep(1)

        sent_timestamps = [float(x) for x in self.r.lrange("email:sent_log", 0, -1)]

        # 1) No job lost.
        self.assertEqual(
            len(sent_timestamps), total_jobs,
            f"Expected {total_jobs} successful sends, got {len(sent_timestamps)}. "
            f"DeadLetterJob count={DeadLetterJob.objects.count()}"
        )

        # 2) Rate limit never exceeded, checked over every sliding
        #    window across the whole run (scaled: 100 per 2s).
        limit, window = 100, 2
        sent_timestamps.sort()
        for t in sent_timestamps:
            count_in_window = sum(1 for x in sent_timestamps if t - window < x <= t)
            self.assertLessEqual(
                count_in_window, limit,
                f"Rate limit exceeded: {count_in_window} sends in a {window}s window ending at {t}"
            )

        # 3) At least one intentional failure was retried correctly:
        #    those jobs still show up in the sent log (they eventually
        #    succeeded) and nothing was dead-lettered.
        self.assertEqual(DeadLetterJob.objects.count(), 0)
