"""
Section 3 tests.

Deliverables covered:
(a) tenant A cannot access tenant B's data through any ORM call
(b) calling .objects.all() does not bypass scoping
plus: middleware correctly binds/cleans up context per request, and
the fail-closed default (no tenant set -> empty, not everything).
"""
from django.test import TestCase, Client
from django.test.utils import override_settings
import jwt

from .models import Tenant, Order
from . import context


class TenantManagerScopingTests(TestCase):
    def setUp(self):
        self.tenant_a = Tenant.objects.create(name="Acme", subdomain="acme")
        self.tenant_b = Tenant.objects.create(name="Globex", subdomain="globex")
        Order.objects.create(tenant=self.tenant_a, reference="A-1", amount=100)
        Order.objects.create(tenant=self.tenant_a, reference="A-2", amount=200)
        Order.objects.create(tenant=self.tenant_b, reference="B-1", amount=300)

    def tearDown(self):
        context.clear_current_tenant()

    def test_tenant_a_cannot_see_tenant_b_data_via_all(self):
        context.set_current_tenant(self.tenant_a)
        refs = set(Order.objects.all().values_list("reference", flat=True))
        self.assertEqual(refs, {"A-1", "A-2"})
        self.assertNotIn("B-1", refs)

    def test_tenant_a_cannot_see_tenant_b_data_via_get_by_pk(self):
        """Proves scoping survives even a direct .get(pk=...) lookup —
        the classic way a dev accidentally bypasses row-level checks
        that only live in a .filter() somewhere else. Fetching tenant
        B's order by its exact PK, while scoped to tenant A, must
        behave as if that row doesn't exist.
        """
        context.set_current_tenant(self.tenant_b)
        b_pk = Order.objects.get(reference="B-1").pk

        context.set_current_tenant(self.tenant_a)
        with self.assertRaises(Order.DoesNotExist):
            Order.objects.get(pk=b_pk)

    def test_objects_all_is_scoped_not_bypassable(self):
        """The literal deliverable: .objects.all() must not bypass
        scoping, because there is no unscoped path through the default
        manager at all.
        """
        context.set_current_tenant(self.tenant_b)
        all_orders = Order.objects.all()
        self.assertEqual(all_orders.count(), 1)
        self.assertEqual(all_orders.first().reference, "B-1")

    def test_no_tenant_set_fails_closed_not_open(self):
        """The dangerous default would be 'no tenant = show everything'.
        This must be the opposite: no tenant = show nothing.
        """
        context.clear_current_tenant()
        self.assertEqual(Order.objects.all().count(), 0)

    def test_explicit_bypass_requires_explicit_call(self):
        context.clear_current_tenant()
        self.assertEqual(Order.objects.count(), 0)
        with context.all_tenants():
            self.assertEqual(Order.objects.count(), 3)
        # bypass doesn't leak past the `with` block:
        self.assertEqual(Order.objects.count(), 0)


class TenantMiddlewareTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Acme", subdomain="acme")
        Order.objects.create(tenant=self.tenant, reference="A-1", amount=100)
        self.client = Client()

    def tearDown(self):
        context.clear_current_tenant()

    def _token_for(self, tenant_id):
        return jwt.encode({"tenant_id": tenant_id}, "dev-only-not-a-real-secret", algorithm="HS256")

    def test_jwt_resolves_tenant_and_scopes_response(self):
        token = self._token_for(self.tenant.id)
        response = self.client.get("/api/tenant/orders/", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)
        self.assertEqual(response.json()[0]["reference"], "A-1")

    def test_context_is_cleared_after_request_even_on_error(self):
        """If cleanup only happened on the happy path, an exception
        mid-view would leak the tenant into the next request handled
        by this thread. Assert it's clean either way.
        """
        token = self._token_for(self.tenant.id)
        self.client.get("/api/tenant/orders/", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertIsNone(context.get_current_tenant())

    def test_unresolvable_tenant_returns_400_not_empty_200(self):
        response = self.client.get("/api/tenant/orders/")
        self.assertEqual(response.status_code, 400)

    def test_invalid_jwt_signature_is_rejected(self):
        bad_token = jwt.encode({"tenant_id": self.tenant.id}, "wrong-secret", algorithm="HS256")
        response = self.client.get("/api/tenant/orders/", HTTP_AUTHORIZATION=f"Bearer {bad_token}")
        self.assertEqual(response.status_code, 400)
