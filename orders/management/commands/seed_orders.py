from django.core.management.base import BaseCommand
from orders.models import Customer, Order, OrderItem, OrderNote
import random


class Command(BaseCommand):
    help = "Seed one customer with N orders, items, and notes for load testing."

    def add_arguments(self, parser):
        parser.add_argument("--orders", type=int, default=250)

    def handle(self, *args, **options):
        customer, _ = Customer.objects.get_or_create(
            email="dashboard-user@example.com", defaults={"name": "Test Dashboard User"}
        )
        n = options["orders"]
        for i in range(n):
            order = Order.objects.create(customer=customer, status=random.choice(
                ["pending", "paid", "shipped", "delivered"]))
            for _ in range(random.randint(1, 4)):
                OrderItem.objects.create(
                    order=order, product_name="Widget", quantity=random.randint(1, 3),
                    unit_price=random.choice(["199.00", "349.50", "899.00"]),
                )
            OrderNote.objects.create(order=order, note="Payment confirmed")
            OrderNote.objects.create(order=order, note="Address verified")
        self.stdout.write(self.style.SUCCESS(f"Seeded {n} orders for {customer.email}"))
