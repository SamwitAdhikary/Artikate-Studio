# Incident Log — `/api/orders/summary/` timeouts

## Investigation steps (in order)

1. **Checked the deploy diff first, not the view.** The view file wasn't
   touched in the deploy — that's the biggest clue. If a "routine
   deployment" broke a view without touching it, the regression must live
   in something the view *depends on*: a serializer, a manager, a signal,
   a migration.

2. **Checked the failure condition.** It only hits users with 200+ orders.
   A slow query or a missing index would be slow for everyone, or scale
   with total table size — not with *this user's* row count specifically.
   A cost that scales with rows-in-the-response points at per-row work
   happening during serialization, not at query-planning time.

3. **Reproduced with query counting, not wall-clock time.** Used
   `django.test.utils.CaptureQueriesContext` to compare 5 orders vs 200
   orders side by side. A number beats a guess.

4. **Inspected which relations fire per row.** The captured queries showed
   a near-identical `SELECT ... WHERE order_id = <n>` pattern repeated once
   per order — the fingerprint of N+1: the same query template fired N
   times instead of once.

## Root cause

**N+1 query, introduced at the serializer layer**, not the view.

Two `SerializerMethodField`s were added to the dashboard serializer in the
same deploy: `item_count` via `obj.items.count()` and `latest_note` via
`obj.notes.order_by(...).first()`. Each fires a fresh query per `Order`
instance. The view's queryset was already correct
(`.select_related('customer')`), which is exactly why reviewing the view
file showed nothing — the bug shipped inside `serializers.py`.

See `orders/regressed.py` for the reconstructed buggy version and
`orders/serializers.py` / `orders/views.py` for the fix.

## Evidence — django-silk profiler output (200 orders)

Both endpoints were hit as real HTTP requests against a running dev
server (`manage.py runserver`) with 200 seeded orders, so Silk's
middleware recorded the full request/response cycle — this is what the
tool actually measured, not a simulated count:

| Endpoint | `Request.num_sql_queries` | `time_taken` |
|---|---|---|
| `/api/orders/summary-regressed/` (buggy) | **401** | 714.96 ms |
| `/api/orders/summary/` (fixed) | **2** | 35.97 ms |

Raw evidence, generated straight from Silk's own database (`silk.models.Request`)
and its dashboard HTML, is in `evidence/`:
- `evidence/silk_summary.txt` — the numbers above, pulled directly from `Request.num_sql_queries`
- `evidence/silk_regressed_request.html` / `evidence/silk_fixed_request.html` — Silk's saved request-detail pages (SQL panel, per-query breakdown)
- `evidence/silk_requests_list.html` — Silk's request list showing both calls side by side

Reproduce it yourself:
```
python manage.py migrate
python manage.py seed_orders --orders 200
python manage.py runserver
# then visit /api/orders/summary/?customer_id=1
#           and /api/orders/summary-regressed/?customer_id=1
# Silk dashboard: /silk/requests/
```

(`orders/tests.py` also asserts this behaviour automatically via
`CaptureQueriesContext` — 11→2 at N=5 and 401→2 at N=200 — so the
regression can't silently come back without failing CI, independent of
whether anyone remembers to check Silk manually.)

## Why the fix works at the DB/ORM level

- **`item_count`**: moved from a Python-side `.count()` per row to
  `annotate(Count('items', distinct=True))` on the queryset. This becomes
  part of a single `GROUP BY` the database computes once for the whole
  page, instead of N separate round-trips.

- **`latest_note`**: moved from `.notes.order_by(...).first()` per row to
  `prefetch_related(Prefetch('notes', queryset=OrderNote.objects.order_by('-created_at')))`.
  Django issues exactly one extra query — `WHERE order_id IN (...)` — for
  the whole page, then `.notes.all()` reads from Django's prefetch cache
  in memory instead of hitting the DB again per row.

Net effect: **O(N) queries → O(1) queries.** Query count stops depending
on row count and depends only on the number of distinct relations touched
per page.
