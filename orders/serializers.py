from rest_framework import serializers
from .models import Order


class OrderSummarySerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    total = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    # Fixed: this is now an annotated integer from the queryset (a single
    # GROUP BY, done once for the whole page), not a per-row .count() call.
    item_count = serializers.IntegerField(read_only=True)

    # Fixed: reads from the already-prefetched `notes` list held in Python
    # memory (see OrderSummaryView.get_queryset). No DB hit per row.
    latest_note = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = ["id", "customer_name", "status", "created_at", "total", "item_count", "latest_note"]

    def get_latest_note(self, obj):
        # obj.notes.all() does NOT re-query: Prefetch() below already
        # populated Django's prefetch cache for this relation, ordered
        # newest-first, so [0] is free.
        notes = obj.notes.all()
        return notes[0].note if notes else None
