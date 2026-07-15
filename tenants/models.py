from django.db import models
from .managers import TenantManager


class Tenant(models.Model):
    name = models.CharField(max_length=120)
    subdomain = models.SlugField(unique=True)

    def __str__(self):
        return self.name


class Order(models.Model):
    """Matches the assessment's scaffold. Deliberately named the same
    as orders.Order — different app, different table
    (tenants_order vs orders_order) — this one exists purely to
    demonstrate tenant scoping in isolation from Section 1's model.
    """

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    reference = models.CharField(max_length=40)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    objects = TenantManager()

    def __str__(self):
        return f"{self.reference} ({self.tenant})"
