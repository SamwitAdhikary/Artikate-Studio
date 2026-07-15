# Written Answers

## Section 1

See `INCIDENT_LOG.md` — investigation narrative, root cause, evidence,
and the DB/ORM-level explanation of the fix.

## Section 2

See `DESIGN.md` — architecture trade-offs, rate limiter choice and
atomicity, Redis failure mode, and the SIGKILL / `acks_late` question.

## Section 3 — Failure modes of thread-local tenant scoping under async

`tenants/context.py` uses `threading.local()`, per the assessment's
suggested approach. This works correctly for a standard synchronous
Django view: one request = one OS thread = one `threading.local` slot,
so there's no ambiguity about which tenant belongs to which request.

**Where it breaks: `async def` views.**

Django's async views don't get a dedicated OS thread per request. A
single thread's event loop interleaves many concurrent coroutines,
switching between them at every `await`. `threading.local` has no idea
a context switch happened — it only knows "which OS thread is asking
right now," and the answer is still "the same one," even though a
completely different request's coroutine may now be running on it.

Concretely: request A sets `tenant = Acme` via `threading.local`, then
hits an `await` (e.g. an async ORM call, an outbound HTTP call). While
it's suspended, the event loop runs request B on the *same thread*,
which reads `get_current_tenant()` and gets **Acme** — a tenant that
isn't theirs. This isn't a rare edge case; under real async concurrency
it's the default outcome, not an exception.

There's a second, related failure mode even in sync code: WSGI workers
reuse threads across requests. If cleanup isn't guaranteed in a
`finally` block (which `tenants/middleware.py` does), one request's
tenant leaks into the next unrelated request handled by that same
thread later. Async concurrency makes the identical bug happen *within*
a single request's lifetime instead of *between* requests — same root
cause (identity is tracked by thread, not by logical request), worse
blast radius (concurrent, not sequential).

**The fix: `contextvars.ContextVar` instead of `threading.local`.**

`ContextVar` is part of the same machinery `asyncio` itself uses to
propagate context across `await` boundaries correctly. Each `await`
point captures and restores its own `Context` object rather than
relying on "which thread am I," so a suspended coroutine's context
variables stay attached to *that coroutine*, not to whatever runs next
on the same OS thread. This makes it correct for both async and sync
code — there's no reason to keep `threading.local` even in a sync-only
app; `ContextVar` is the safe default going forward.

See `tenants/context_async.py` for the corrected implementation. The
change is small and localized: the manager (`tenants/managers.py`) and
the middleware's set/clear calls don't change at all, because they only
depend on the `get/set/clear_current_tenant()` interface, not on how
it's implemented underneath — which is exactly why this is a safe,
low-risk swap to make before this code ever runs under `async def`
views or ASGI.

One extra subtlety worth naming: `ContextVar.set()` returns a `Token`
that can be passed to `.reset(token)` to restore the *exact* prior
value (important if context nesting is ever needed, e.g. the
`all_tenants()` bypass calling into another tenant-scoped operation).
A plain `.set(None)` in `clear_current_tenant()` is good enough for this
app's flat, non-nested usage, but `.reset(token)` is the more correct
primitive in general and is what I'd move to under closer review.


## Section 4: Written Architecture Review
### Question A - Django Admin Performance
When dealing with 500,000+ records in the Django Admin, a primary key index is insufficient if the admin configuration itself induces heavy database workload. I would investigate three specific root causes:

First, the default paginator performs a `SELECT COUNT(*)` query to calculate the total number of pages. In PostgreSQL (and most relational databases utilizing MVCC), a full table scan is required to count all visible rows, which becomes extremely slow at scale. I would fix this by setting `show_full_result_count = False` in the `ModelAdmin` class. This configuration prevents the expensive count query, replacing exact pagination with a more performant, approximate "show all" behaviour.

Second N+1 query problems frequently occur in the admin list view if `list_display` includes `ForeignKey` fields or callable methods that traverse relationships. For every single row rendered on the page, Django issues an additional query to fetch the related object. To resolve this, I would add `list_select_related = ['related_model_field']` to the `ModelAdmin`. This forces the ORM to utilize a SQL `JOIN`, retrieving all necessary related data in a single initial query rather than iterating over the network.

Third, inefficient model string representation (`__str__`) can severely degrade performance. If the `__str__` metod performs database lookups or computationally heavy parsing, it executes iteratively for every row rendered in dropdowns or list views. I would mitigate this by ensuring `__str__` only accesses immediately available local fields. If foreign keys must be referenced, I would override the `get_queryset(self, request)` method in the `ModelAdmin` to explicitly include `.select_related()` for those specific fields.

### Question B - Pagination Trade-offs
Choosing between offset-based and cursor-based pagination introduces distinct trade-offs regarding database performance and data integrity under load.

Offset-based pagination (e.g., using Django's default `Paginator`, which translates to SQL `LIMIT X OFFSET Y`) is intuitive to implement but degrades drastically at scale. When requesting deep pages (e.g., `OFFSET 9000`), the database cannot jump directly to the 9000th record. Instead, it must linearly scan, load, and discard the first 9000 rows before returning the requested chunk. Furthermore, offset pagination suffers from data mutation drift in highly concurrent environments. If a new record is inserted while a user navigates to page two, all subsequent rows shift down, causing the user to see duplicated records.

Conversely, cursor-based pagination avoids these issues by utilizing a unique, sequential column (such as an indexed `id` or `created_at` timestamp) as a pointer. The resulting query (e.g., `WHERE id > last_seen_id LIMIT 10`) utilizes the database's B-Tree index to instantly locate the starting node, bypassing the need to scan prior rows. This guarantees constant lookup performance regardless of page depth. Additionally, it makes the view immune to data mutations; inserting or deleting rows above the cursor does not shift the underlying pointer, ensuring no skipped or duplicated items.

I would exclusively choose cursor-based pagination for a mobile app infinite scroll feature, as users constantly consume highly mutating data streams where API latency must remain low. I would retain offset-based pagination only for static, internal tabular dashboards where data mutates infrequently and users require the ability to jump arbitrarily to a specific