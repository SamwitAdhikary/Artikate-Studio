# Artikate Studio — Backend Assessment

## Setup (under 5 minutes)

```bash
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py test orders -v 2
```

## Section 1 — Diagnose a Broken System

- `INCIDENT_LOG.md` — investigation narrative, root cause, evidence
- `orders/models.py` — Customer, Order, OrderItem, OrderNote
- `orders/regressed.py` — reconstructed buggy serializer/view (N+1)
- `orders/serializers.py`, `orders/views.py` — the fixed, shipped version
- `orders/tests.py` — proves query count scales in the buggy version and
  stays flat in the fixed version
- `orders/management/commands/seed_orders.py` — seed test data:
  `python manage.py seed_orders --orders 200`
- `evidence/` — real django-silk profiler output (query counts, SQL
  panel, request list) captured from actual HTTP requests, proving
  401→2 queries at 200 orders. See INCIDENT_LOG.md for the full readout.
- django-debug-toolbar is also wired in for manual inspection at
  `/api/orders/summary/?customer_id=1` when running `manage.py runserver`
  (toolbar only activates for `INTERNAL_IPS`, i.e. localhost)

Silk dashboard (after seeding data and running the server):
`http://127.0.0.1:8000/silk/requests/`

## Section 2 — Rate-Limited Async Job Queue

Needs Redis running. Easiest via Docker (no native Redis install needed):
```bash
docker compose up -d          # starts Redis on localhost:6379
```
If you don't have Docker either, install Redis natively instead
(`sudo apt install redis-server && redis-server --daemonize yes` on
Ubuntu/Debian, `brew install redis && brew services start redis` on
Mac) — either way, anything answering on `redis://localhost:6379/0` works.

- `DESIGN.md` — architecture choice, rate limiter trade-offs, atomicity,
  Redis failure mode, SIGKILL answer
- `emailqueue/ratelimiter.py` — the Redis sliding-window rate limiter (Lua script)
- `emailqueue/tasks.py` — the Celery task: rate-limit gating, retry/backoff, dead-letter
- `emailqueue/models.py` — `DeadLetterJob` (visible in Django admin)
- `emailqueue/provider.py` — stand-in for the real email API

Run the tests (starts a real worker as a subprocess against real Redis):
```bash
docker compose up -d
python manage.py test emailqueue -v 2
```
- `SlidingWindowRateLimiterTests` — fast, proves atomicity/windowing (~1s)
- `FullQueueIntegrationTests` — submits 500 real jobs through a live
  worker, asserts none lost, rate limit never exceeded across any
  sliding window, retried jobs succeed without dead-lettering (~20s)

To watch it manually instead of via the test:
```bash
python manage.py migrate
celery -A config worker --loglevel=info --pool=solo
# in another terminal:
python manage.py shell -c "
from emailqueue.tasks import send_transactional_email
for i in range(300):
    send_transactional_email.delay(f'order-{i}', f'u{i}@example.com')
"
redis-cli llen email:sent_log   # watch this grow, capped by the rate limit
```

## Section 3 — Multi-Tenant Data Isolation

No extra services needed — uses the same DB as everything else.

- `ANSWERS.md` — written answer on thread-locals vs `contextvars` under async
- `tenants/managers.py` — `TenantManager`, the unbypassable auto-scoping manager
- `tenants/context.py` — thread-local tenant context + explicit `all_tenants()` bypass
- `tenants/context_async.py` — the corrected, async-safe version referenced in `ANSWERS.md`
- `tenants/middleware.py` — resolves tenant from JWT (`Authorization: Bearer ...`) or subdomain, binds it for the request, always clears it in `finally`
- `tenants/tests.py` — proves the negative (cross-tenant access fails), not just the happy path

```bash
python manage.py test tenants -v 2
```

Try it manually:
```bash
python manage.py migrate
python manage.py shell -c "
from tenants.models import Tenant, Order
t = Tenant.objects.create(name='Acme', subdomain='acme')
Order.objects.create(tenant=t, reference='A-1', amount=100)
"
python manage.py runserver
# then, in another terminal — build a JWT for that tenant and call the API:
python -c "
import jwt
print(jwt.encode({'tenant_id': 1}, 'dev-only-not-a-real-secret', algorithm='HS256'))
"
curl -H "Authorization: Bearer <token from above>" http://127.0.0.1:8000/api/tenant/orders/
```
