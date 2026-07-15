from rest_framework.generics import ListAPIView
from django.db.models import Sum, F, Count, Prefetch
from .models import Order, OrderNote
from .serializers import OrderSummarySerializer


class OrderSummaryView(ListAPIView):
    """GET /api/orders/summary/?customer_id=<id>

    Dashboard endpoint for a mobile app. This view was never touched
    during the incident in Section 1 — see INCIDENT_LOG.md. The fix
    lives entirely in the queryset construction here plus
    serializers.py.
    """

    serializer_class = OrderSummarySerializer

    def get_queryset(self):
        customer_id = self.request.query_params.get("customer_id")
        notes_prefetch = Prefetch(
            "notes",
            queryset=OrderNote.objects.order_by("-created_at"),
        )
        return (
            Order.objects.filter(customer_id=customer_id)
            .select_related("customer")
            .prefetch_related(notes_prefetch)
            .annotate(
                total=Sum(F("items__quantity") * F("items__unit_price")),
                item_count=Count("items", distinct=True),
            )
            .order_by("-created_at")
        )
