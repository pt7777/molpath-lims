from django.contrib import admin

from .models import Patient, Fall

admin.site.register(Patient)
admin.site.register(Fall)

# Register your models here.
