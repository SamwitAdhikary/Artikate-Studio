import jwt
from django.conf import settings
from django.http import JsonResponse

from . import context
from .models import Tenant


class TenantMiddleware:
    """Resolves the tenant for a request from, in order:
      1. A signed JWT in the Authorization header (`tenant_id` claim)
      2. The subdomain (acme.example.com -> tenant with subdomain='acme')

    Sets it on the thread-local context for the request's lifetime and
    ALWAYS clears it afterward in `finally` — required because WSGI
    workers reuse threads across requests; skipping cleanup leaks one
    tenant's context into the next unrelated request on that thread.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        tenant = self._resolve_tenant(request)

        if tenant is None and request.path.startswith("/api/tenant/"):
            # Tenant-scoped API surface with no resolvable tenant:
            # reject explicitly rather than silently falling through
            # to the manager's fail-closed "empty queryset" behaviour,
            # so callers get a clear 400 instead of a confusing empty list.
            return JsonResponse({"detail": "Tenant could not be resolved."}, status=400)

        context.set_current_tenant(tenant)
        try:
            response = self.get_response(request)
        finally:
            context.clear_current_tenant()
        return response

    def _resolve_tenant(self, request):
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header.removeprefix("Bearer ").strip()
            try:
                payload = jwt.decode(token, settings.TENANT_JWT_SECRET, algorithms=["HS256"])
            except jwt.InvalidTokenError:
                return None
            tenant_id = payload.get("tenant_id")
            if tenant_id is not None:
                return Tenant.objects.filter(id=tenant_id).first()

        host = request.get_host().split(":")[0]
        subdomain = host.split(".")[0]
        return Tenant.objects.filter(subdomain=subdomain).first()
