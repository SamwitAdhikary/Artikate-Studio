"""
This file exists purely to REPRODUCE the incident for Section 1.

It is what the "routine deployment" actually shipped: a product ask to
show item count and the latest internal note on the dashboard. The dev
who built this touched serializers.py, not views.py — which is exactly
why "no code change was made to the view" and the bug was hard to spot
in review.

Do not import this into urls.py. It is here only so tests can prove the
regression existed, alongside the real fix in serializers.py / views.py.
"""
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from .models import Order


class OrderSummarySerializerRegressed(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    total = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    # Added in the "routine deployment". Each call is a fresh query
    # against OrderItem, scoped to a single order's PK.
    item_count = serializers.SerializerMethodField()

    # Added in the same deployment. `.notes` is a reverse FK manager;
    # `.order_by(...).first()` on it issues a new SELECT per order,
    # because the ORM has no way to know this order's notes were
    # already fetched — nothing prefetched them.
    latest_note = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = ["id", "customer_name", "status", "created_at", "total", "item_count", "latest_note"]

    def get_item_count(self, obj):
        return obj.items.count()

    def get_latest_note(self, obj):
        note = obj.notes.order_by("-created_at").first()
        return note.note if note else None


class OrderSummaryViewRegressed(ListAPIView):
    """Byte-for-byte the same view as the real OrderSummaryView.
    Confirms the regression is NOT in the view layer.
    """

    serializer_class = OrderSummarySerializerRegressed

    def get_queryset(self):
        from django.db.models import Sum, F
        customer_id = self.request.query_params.get("customer_id")
        return (
            Order.objects.filter(customer_id=customer_id)
            .select_related("customer")
            .annotate(total=Sum(F("items__quantity") * F("items__unit_price")))
            .order_by("-created_at")
        )
