"""
The async-safe version of context.py, referenced from ANSWERS.md
Section 3. NOT wired into the app — tenants/context.py (threading.local)
is what's actually running, per the assessment's suggested approach.
This file exists to demonstrate the fix described in the written answer.

Swap: `_local = threading.local()`  ->  `_tenant_var = ContextVar("tenant", default=None)`
Everything else (the manager, the middleware's set/clear calls) stays
structurally identical — only the storage primitive changes.
"""
from contextvars import ContextVar

_tenant_var: ContextVar = ContextVar("current_tenant", default=None)


def set_current_tenant(tenant):
    return _tenant_var.set(tenant)  # returns a Token — see note below


def get_current_tenant():
    return _tenant_var.get()


def clear_current_tenant():
    _tenant_var.set(None)
