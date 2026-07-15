from django.contrib import admin
from .models import DeadLetterJob

admin.site.register(DeadLetterJob)
