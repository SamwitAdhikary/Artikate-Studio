"""
Redis-backed sliding-window rate limiter.

Chosen over token bucket and fixed window — see DESIGN.md for the full
trade-off writeup. Short version: this is enforcing a HARD external
limit (the provider will throttle/ban us), so "never exceeded" has to
be exact, not approximate. A fixed window can let 2x the limit through
across a window boundary; a sliding window log cannot.

Atomicity is via a single Lua script (EVAL), not MULTI/EXEC. The reason:
this operation is "count entries, THEN conditionally add one" — a
branch based on a read. Plain MULTI/EXEC can't branch mid-transaction;
you'd need WATCH-based optimistic locking, which means retry loops
under contention. A Lua script runs as one atomic, single-threaded unit
on the Redis server itself, so the check-then-act race is impossible
by construction, with no retry loop required.
"""
import time
import uuid

import redis
from django.conf import settings


class RateLimitUnavailable(Exception):
    """Raised when Redis can't be reached. Callers should treat this as
    'do not send' (fail closed) — see DESIGN.md, 'Redis failure mode'.
    """


_ACQUIRE_SCRIPT = """
-- KEYS[1] = sorted set key
-- ARGV[1] = current time (float, seconds)
-- ARGV[2] = window size (seconds)
-- ARGV[3] = limit (max entries allowed in the window)
-- ARGV[4] = unique member id for this attempt

local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]

-- Drop entries older than the window. This is what makes it a sliding
-- window rather than a fixed one: the cutoff moves with 'now' on every
-- call, instead of resetting at fixed clock boundaries.
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)

local count = redis.call('ZCARD', key)

if count < limit then
    redis.call('ZADD', key, now, member)
    -- Expire the whole key a bit after the window so it self-cleans
    -- if this limiter key ever stops being used.
    redis.call('EXPIRE', key, window + 1)
    return 1
else
    return 0
end
"""


class SlidingWindowRateLimiter:
    def __init__(self, redis_client=None, key="email:rate_limit", limit=None, window_seconds=None):
        self.redis = redis_client or redis.Redis.from_url(settings.CELERY_BROKER_URL)
        self.key = key
        self.limit = limit if limit is not None else settings.EMAIL_RATE_LIMIT
        self.window = window_seconds if window_seconds is not None else settings.EMAIL_RATE_LIMIT_WINDOW_SECONDS
        self._script = self.redis.register_script(_ACQUIRE_SCRIPT)

    def acquire(self) -> bool:
        """Returns True if this call is allowed to proceed right now,
        False if the caller should back off and try again later.
        Raises RateLimitUnavailable if Redis itself is unreachable —
        the caller decides what to do (this module fails closed by
        design: no answer means no permission).
        """
        now = time.time()
        member = f"{now}:{uuid.uuid4().hex}"
        try:
            result = self._script(keys=[self.key], args=[now, self.window, self.limit, member])
        except redis.exceptions.RedisError as exc:
            raise RateLimitUnavailable(str(exc)) from exc
        return bool(result)

    def current_count(self) -> int:
        now = time.time()
        self.redis.zremrangebyscore(self.key, "-inf", now - self.window)
        return self.redis.zcard(self.key)
