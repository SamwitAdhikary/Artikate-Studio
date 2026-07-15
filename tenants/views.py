from rest_framework.generics import ListAPIView
from .models import Order
from .serializers import TenantOrderSerializer


class TenantOrderListView(ListAPIView):
    """GET /api/tenant/orders/

    Note what's NOT here: no `.filter(tenant=...)`, no reference to
    which tenant is making the request at all. Order.objects.all() is
    already scoped by TenantManager — this view has no way to see
    another tenant's rows even if someone wrote it carelessly.

    IMPORTANT: this MUST be get_queryset(), not `queryset = Order.objects.all()`
    as a class attribute. A class attribute is evaluated once, when
    Django imports this module at startup — before any request, before
    any tenant context exists. TenantManager.get_queryset() would run
    then, see no tenant set, and fail closed to .none() PERMANENTLY,
    baked into the class forever. get_queryset() as a method re-runs
    Order.objects.all() on every request, at a point where the
    middleware has already set the tenant for that request.
    """
    serializer_class = TenantOrderSerializer

    def get_queryset(self):
        return Order.objects.all()
