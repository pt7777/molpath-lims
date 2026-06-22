from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from .models import (
    Patient, Diagnosis, Device, Employee, Method, Panel,
    Reagent, ReagentLot, SequencingRun, Sample, ProcessStep,
    Sectioning, Isolation, LibraryPrep, SequencingLoading, UsesReagent,
    Document, CalendarEvent, StockMovement, StationRun, StationReagentUsage,
)


@admin.register(Patient)
class PatientAdmin(ModelAdmin):
    list_display = ("patient_id", "last_name", "first_name", "birth_date", "gender")
    search_fields = ("patient_id", "last_name", "first_name")


@admin.register(Diagnosis)
class DiagnosisAdmin(ModelAdmin):
    list_display = ("diagnosis_name", "icd_10_code", "icd_o_code")
    search_fields = ("diagnosis_name", "icd_10_code")


@admin.register(Employee)
class EmployeeAdmin(ModelAdmin):
    list_display = ("initials", "last_name", "first_name", "email", "active")
    list_filter = ("active",)
    search_fields = ("initials", "last_name", "first_name")


@admin.register(Reagent)
class ReagentAdmin(ModelAdmin):
    list_display = ("article_number", "reagent_name", "manufacturer",
                    "current_stock", "minimum_stock", "below_minimum")
    search_fields = ("article_number", "reagent_name")


@admin.register(Sample)
class SampleAdmin(ModelAdmin):
    list_display = ("internal_id", "hist_sample_id", "material_type",
                    "entry_date", "patient", "diagnosis", "tumor_content")
    list_filter = ("material_type", "entry_date")
    search_fields = ("internal_id", "hist_sample_id", "patient__patient_id")


@admin.register(ProcessStep)
class ProcessStepAdmin(ModelAdmin):
    list_display = ("sample", "step_type", "nucleic_acid_type", "step_date", "initials")
    list_filter = ("step_type", "nucleic_acid_type", "step_date")
    search_fields = ("sample__internal_id",)


# Stammdaten / Subtypen / Durchgangstabellen mit Unfold ModelAdmin
@admin.register(Device)
class DeviceAdmin(ModelAdmin):
    list_display = ("inventory_number", "device_name", "manufacturer", "location", "purchase_date")
    search_fields = ("inventory_number", "device_name")


@admin.register(Method)
class MethodAdmin(ModelAdmin):
    list_display = ("method_name", "method_type", "description", "sequencing_platform", "pcr_type")
    search_fields = ("method_name", "method_type")


@admin.register(Panel)
class PanelAdmin(ModelAdmin):
    list_display = ("panel_name", "description")
    search_fields = ("panel_name",)


@admin.register(ReagentLot)
class ReagentLotAdmin(ModelAdmin):
    list_display = ("lot_id", "article", "expiry_date", "received_date")
    list_filter = ("expiry_date", "received_date")
    search_fields = ("lot_id", "article__article_number", "article__reagent_name")


@admin.register(SequencingRun)
class SequencingRunAdmin(ModelAdmin):
    list_display = ("run_id", "run_date", "device")
    list_filter = ("run_date", "device")
    search_fields = ("run_id", "device__inventory_number", "device__device_name")


@admin.register(Sectioning)
class SectioningAdmin(ModelAdmin):
    list_display = ("sample", "step_date", "initials", "section_count", "remark")
    list_filter = ("step_date",)
    search_fields = ("sample__internal_id",)


@admin.register(Isolation)
class IsolationAdmin(ModelAdmin):
    list_display = ("sample", "step_type", "nucleic_acid_type", "step_date", "initials", "concentration", "negative_control_ltb")
    list_filter = ("nucleic_acid_type", "step_date")
    search_fields = ("sample__internal_id",)


@admin.register(LibraryPrep)
class LibraryPrepAdmin(ModelAdmin):
    list_display = ("sample", "step_date", "initials", "run", "index_i7", "index_i5", "input_ng")
    list_filter = ("step_date", "run")
    search_fields = ("sample__internal_id", "run__run_id", "index_i7", "index_i5")


@admin.register(SequencingLoading)
class SequencingLoadingAdmin(ModelAdmin):
    list_display = ("sample", "step_date", "initials", "reads", "measured_conc_qubit", "molarity_nm")
    list_filter = ("step_date",)
    search_fields = ("sample__internal_id",)


@admin.register(UsesReagent)
class UsesReagentAdmin(ModelAdmin):
    list_display = ("process_step", "lot", "quantity_used", "unit")
    list_filter = ("lot__article",)
    search_fields = ("process_step__sample__internal_id", "lot__lot_id")


# Nutzerbereich: Dokumente & Kalender
@admin.register(Document)
class DocumentAdmin(ModelAdmin):
    list_display = ("title", "category", "uploaded_by", "uploaded_at")
    list_filter = ("category", "uploaded_at")
    search_fields = ("title", "description")


@admin.register(CalendarEvent)
class CalendarEventAdmin(ModelAdmin):
    list_display = ("title", "category", "start", "end", "all_day", "location", "responsible")
    list_filter = ("category", "start")
    search_fields = ("title", "description", "location")


# Bestand: Bewegungshistorie
@admin.register(StockMovement)
class StockMovementAdmin(ModelAdmin):
    list_display = ("reagent", "movement_type", "quantity", "performed_by", "created_at")
    list_filter = ("movement_type", "created_at")
    search_fields = ("reagent__article_number", "reagent__reagent_name", "note")


# Stationsweiter Reagenzienverbrauch (Sammelerfassung)
class StationReagentUsageInline(TabularInline):
    model = StationReagentUsage
    extra = 0


@admin.register(StationRun)
class StationRunAdmin(ModelAdmin):
    list_display = ("station_run_id", "step_type", "run_date", "initials")
    list_filter = ("step_type", "run_date")
    inlines = [StationReagentUsageInline]


@admin.register(StationReagentUsage)
class StationReagentUsageAdmin(ModelAdmin):
    list_display = ("run", "lot", "quantity_used", "unit")
    list_filter = ("lot__article",)
    search_fields = ("run__station_run_id", "lot__lot_id")
