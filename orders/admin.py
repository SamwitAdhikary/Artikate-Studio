from django.contrib import admin
from .models import Customer, Order, OrderItem, OrderNote

admin.site.register(Customer)
admin.site.register(Order)
admin.site.register(OrderItem)
admin.site.register(OrderNote)
