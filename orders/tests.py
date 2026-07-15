"""
Section 1 evidence: query-count regression and fix.

Uses Django's CaptureQueriesContext instead of a manual debug-toolbar
screenshot, because it's assertion-based (fails the build if someone
reintroduces the bug) rather than a one-time visual check. Debug
toolbar is still wired in (see config/settings.py, INTERNAL_IPS) for
manual inspection at /api/orders/summary/?customer_id=1 during dev.
"""
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.db import connection
from rest_framework.test import APIRequestFactory
from .models import Customer, Order, OrderItem, OrderNote
from .views import OrderSummaryView
from .regressed import OrderSummaryViewRegressed


def _seed(customer, n):
    for _ in range(n):
        order = Order.objects.create(customer=customer, status="paid")
        OrderItem.objects.create(order=order, product_name="Widget", quantity=2, unit_price="199.00")
        OrderItem.objects.create(order=order, product_name="Gadget", quantity=1, unit_price="349.50")
        OrderNote.objects.create(order=order, note="Payment confirmed")
        OrderNote.objects.create(order=order, note="Address verified")


class OrderSummaryNPlusOneTests(TestCase):
    def setUp(self):
        self.customer = Customer.objects.create(name="Test User", email="t@example.com")
        self.factory = APIRequestFactory()

    def _hit(self, view_cls, n_orders):
        _seed(self.customer, n_orders)
        request = self.factory.get(f"/api/orders/summary/?customer_id={self.customer.id}")
        view = view_cls.as_view()
        with CaptureQueriesContext(connection) as ctx:
            response = view(request)
            response.render() if hasattr(response, "render") else None
            list(response.data)  # force serializer evaluation
        return len(ctx.captured_queries)

    def test_regressed_view_query_count_scales_with_order_count(self):
        """Reproduces the incident: query count grows with data volume."""
        small = self._hit(OrderSummaryViewRegressed, n_orders=5)
        Order.objects.all().delete()
        large = self._hit(OrderSummaryViewRegressed, n_orders=50)
        # Regressed version: ~2 queries per order (item_count + latest_note)
        # plus a handful of base queries. This must SCALE, proving N+1.
        self.assertGreater(large, small * 5,
            f"Expected query count to scale with order count (small={small}, large={large})")

    def test_fixed_view_query_count_is_constant(self):
        """Post-fix: query count stays flat regardless of order count."""
        small = self._hit(OrderSummaryView, n_orders=5)
        Order.objects.all().delete()
        large = self._hit(OrderSummaryView, n_orders=50)
        # Fixed version: 1 query for orders (+ annotations), 1 for
        # prefetching notes. Flat, regardless of N.
        self.assertEqual(small, large,
            f"Expected constant query count (small={small}, large={large})")
        self.assertLessEqual(large, 3)
