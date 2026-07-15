from django.contrib import admin
from django.urls import path, include
from orders.views import OrderSummaryView
from orders.regressed import OrderSummaryViewRegressed

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/orders/summary/', OrderSummaryView.as_view(), name='order-summary'),
    # DIAGNOSTIC ONLY — wired up temporarily to reproduce the incident
    # under Silk so query-count evidence comes from real HTTP requests,
    # not a direct Python call. Not part of the shipped API surface.
    path('api/orders/summary-regressed/', OrderSummaryViewRegressed.as_view(), name='order-summary-regressed'),
]

import debug_toolbar
urlpatterns += [path('__debug__/', include(debug_toolbar.urls))]
urlpatterns += [path('silk/', include('silk.urls', namespace='silk'))]

from tenants.views import TenantOrderListView

urlpatterns += [path('api/tenant/orders/', TenantOrderListView.as_view(), name='tenant-orders')]
