# DESIGN.md — Section 2: Rate-Limited Async Job Queue

## 1. Architecture choice: Celery + Redis vs Django-Q vs custom

| | Celery + Redis | Django-Q(2) | Custom (DB-polling) |
|---|---|---|---|
| Retry + exponential backoff | Built in (`self.retry`, `retry_backoff`) | Built in, less configurable | Have to build it |
| Broker durability | Redis persists queued messages; survives worker crash | Same options (Redis/ORM broker) | Depends entirely on your own table design |
| Ecosystem / maturity | Very mature, huge docs/community, used at this kind of scale everywhere | Smaller community, Django-specific | None — all risk is yours |
| Operational cost | Extra moving part (broker + worker process to run/monitor) | Same, or DB-only broker (simpler infra, worse throughput) | Simplest infra, but reinvents a lot |
| Fits "2,000 requests in 10s" burst | Yes — broker absorbs bursts, workers drain at controlled rate | Yes, if using Redis broker; DB-broker mode struggles under burst write load | Only as good as your polling interval allows |

**Chosen: Celery + Redis.** The core requirement — absorb a burst, drain
it at a fixed external rate, survive a crash mid-job — is exactly
Celery's core use case, and Redis as a broker gives durable queuing
without standing up a heavier broker (RabbitMQ) for a workload this
size. Django-Q2 is a reasonable second choice for a Django-only shop
wanting fewer new concepts, but has a smaller ecosystem for retry/backoff
tuning. A custom DB-polling queue was ruled out — durability, retry
correctness, and burst handling all have to be reimplemented and
carefully tested, for no benefit over an existing, battle-tested tool.

**Trade-off accepted:** Celery + Redis means Redis is now a dependency
in two roles at once — message broker AND rate-limit counter store (see
§2). A Redis outage affects both simultaneously. This is flagged
explicitly, not hidden — see "Redis failure mode" below.

## 2. Rate limiter: sliding window (Redis sorted set)

Of the three patterns in the brief:

- **Fixed window (INCR + EXPIRE)** — rejected. It resets on a clock
  boundary, so up to `2x` the limit can pass across a boundary (200 at
  59.9s, another 200 at 60.1s = 400 in 200ms). For a hard external
  limit where "never exceeded" is a real requirement, not a nice-to-have,
  this is disqualifying.
- **Token bucket (DECR + TTL)** — close second. Smooths bursts well and
  is cheaper (one counter, not one entry per request). Rejected mainly
  because reasoning about "was the limit ever exceeded" requires
  reasoning about refill timing, which is more subtle to prove correct
  than "count entries in the last N seconds."
- **Sliding window log (sorted set) — chosen.** Every allowed send is
  one entry in a Redis sorted set, scored by timestamp. To check/admit
  a new send: drop entries older than the window, count what's left,
  admit only if under the limit. This gives an *exact* count of requests
  in the trailing window at all times — the property this task actually
  needs. Cost: one sorted-set entry per request in the window (200
  entries max at any time, at this scale — trivial for Redis).

### Atomicity

Implemented as a single Lua script (`EVAL`), not `MULTI`/`EXEC`. The
operation is "count, THEN conditionally add" — a branch based on a read.
Plain `MULTI`/`EXEC` batches commands but can't branch on a value read
mid-transaction; that needs `WATCH`-based optimistic locking, which
means detecting conflicts and retrying in a loop under contention. A Lua
script runs as one atomic, single-threaded unit on the Redis server
itself — the race between "check" and "act" is impossible by
construction, no retry loop needed. Proven under real concurrent load in
`emailqueue/tests.py::test_atomic_under_concurrent_access` (100 threads,
limit 50 → exactly 50 admitted).

### Redis failure mode: fails closed

If Redis is unreachable, `SlidingWindowRateLimiter.acquire()` raises
`RateLimitUnavailable` rather than silently allowing the send. The task
catches this and re-enqueues itself for a short retry instead of
guessing. Reasoning: exceeding the provider's hard limit risks the
provider throttling or banning the account entirely — that failure mode
is worse and harder to recover from than a delayed email. No job is
lost either way; it just waits for Redis to come back.

Known limitation, stated plainly: since Redis is also the Celery broker
here, a Redis outage stalls the whole queue anyway, not just the rate
limiter. In a production deployment I'd put Redis behind Sentinel/a
managed HA offering; out of scope for this exercise, called out rather
than glossed over.

## 3. What happens if the Celery worker is SIGKILL'd mid-task?

Two settings control this, both set in `config/settings.py`:

- **`task_acks_late = True`** — by default, Celery acknowledges (removes)
  a message from the broker as soon as a worker *receives* it, before
  running it. That means a SIGKILL mid-task loses the job silently: the
  broker already thinks it's done. With `acks_late`, the message is only
  acked after the task *finishes*. A SIGKILL mid-run leaves the message
  unacked, so the broker keeps it.
- **`task_reject_on_worker_lost = True`** — makes Celery explicitly
  reject (and thus requeue) messages whose worker connection was lost
  mid-processing, rather than leaving them in an ambiguous state.

Together these turn delivery from **at-most-once** (can silently drop
work) into **at-least-once** (work is never lost, but can run twice —
e.g. if the process dies after sending the email but before the ack
reaches the broker). That's a real trade-off, not a free win: the task
must be safe to run twice. `send_via_provider` in a production version
should be made idempotent (e.g. a provider-side idempotency key, or a
local "already sent for order X" check) — flagged here because I did
not implement that idempotency guard in this exercise; the assessment
scope was the queue/limiter, and I'd rather name the gap than hide it.

`worker_prefetch_multiplier = 1` is set alongside this deliberately: it
limits each worker to one in-flight message at a time, so a SIGKILL only
ever puts *one* job back in question, not a whole prefetched batch.

## 4. Rate-limit throttling vs. real failures — kept as separate paths

When the limiter says "not now," the task calls
`send_transactional_email.apply_async(..., countdown=2)` — a **fresh**
task invocation, not `self.retry()`. When the provider itself fails, the
task calls `self.retry(...)` with exponential backoff, which counts
against `max_retries=5` and eventually dead-letters via `DeadLetterJob`
(`emailqueue/models.py`) through a custom `Task.on_failure` hook.

These are deliberately different mechanisms: rate-limit backpressure is
expected and routine (happens on every burst) and must never count
toward "this job is broken." Real provider failures are the actual
signal that something needs a human's attention after 5 tries. Mixing
the two into one retry counter would either dead-letter healthy jobs
during a burst, or let a truly broken job retry forever.
