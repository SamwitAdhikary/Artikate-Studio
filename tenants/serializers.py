from rest_framework import serializers
from .models import Order


class TenantOrderSerializer(serializers.ModelSerializer):
    class Meta:
        model = Order
        fields = ["id", "reference", "amount"]
