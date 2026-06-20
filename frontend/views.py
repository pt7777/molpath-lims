from django.db.models import F
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from labor.models import ProcessStep, Reagent, Sample, SequencingRun

# Reihenfolge der Workflow-Stufen (für die Bestimmung der weitesten erreichten Stufe).
_STAGE_ORDER = [
    ProcessStep.StepType.SECTIONING,
    ProcessStep.StepType.ISOLATION,
    ProcessStep.StepType.LIBRARY_PREP,
    ProcessStep.StepType.SEQUENCING_LOADING,
]


def _derive_status(sample):
    """Leitet aus den vorhandenen Prozessschritten einen Anzeigestatus ab.

    Rückgabe: (status_code, optionales_label)
    """
    types = {step.step_type for step in sample.process_steps.all()}
    if not types:
        return "received", None
    if ProcessStep.StepType.SEQUENCING_LOADING in types:
        return "completed", None
    current = max(types, key=_STAGE_ORDER.index)
    return "in_progress", _(dict(ProcessStep.StepType.choices)[current])


def home(request):
    """Dashboard mit echten Kennzahlen und den letzten Proben."""
    completed_ids = set(
        ProcessStep.objects
        .filter(step_type=ProcessStep.StepType.SEQUENCING_LOADING)
        .values_list("sample_id", flat=True)
    )
    in_workflow = (
        Sample.objects
        .filter(process_steps__isnull=False)
        .exclude(sample_id__in=completed_ids)
        .distinct()
        .count()
    )
    low_reagents = Reagent.objects.filter(current_stock__lt=F("minimum_stock")).count()

    recent = (
        Sample.objects
        .select_related("patient")
        .prefetch_related("process_steps")
        .order_by("-entry_date", "-sample_id")[:8]
    )
    sample_rows = []
    for sample in recent:
        code, label = _derive_status(sample)
        sample_rows.append({"sample": sample, "status": code, "status_label": label})

    context = {
        "page_title": _("Dashboard"),
        "active_section": "dashboard",
        "stat_cards": [
            {"label": _("Proben gesamt"), "value": Sample.objects.count(), "icon": "workflow", "hint": ""},
            {"label": _("Proben im Workflow"), "value": in_workflow, "icon": "home", "hint": ""},
            {"label": _("Sequenzierläufe"), "value": SequencingRun.objects.count(), "icon": "devices", "hint": ""},
            {"label": _("Reagenzien unter Mindestbestand"), "value": low_reagents, "icon": "devices",
             "hint": _("Nachbestellung prüfen") if low_reagents else ""},
        ],
        "sample_rows": sample_rows,
    }
    return render(request, "frontend/home.html", context)


def components(request):
    """Demo-/Galerieseite für die wiederverwendbaren UI-Komponenten."""
    context = {
        "page_title": _("UI-Komponenten"),
        "active_section": "components",
        "material_options": [
            {"value": "FFPE", "label": "FFPE-Gewebe"},
            {"value": "LB", "label": "Flüssigbiopsie"},
            {"value": "FRESH", "label": "Frischgewebe"},
        ],
    }
    return render(request, "frontend/components.html", context)


@require_POST
def set_theme(request):
    """Schaltet ohne JavaScript serverseitig zwischen Hell- und Dark-Mode um.

    Speicherung im Cookie (1 Jahr), damit die Wahl ohne Login/DB bestehen bleibt.
    """
    theme = request.POST.get("theme")
    if theme not in ("light", "dark"):
        theme = "dark" if request.COOKIES.get("theme") == "light" else "light"
    next_url = request.POST.get("next") or reverse("frontend:home")
    response = HttpResponseRedirect(next_url)
    response.set_cookie("theme", theme, max_age=60 * 60 * 24 * 365, samesite="Lax")
    return response
