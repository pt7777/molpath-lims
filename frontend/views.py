from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import F, ProtectedError, Q
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from labor.models import Diagnosis, ProcessStep, Reagent, Sample, SequencingRun

from .forms import SampleForm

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
            {"label": _("Proben gesamt"), "value": Sample.objects.count(), "icon": "tube", "hint": ""},
            {"label": _("Proben im Workflow"), "value": in_workflow, "icon": "home", "hint": ""},
            {"label": _("Sequenzierläufe"), "value": SequencingRun.objects.count(), "icon": "devices", "hint": ""},
            {"label": _("Reagenzien unter Mindestbestand"), "value": low_reagents, "icon": "devices",
             "hint": _("Nachbestellung prüfen") if low_reagents else ""},
        ],
        "sample_rows": sample_rows,
    }
    return render(request, "frontend/home.html", context)


def sample_list(request):
    """Probenübersicht mit Suche und Filtern (Material, Status), serverseitig paginiert."""
    q = request.GET.get("q", "").strip()
    material = request.GET.get("material", "")
    status = request.GET.get("status", "")

    samples = (
        Sample.objects
        .select_related("patient", "diagnosis")
        .prefetch_related("process_steps")
    )
    if q:
        samples = samples.filter(
            Q(internal_id__icontains=q)
            | Q(hist_sample_id__icontains=q)
            | Q(patient__last_name__icontains=q)
            | Q(patient__first_name__icontains=q)
        )
    if material:
        samples = samples.filter(material_type=material)

    seq = ProcessStep.StepType.SEQUENCING_LOADING
    if status == "received":
        samples = samples.filter(process_steps__isnull=True)
    elif status == "completed":
        samples = samples.filter(process_steps__step_type=seq)
    elif status == "in_progress":
        samples = samples.filter(process_steps__isnull=False).exclude(process_steps__step_type=seq)

    samples = samples.order_by("-entry_date", "-sample_id").distinct()

    paginator = Paginator(samples, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    sample_rows = []
    for sample in page_obj:
        code, label = _derive_status(sample)
        sample_rows.append({"sample": sample, "status": code, "status_label": label})

    # Aktuelle Filter für die Seitenlinks erhalten (ohne page-Parameter).
    params = request.GET.copy()
    params.pop("page", None)

    context = {
        "page_title": _("Probenübersicht"),
        "active_section": "samples",
        "sample_rows": sample_rows,
        "page_obj": page_obj,
        "paginator": paginator,
        "querystring": params.urlencode(),
        "page_label": _("Seite %(current)s von %(total)s")
        % {"current": page_obj.number, "total": paginator.num_pages},
        "q": q,
        "material": material,
        "status": status,
        "has_filters": bool(q or material or status),
        "material_options": [{"value": "", "label": _("Alle")}]
        + [{"value": code, "label": label} for code, label in Sample.Material.choices],
        "status_options": [
            {"value": "", "label": _("Alle")},
            {"value": "received", "label": _("Eingegangen")},
            {"value": "in_progress", "label": _("In Bearbeitung")},
            {"value": "completed", "label": _("Abgeschlossen")},
        ],
    }
    return render(request, "frontend/sample_list.html", context)


def _step_details(step):
    """Kuratierte, schritttyp-spezifische Detailfelder (Label, Wert) für die Anzeige."""
    detail = step.detail
    if detail is None:
        return []
    St = ProcessStep.StepType
    if step.step_type == St.SECTIONING:
        return [(_("Schnittanzahl"), detail.section_count)]
    if step.step_type == St.ISOLATION:
        return [
            (_("Konzentration (ng/µl)"), detail.concentration),
            (_("Negativkontrolle (LTB)"), _("ok") if detail.negative_control_ltb else _("nicht ok")),
        ]
    if step.step_type == St.LIBRARY_PREP:
        return [
            (_("Lauf"), detail.run_id),
            (_("Index i7"), detail.index_i7),
            (_("Index i5"), detail.index_i5),
            (_("Input (ng)"), detail.input_ng),
        ]
    if step.step_type == St.SEQUENCING_LOADING:
        return [
            (_("Reads"), detail.reads),
            (_("Molarität (nM)"), detail.molarity_nm),
            (_("Qubit-Konz. (ng/µl)"), detail.measured_conc_qubit),
        ]
    return []


def sample_detail(request, pk):
    """Statusverfolgung: Detailansicht einer Probe mit Workflow-Verlauf."""
    sample = get_object_or_404(Sample.objects.with_workflow(), pk=pk)
    steps = list(sample.process_steps.all())  # vorsortiert inkl. Actor/Subtyp/Reagenzien
    code, label = _derive_status(sample)

    # Pipeline der vier Stufen als monotone Kette: bis einschließlich der
    # weitesten erreichten Stufe gilt alles als erledigt, die nächste offene als
    # aktuell, der Rest als ausstehend. So bleibt die Anzeige widerspruchsfrei
    # (und mit dem Status-Badge konsistent), auch wenn eine Zwischenstufe nicht
    # erfasst wurde.
    present = {s.step_type for s in steps}
    reached = max((i for i, st in enumerate(_STAGE_ORDER) if st in present), default=-1)
    stages = []
    for i, st in enumerate(_STAGE_ORDER):
        state = "done" if i <= reached else ("current" if i == reached + 1 else "pending")
        stages.append({"label": _(dict(ProcessStep.StepType.choices)[st]), "state": state})

    steps_data = [{
        "type_label": s.get_step_type_display(),
        "nucleic_acid": s.nucleic_acid_type,
        "show_na": s.nucleic_acid_type != ProcessStep.NucleicAcid.NONE,
        "date": s.step_date,
        "actor": s.initials,
        "remark": s.remark,
        "details": _step_details(s),
        "reagents": list(s.reagent_usages.all()),
    } for s in steps]

    context = {
        "page_title": _("Probe %(id)s") % {"id": sample.internal_id},
        "active_section": "samples",
        "sample": sample,
        "status": code,
        "status_label": label,
        "stages": stages,
        "steps": steps_data,
    }
    return render(request, "frontend/sample_detail.html", context)


def sample_create(request):
    """Probeneingang: Formular zum Erfassen einer neuen Probe (Patient als Freitext)."""
    if request.method == "POST":
        form = SampleForm(request.POST)
        if form.is_valid():
            sample = form.save()
            messages.success(request, _("Probe %(id)s wurde erfasst.") % {"id": sample.internal_id})
            return redirect("frontend:home")
    else:
        form = SampleForm(initial={"entry_date": timezone.localdate()})

    diagnoses = Diagnosis.objects.order_by("diagnosis_name")
    blank = [{"value": "", "label": _("— bitte wählen —")}]
    context = {
        "page_title": _("Probeneingang"),
        "active_section": "intake",
        "form": form,
        "material_options": blank + [{"value": code, "label": label} for code, label in Sample.Material.choices],
        "diagnosis_options": blank + [{"value": str(d.pk), "label": d.diagnosis_name} for d in diagnoses],
        "diagnoses": diagnoses,
    }
    return render(request, "frontend/sample_form.html", context)


@require_POST
def diagnosis_create(request):
    """Legt eine neue Diagnose aus der Verwaltung des Probeneingangs an."""
    name = (request.POST.get("diagnosis_name") or "").strip()
    if not name:
        messages.error(request, _("Bitte einen Diagnosenamen eingeben."))
    else:
        _diag, created = Diagnosis.objects.get_or_create(diagnosis_name=name)
        if created:
            messages.success(request, _("Diagnose %(name)s wurde hinzugefügt.") % {"name": name})
        else:
            messages.info(request, _("Diagnose %(name)s ist bereits vorhanden.") % {"name": name})
    return redirect("frontend:sample_create")


@require_POST
def diagnosis_delete(request, pk):
    """Löscht eine Diagnose aus der Verwaltung des Probeneingangs.

    Von Proben referenzierte Diagnosen sind per FK (PROTECT) geschützt und
    erzeugen statt eines Fehlers eine verständliche Meldung.
    """
    diagnosis = get_object_or_404(Diagnosis, pk=pk)
    name = diagnosis.diagnosis_name
    try:
        diagnosis.delete()
        messages.success(request, _("Diagnose %(name)s wurde gelöscht.") % {"name": name})
    except ProtectedError:
        messages.error(
            request,
            _("Diagnose %(name)s kann nicht gelöscht werden, da sie von Proben verwendet wird.")
            % {"name": name},
        )
    return redirect("frontend:sample_create")


def components(request):
    """Demo-/Galerieseite für die wiederverwendbaren UI-Komponenten."""
    context = {
        "page_title": _("UI-Komponenten"),
        "active_section": "components",
        "material_options": [
            {"value": "FFPE", "label": "FFPE-Gewebe"},
            {"value": "LB", "label": "Liquid Biopsy"},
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
