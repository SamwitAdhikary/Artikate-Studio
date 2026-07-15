"""
Holds "which tenant is this request for" for the lifetime of a request.

Implemented with threading.local, per the assessment scaffold. This is
intentional so the async failure mode has something concrete to point
at — see ANSWERS.md Section 3, Question, and tenants/context_async.py
for the corrected version.

IMPORTANT: whatever sets this MUST clear it in a `finally` block. WSGI
servers reuse worker threads across requests — if request A sets a
tenant and doesn't clear it, request B on the same thread inherits A's
tenant. That's not a hypothetical: it's the single easiest way to leak
one tenant's data into another tenant's response.
"""
import threading

_local = threading.local()


def set_current_tenant(tenant):
    _local.tenant = tenant


def get_current_tenant():
    return getattr(_local, "tenant", None)


def clear_current_tenant():
    _local.tenant = None


# --- explicit, auditable escape hatch -------------------------------------
# Legitimate cross-tenant operations do exist (a nightly cross-tenant
# report, a support tool). Rather than let scoping be silently skippable,
# this requires an explicit, visible call — `with all_tenants():` — so
# any bypass is grep-able in code review and never accidental.
from contextlib import contextmanager


@contextmanager
def all_tenants():
    previous = getattr(_local, "unscoped", False)
    _local.unscoped = True
    try:
        yield
    finally:
        _local.unscoped = previous


def _is_unscoped():
    return getattr(_local, "unscoped", False)
