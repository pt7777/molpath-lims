from django.contrib import admin

from .models import (
    Panel, Diagnose, Mitarbeiter, Patient, Probe, Prozessschritt,
)


class ProzessschrittInline(admin.TabularInline):
    model = Prozessschritt
    extra = 0


@admin.register(Probe)
class ProbeAdmin(admin.ModelAdmin):
    list_display = ("intern_id", "probe_id", "patient", "panel",
                    "diagnose", "eingangsdatum", "tumoranteil")
    list_filter = ("panel", "diagnose", "eingangsdatum")
    search_fields = ("intern_id", "probe_id", "patient__pseudonym")
    inlines = [ProzessschrittInline]


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ("pseudonym", "geburtsdatum")
    search_fields = ("pseudonym",)


@admin.register(Prozessschritt)
class ProzessschrittAdmin(admin.ModelAdmin):
    list_display = ("probe", "schritt_typ", "datum", "mitarbeiter",
                    "konzentration")
    list_filter = ("schritt_typ", "datum")


admin.site.register(Panel)
admin.site.register(Diagnose)
admin.site.register(Mitarbeiter)
