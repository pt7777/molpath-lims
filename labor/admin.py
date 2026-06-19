from django.contrib import admin

from .models import (
    Patient, Diagnosis, Device, Employee, Method, Panel,
    Reagent, ReagentLot, SequencingRun, Sample, ProcessStep,
    Sectioning, Isolation, LibraryPrep, SequencingLoading, UsesReagent,
)


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ("patient_id", "last_name", "first_name", "birth_date", "gender")
    search_fields = ("patient_id", "last_name", "first_name")


@admin.register(Diagnosis)
class DiagnosisAdmin(admin.ModelAdmin):
    list_display = ("diagnosis_name", "icd_10_code", "icd_o_code")
    search_fields = ("diagnosis_name", "icd_10_code")


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("initials", "last_name", "first_name", "email", "active")
    list_filter = ("active",)
    search_fields = ("initials", "last_name", "first_name")


@admin.register(Reagent)
class ReagentAdmin(admin.ModelAdmin):
    list_display = ("article_number", "reagent_name", "manufacturer",
                    "current_stock", "minimum_stock", "below_minimum")
    search_fields = ("article_number", "reagent_name")


@admin.register(Sample)
class SampleAdmin(admin.ModelAdmin):
    list_display = ("internal_id", "hist_sample_id", "material_type",
                    "entry_date", "patient", "diagnosis", "tumor_content")
    list_filter = ("material_type", "entry_date")
    search_fields = ("internal_id", "hist_sample_id", "patient__patient_id")


@admin.register(ProcessStep)
class ProcessStepAdmin(admin.ModelAdmin):
    list_display = ("sample", "step_type", "nucleic_acid_type", "step_date", "initials")
    list_filter = ("step_type", "nucleic_acid_type", "step_date")
    search_fields = ("sample__internal_id",)


# Stammdaten / Subtypen / Durchgangstabellen mit Standard-Admin
admin.site.register(Device)
admin.site.register(Method)
admin.site.register(Panel)
admin.site.register(ReagentLot)
admin.site.register(SequencingRun)
admin.site.register(Sectioning)
admin.site.register(Isolation)
admin.site.register(LibraryPrep)
admin.site.register(SequencingLoading)
admin.site.register(UsesReagent)
