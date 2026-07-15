from django.db import models
from . import context


class TenantManager(models.Manager):
    """Order.objects.all() automatically becomes
    Order.objects.filter(tenant=current_tenant) — the caller doesn't
    need to know a tenant context exists at all. Overriding
    get_queryset() (not adding a .for_tenant() helper method) is what
    makes this unbypassable-by-forgetting: EVERY manager entry point
    (.all(), .filter(), .get(), .count(), ...) goes through
    get_queryset() first, so there is no code path that reaches the
    unscoped table without going out of its way to do so via
    `with tenants.context.all_tenants():`.

    Fails CLOSED: if no tenant is set on the context (middleware never
    ran, or ran before this was called, or simply forgot), this
    returns an EMPTY queryset — never "all rows". For a multi-tenant
    system, "shows nothing" is a bug you notice immediately in QA.
    "Shows tenant B's data to tenant A" is a bug you notice in the
    news.
    """

    def get_queryset(self):
        base = super().get_queryset()
        if context._is_unscoped():
            return base
        tenant = context.get_current_tenant()
        if tenant is None:
            return base.none()
        return base.filter(tenant=tenant)
