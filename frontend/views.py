import calendar as _calendar
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import F, ProtectedError, Q, Sum
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from labor.models import (
    CalendarEvent, Device, Diagnosis, Document, Employee, LibraryPrep, Panel,
    Patient, ProcessStep, Reagent, ReagentLot, Sample, Sectioning,
    SequencingRun, StationReagentUsage, StationRun, StockMovement, UsesReagent,
)

from .forms import (
    DeviceForm, DocumentForm, EmployeeForm, IsolationForm, LibraryPrepDataForm,
    LibraryPrepForm, ReagentForm, ReagentLotForm, SampleForm, SectioningForm,
    SequencingLoadingForm, StockAdjustForm,
)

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
        rows = [
            (_("Lauf"), detail.run_id),
            (_("Index i7"), detail.index_i7),
            (_("Index i5"), detail.index_i5),
            (_("Input (ng)"), detail.input_ng),
        ]
        if detail.gender_check_date:
            rows.append((
                _("Geschlechtskontrolle"),
                f"{detail.gender_check_date:%d.%m.%Y} · {detail.gender_check_initials_id}",
            ))
        return rows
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

    # DNA+RNA-Mehrfacherfassung: je per-NAT-Station mit genau einer erfassten
    # Nukleinsäure die fehlende als „erfassen"-Link anbieten (zweite NAT über die
    # Detailseite, nicht über die Arbeitsliste).
    per_nat_urls = {
        ProcessStep.StepType.ISOLATION: "frontend:isolation_create",
        ProcessStep.StepType.LIBRARY_PREP: "frontend:library_prep_create",
        ProcessStep.StepType.SEQUENCING_LOADING: "frontend:sequencing_create",
    }
    pending_nat = []
    for st, url_name in per_nat_urls.items():
        recorded = {s.nucleic_acid_type for s in steps if s.step_type == st} & _BOTH_NATS
        if len(recorded) == 1:
            pending_nat.append({
                "label": _(dict(ProcessStep.StepType.choices)[st]),
                "nat": (_BOTH_NATS - recorded).pop(),
                "url": reverse(url_name, args=[sample.pk]),
            })

    context = {
        "page_title": _("Probe %(id)s") % {"id": sample.internal_id},
        "active_section": "samples",
        "sample": sample,
        "status": code,
        "status_label": label,
        "stages": stages,
        "steps": steps_data,
        "pending_nat": pending_nat,
    }
    return render(request, "frontend/sample_detail.html", context)


def _employee_options():
    """Auswahloptionen aktiver Mitarbeiter für die Bearbeiter-Felder der Stationen."""
    employees = Employee.objects.filter(active=True).order_by("initials")
    return [{"value": "", "label": _("— bitte wählen —")}] + [
        {"value": e.pk, "label": f"{e.initials} — {e.last_name}, {e.first_name}"}
        for e in employees
    ]


def _nat_options(exclude=()):
    """Auswahloptionen Nukleinsäure (DNA/RNA) für die per-NAT-Stationen.

    `exclude` blendet bereits erfasste NAT aus (DNA+RNA-Mehrfacherfassung: je
    Probe und Station höchstens ein DNA- und ein RNA-Schritt).
    """
    exclude = set(exclude)
    options = [{"value": "", "label": _("— bitte wählen —")}]
    for nat in (ProcessStep.NucleicAcid.DNA, ProcessStep.NucleicAcid.RNA):
        if nat not in exclude:
            options.append({"value": nat, "label": str(nat.value)})
    return options


def _recorded_nats(sample, step_type):
    """Bereits erfasste Nukleinsäuren (DNA/RNA) einer Probe für einen Schritttyp."""
    return set(
        sample.process_steps.filter(step_type=step_type)
        .values_list("nucleic_acid_type", flat=True)
    )


# Die beiden je Station erfassbaren Nukleinsäuren (NONE ist nur probenweit/Schnitte).
_BOTH_NATS = {ProcessStep.NucleicAcid.DNA, ProcessStep.NucleicAcid.RNA}


# Reagenzienverbrauch in den Stationen: feste Anzahl optionaler Verbrauchszeilen
# (No-JS, daher kein dynamisches Hinzufügen). Leere Zeilen werden ignoriert.
_USAGE_ROWS = 3


def _reagent_lot_options():
    """Auswahloptionen verfügbarer Reagenzchargen für die Verbrauchserfassung."""
    lots = ReagentLot.objects.select_related("article").order_by(
        "article__reagent_name", "lot_id")
    return [{"value": "", "label": _("— keine —")}] + [
        {"value": lot.pk, "label": f"{lot.article.reagent_name} · {lot.lot_id}"}
        for lot in lots
    ]


def _reagent_usage_rows(post=None):
    """Verbrauchszeilen (Feldnamen + ggf. eingegebene Werte) zum Rendern.

    Hält die Eingaben über Server-Roundtrips „sticky"; ohne `post` leere Zeilen.
    """
    return [{
        "lot_name": f"usage_lot_{i}",
        "qty_name": f"usage_qty_{i}",
        "lot": (post.get(f"usage_lot_{i}") if post else "") or "",
        "qty": (post.get(f"usage_qty_{i}") if post else "") or "",
    } for i in range(_USAGE_ROWS)]


def _collect_reagent_usages(post):
    """Liest die optionalen Verbrauchszeilen aus dem POST.

    Eine Zeile zählt, sobald eine Charge gewählt ist; dann ist eine Menge > 0
    Pflicht. Die Einheit wird aus dem Reagenz der Charge übernommen.
    Rückgabe: (Liste (lot, menge, einheit), Fehlertext oder None).
    """
    usages, seen = [], set()
    for i in range(_USAGE_ROWS):
        lot_id = (post.get(f"usage_lot_{i}") or "").strip()
        if not lot_id:
            continue
        if lot_id in seen:
            return [], _("Jede Charge darf je Schritt nur einmal verbraucht werden.")
        seen.add(lot_id)
        lot = ReagentLot.objects.select_related("article").filter(pk=lot_id).first()
        if lot is None:
            return [], _("Unbekannte Charge ausgewählt.")
        qty = _parse_decimal(post.get(f"usage_qty_{i}"))
        if qty is None or qty <= 0:
            return [], _("Bitte für jede gewählte Charge eine Menge größer 0 angeben.")
        usages.append((lot, qty, lot.article.unit or ""))
    return usages, None


def _save_station_usages(step_type, run_date, initials_obj, usages):
    """Legt für einen Stationslauf den Materialverbrauch an (oder nichts, wenn leer).

    Der Verbrauch der Sammelerfassung gilt **stationsweit** (für alle gemeinsam
    verarbeiteten Proben), nicht je Probe — daher ein `StationRun` (Kopf) mit
    `StationReagentUsage`-Zeilen statt `UsesReagent`. Nur wenn mindestens eine
    Verbrauchszeile vorliegt, entsteht ein Lauf. In derselben Transaktion wie die
    Schritte aufrufen. Rückgabe: der `StationRun` oder None.
    """
    if not usages:
        return None
    run = StationRun.objects.create(
        step_type=step_type, run_date=run_date, initials=initials_obj)
    for lot, qty, unit in usages:
        StationReagentUsage.objects.create(
            run=run, lot=lot, quantity_used=qty, unit=unit)
    return run


def _batch_done_url(url_name, samples, run=None):
    """Done-URL einer Sammelerfassung: ?ids=<pks>[&run=<StationRun-pk>]."""
    ids = ",".join(str(sample.pk) for sample in samples)
    url = f"{reverse(url_name)}?ids={ids}"
    if run is not None:
        url += f"&run={run.pk}"
    return url


def _station_usages(run_id):
    """Verbrauchszeilen eines Stationslaufs (für die Übersicht); [] ohne gültige ID."""
    if not (run_id or "").isdigit():
        return []
    return list(
        StationReagentUsage.objects
        .filter(run_id=int(run_id))
        .select_related("lot__article")
        .order_by("lot__article__reagent_name", "lot_id")
    )


def workflow_overview(request):
    """Stationsübersicht des Laborworkflows (Pipeline-Stufen als Stationen).

    Nur die Station „Schnitte" ist umgesetzt; die übrigen drei sind als „bald"
    markiert und wachsen in späteren Schritten nach.
    """
    labels = dict(ProcessStep.StepType.choices)
    St = ProcessStep.StepType
    due_sectioning = Sample.objects.filter(process_steps__isnull=True).count()
    due_isolation = _samples_due_for_isolation().count()
    due_library_prep = _samples_due_for_library_prep().count()
    due_sequencing = _samples_due_for_sequencing().count()
    stations = [
        {"label": _(labels[St.SECTIONING]), "due": due_sectioning,
         "url": reverse("frontend:station_sectioning"), "ready": True},
        {"label": _(labels[St.ISOLATION]), "due": due_isolation,
         "url": reverse("frontend:station_isolation"), "ready": True},
        {"label": _(labels[St.LIBRARY_PREP]), "due": due_library_prep,
         "url": reverse("frontend:station_library_prep"), "ready": True},
        {"label": _(labels[St.SEQUENCING_LOADING]), "due": due_sequencing,
         "url": reverse("frontend:station_sequencing"), "ready": True},
    ]
    context = {
        "page_title": _("Laborworkflow"),
        "active_section": "workflow",
        "stations": stations,
    }
    return render(request, "frontend/workflow.html", context)


def station_sectioning(request):
    """Arbeitsliste der Station Schnitte: Proben, die noch geschnitten werden müssen.

    „Fällig" ist eine Probe ohne jeden Prozessschritt (Schnitte ist die erste
    Stufe der Kette). Älteste zuerst (FIFO-Arbeitsschlange).
    """
    samples = (
        Sample.objects
        .filter(process_steps__isnull=True)
        .select_related("patient", "diagnosis")
        .order_by("entry_date", "internal_id")
    )
    context = {
        "page_title": _("Station Schnitte"),
        "active_section": "workflow",
        "samples": samples,
    }
    return render(request, "frontend/station_sectioning.html", context)


def sectioning_create(request, pk):
    """Dokumentiert einen Schnitt-Schritt für eine Probe (Station Schnitte)."""
    sample = get_object_or_404(
        Sample.objects.select_related("patient", "diagnosis"), pk=pk)

    # Schnitte ist die erste Stufe; bereits geschnittene Proben nicht erneut erfassen
    # (schützt zugleich vor dem Verletzen des Geschäftsschlüssels).
    if sample.process_steps.filter(step_type=ProcessStep.StepType.SECTIONING).exists():
        messages.info(
            request, _("Für %(id)s wurden bereits Schnitte erfasst.") % {"id": sample.internal_id})
        return redirect("frontend:station_sectioning")

    if request.method == "POST":
        form = SectioningForm(request.POST)
        if form.is_valid():
            step = form.save(commit=False)
            step.sample = sample
            step.save()
            messages.success(
                request, _("Schnitte für %(id)s wurden erfasst.") % {"id": sample.internal_id})
            return redirect("frontend:station_sectioning")
    else:
        form = SectioningForm(initial={"step_date": timezone.localdate()})

    context = {
        "page_title": _("Schnitte erfassen"),
        "active_section": "workflow",
        "sample": sample,
        "form": form,
        "employee_options": _employee_options(),
    }
    return render(request, "frontend/sectioning_form.html", context)


def _samples_due_for_isolation():
    """Proben, die zur Isolierung anstehen: Schnitte erfasst, Isolierung noch nicht."""
    St = ProcessStep.StepType
    return (
        Sample.objects
        .filter(process_steps__step_type=St.SECTIONING)
        .exclude(process_steps__step_type=St.ISOLATION)
        .distinct()
    )


def station_isolation(request):
    """Arbeitsliste der Station Isolierung (älteste zuerst)."""
    samples = (
        _samples_due_for_isolation()
        .select_related("patient", "diagnosis")
        .order_by("entry_date", "internal_id")
    )
    context = {
        "page_title": _("Station Isolierung"),
        "active_section": "workflow",
        "samples": samples,
    }
    return render(request, "frontend/station_isolation.html", context)


def isolation_create(request, pk):
    """Dokumentiert einen Isolierungs-Schritt für eine Probe (Station Isolierung)."""
    sample = get_object_or_404(
        Sample.objects.select_related("patient", "diagnosis"), pk=pk)
    St = ProcessStep.StepType

    # Reihenfolge der Kette absichern: Schnitte zuerst. DNA und RNA dürfen je
    # einmal erfasst werden (Mehrfacherfassung); ist beides schon da -> fertig.
    if not sample.process_steps.filter(step_type=St.SECTIONING).exists():
        messages.info(
            request, _("Für %(id)s müssen zuerst Schnitte erfasst werden.") % {"id": sample.internal_id})
        return redirect("frontend:station_isolation")
    recorded_nats = _recorded_nats(sample, St.ISOLATION)
    if _BOTH_NATS <= recorded_nats:
        messages.info(
            request, _("Für %(id)s sind bereits DNA und RNA erfasst.") % {"id": sample.internal_id})
        return redirect("frontend:station_isolation")

    if request.method == "POST":
        form = IsolationForm(request.POST)
        usages, usage_error = _collect_reagent_usages(request.POST)
        duplicate_nat = request.POST.get("nucleic_acid_type") in recorded_nats
        if form.is_valid() and not usage_error and not duplicate_nat:
            with transaction.atomic():
                step = form.save(commit=False)
                step.sample = sample
                step.save()
                for lot, qty, unit in usages:
                    UsesReagent.objects.create(
                        process_step=step, lot=lot, quantity_used=qty, unit=unit)
            messages.success(
                request, _("Isolierung für %(id)s wurde erfasst.") % {"id": sample.internal_id})
            return redirect("frontend:station_isolation")
        if duplicate_nat:
            messages.error(
                request, _("Für %(id)s ist %(nat)s bereits erfasst.") % {
                    "id": sample.internal_id, "nat": request.POST.get("nucleic_acid_type")})
        if usage_error:
            messages.error(request, usage_error)
        usage_rows = _reagent_usage_rows(request.POST)
    else:
        form = IsolationForm(initial={"step_date": timezone.localdate()})
        usage_rows = _reagent_usage_rows()

    context = {
        "page_title": _("Isolierung erfassen"),
        "active_section": "workflow",
        "sample": sample,
        "form": form,
        "employee_options": _employee_options(),
        "nat_options": _nat_options(exclude=recorded_nats),
        "lot_options": _reagent_lot_options(),
        "usage_rows": usage_rows,
    }
    return render(request, "frontend/isolation_form.html", context)


def isolation_batch(request):
    """Sammelerfassung der Isolierung für mehrere Proben gleichzeitig (No-JS).

    Zwei Phasen über denselben Endpoint:
    1. Die Arbeitsliste postet die markierten Proben -> Formular wird angezeigt
       (Isolierungsdatum vorbelegt, leere Probenzeilen).
    2. Das Formular postet mit `action=save` -> alle Proben werden gemeinsam in
       einer Transaktion erfasst; danach Weiterleitung auf die Übersicht.

    Generelle Angaben (Datum, Bearbeiter, Negativkontrolle) gelten global für
    alle markierten Proben; je Probe sind DNA- und/oder RNA-Konzentration erfassbar
    (für jede angegebene wird ein eigener Schritt angelegt; mindestens eine Pflicht).
    Nur fällige Proben (Schnitte erfasst, Isolierung noch nicht) werden zugelassen.
    """
    if request.method != "POST":
        return redirect("frontend:station_isolation")

    pks = request.POST.getlist("samples")
    samples = list(
        _samples_due_for_isolation()
        .select_related("patient", "diagnosis")
        .filter(pk__in=pks)
        .order_by("entry_date", "internal_id")
    )
    if not samples:
        messages.info(request, _("Bitte mindestens eine fällige Probe auswählen."))
        return redirect("frontend:station_isolation")

    saving = request.POST.get("action") == "save"
    step_date = (request.POST.get("step_date") or "").strip() if saving else timezone.localdate().isoformat()
    initials = (request.POST.get("initials") or "").strip()
    ltb = bool(request.POST.get("negative_control_ltb"))
    # Materialverbrauch gilt stationsweit (alle Proben gemeinsam), nicht je Probe.
    usages, usage_error = _collect_reagent_usages(request.POST) if saving else ([], None)

    # Je Probe sind DNA und/oder RNA erfassbar (eine Konzentration je NAT). Es wird
    # für jede angegebene Konzentration ein eigener Isolierungs-Schritt angelegt;
    # mindestens eine der beiden ist Pflicht.
    DNA = ProcessStep.NucleicAcid.DNA
    RNA = ProcessStep.NucleicAcid.RNA
    rows, to_save, has_error = [], [], False
    global_errors = {"step_date": "", "initials": ""}
    for sample in samples:
        sid = sample.pk
        dna_conc = (request.POST.get(f"dna_conc_{sid}") or "").strip() if saving else ""
        rna_conc = (request.POST.get(f"rna_conc_{sid}") or "").strip() if saving else ""
        row = {
            "sample": sample,
            "dna_name": f"dna_conc_{sid}", "rna_name": f"rna_conc_{sid}",
            "dna_conc": dna_conc, "rna_conc": rna_conc,
            "dna_error": "", "rna_error": "", "row_error": "",
        }
        if saving:
            provided = [(nat, conc, key) for nat, conc, key in (
                (DNA, dna_conc, "dna_error"), (RNA, rna_conc, "rna_error")) if conc != ""]
            if not provided:
                has_error = True
                row["row_error"] = _("Bitte mindestens DNA- oder RNA-Konzentration angeben.")
            for nat, conc, err_key in provided:
                form = IsolationForm({
                    "step_date": step_date, "initials": initials,
                    "nucleic_acid_type": nat, "concentration": conc,
                    "negative_control_ltb": ltb, "remark": "",
                })
                if form.is_valid():
                    to_save.append((form, sample))
                else:
                    has_error = True
                    row[err_key] = form.errors.get("concentration", [""])[0]
                    # Globale Felder sind für alle Zeilen identisch -> Fehler einmal übernehmen.
                    for key in global_errors:
                        global_errors[key] = global_errors[key] or form.errors.get(key, [""])[0]
        rows.append(row)

    if saving and not has_error and not usage_error:
        with transaction.atomic():
            for form, sample in to_save:
                step = form.save(commit=False)
                step.sample = sample
                step.save()
            run = _save_station_usages(
                ProcessStep.StepType.ISOLATION, _parse_date(step_date),
                Employee.objects.filter(pk=initials).first(), usages)
        messages.success(
            request, _("Isolierung für %(count)s Probe(n) erfasst.") % {"count": len(samples)})
        return HttpResponseRedirect(_batch_done_url("frontend:isolation_batch_done", samples, run))
    if saving:
        messages.error(request, usage_error or _("Bitte die markierten Felder prüfen."))

    context = {
        "page_title": _("Isolierung – Sammelerfassung"),
        "active_section": "workflow",
        "rows": rows,
        "sample_pks": [sample.pk for sample in samples],
        "step_date": step_date,
        "initials": initials,
        "ltb": ltb,
        "global_errors": global_errors,
        "employee_options": _employee_options(),
        "lot_options": _reagent_lot_options(),
        "usage_rows": _reagent_usage_rows(request.POST),
    }
    return render(request, "frontend/isolation_batch.html", context)


def isolation_batch_done(request):
    """Übersicht der gerade gemeinsam erfassten Isolierungen (Proben via ?ids=)."""
    ids = [int(x) for x in request.GET.get("ids", "").split(",") if x.strip().isdigit()]
    steps = (
        ProcessStep.objects
        .filter(sample_id__in=ids, step_type=ProcessStep.StepType.ISOLATION)
        .select_related("sample", "sample__patient", "initials", "isolation")
        .order_by("sample__entry_date", "sample__internal_id", "nucleic_acid_type")
    )
    rows = [{
        "sample": step.sample,
        "nat": step.nucleic_acid_type,
        "concentration": step.detail.concentration if step.detail else None,
        "ltb": step.detail.negative_control_ltb if step.detail else None,
        "date": step.step_date,
        "initials": step.initials,
    } for step in steps]
    context = {
        "page_title": _("Isolierung – Übersicht"),
        "active_section": "workflow",
        "rows": rows,
        "station_usages": _station_usages(request.GET.get("run")),
    }
    return render(request, "frontend/isolation_batch_done.html", context)


def _samples_due_for_library_prep():
    """Proben für die Bibliotheksvorbereitung: Isolierung erfasst, Bibliik noch nicht."""
    St = ProcessStep.StepType
    return (
        Sample.objects
        .filter(process_steps__step_type=St.ISOLATION)
        .exclude(process_steps__step_type=St.LIBRARY_PREP)
        .distinct()
    )


def station_library_prep(request):
    """Arbeitsliste der Station Bibliotheksvorbereitung (älteste zuerst)."""
    samples = (
        _samples_due_for_library_prep()
        .select_related("patient", "diagnosis")
        .order_by("entry_date", "internal_id")
    )
    context = {
        "page_title": _("Station Bibliotheksvorbereitung"),
        "active_section": "workflow",
        "samples": samples,
    }
    return render(request, "frontend/station_library_prep.html", context)


def _parse_decimal(raw):
    """Wandelt einen Roh-Eingabewert in Decimal um (None bei leer/ungültig)."""
    if raw is None:
        return None
    raw = str(raw).strip().replace(",", ".")
    if not raw:
        return None
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def _parse_date(raw):
    """Wandelt eine ISO-Eingabe (YYYY-MM-DD) in ein date um (None bei leer/ungültig)."""
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None


def _library_prep_volumes(calc):
    """DNA-/H2O-Volumen aus Konzentration, Ziel-Input und Zielvolumen.

    Formel: dna_volume = input_ng / Konzentration; h2o_volume = Zielvolumen − dna_volume.
    Liefert ein Dict mit auf 2 Nachkommastellen gerundeten Strings (direkt als
    Formular-`initial` nutzbar) oder None, wenn Eingaben fehlen/ungültig sind
    (insbesondere Konzentration ≤ 0).
    """
    conc = _parse_decimal(calc.get("concentration"))
    input_ng = _parse_decimal(calc.get("input_ng"))
    target = _parse_decimal(calc.get("target_volume"))
    if conc is None or conc <= 0 or input_ng is None or target is None:
        return None
    q = Decimal("0.01")
    dna_volume = (input_ng / conc).quantize(q)
    h2o_volume = (target - dna_volume).quantize(q)
    return {
        "input_ng": str(input_ng.quantize(q)),
        "dna_volume_ul": str(dna_volume),
        "h2o_volume_ul": str(h2o_volume),
    }


def library_prep_create(request, pk):
    """Dokumentiert eine Bibliotheksvorbereitung für eine Probe."""
    sample = get_object_or_404(
        Sample.objects.select_related("patient", "diagnosis"), pk=pk)
    St = ProcessStep.StepType

    # Reihenfolge der Kette absichern: Isolierung zuerst. DNA und RNA je einmal
    # erfassbar (Mehrfacherfassung); ist beides schon da -> fertig.
    if not sample.process_steps.filter(step_type=St.ISOLATION).exists():
        messages.info(
            request, _("Für %(id)s muss zuerst eine Isolierung erfasst werden.") % {"id": sample.internal_id})
        return redirect("frontend:station_library_prep")
    recorded_nats = _recorded_nats(sample, St.LIBRARY_PREP)
    if _BOTH_NATS <= recorded_nats:
        messages.info(
            request, _("Für %(id)s sind bereits DNA und RNA erfasst.") % {"id": sample.internal_id})
        return redirect("frontend:station_library_prep")

    calc = {"concentration": "", "input_ng": "", "target_volume": ""}

    if request.method == "POST":
        calc = {
            "concentration": request.POST.get("calc_concentration", "").strip(),
            "input_ng": request.POST.get("calc_input_ng", "").strip(),
            "target_volume": request.POST.get("calc_target_volume", "").strip(),
        }
        usage_rows = _reagent_usage_rows(request.POST)
        if request.POST.get("action") == "calc":
            # Volumen-Rechner (No-JS): Server-Roundtrip, der die Felder vorbefüllt,
            # ohne zu speichern. Bewusst ungebundenes Formular -> keine
            # Pflichtfeld-Fehler für noch nicht ausgefüllte Felder.
            initial = {name: request.POST.get(name) for name in LibraryPrepForm.base_fields}
            result = _library_prep_volumes(calc)
            if result is None:
                messages.info(
                    request, _("Bitte Konzentration (über 0), Ziel-Input und Zielvolumen angeben."))
            else:
                initial.update(result)
                if Decimal(result["h2o_volume_ul"]) < 0:
                    messages.info(
                        request, _("Hinweis: Das DNA-Volumen ist größer als das Zielvolumen; das H2O-Volumen ist negativ."))
            form = LibraryPrepForm(initial=initial)
        else:
            form = LibraryPrepForm(request.POST)
            usages, usage_error = _collect_reagent_usages(request.POST)
            duplicate_nat = request.POST.get("nucleic_acid_type") in recorded_nats
            if form.is_valid() and not usage_error and not duplicate_nat:
                with transaction.atomic():
                    step = form.save(commit=False)
                    step.sample = sample
                    step.save()
                    for lot, qty, unit in usages:
                        UsesReagent.objects.create(
                            process_step=step, lot=lot, quantity_used=qty, unit=unit)
                messages.success(
                    request, _("Bibliotheksvorbereitung für %(id)s wurde erfasst.") % {"id": sample.internal_id})
                return redirect("frontend:station_library_prep")
            if duplicate_nat:
                messages.error(
                    request, _("Für %(id)s ist %(nat)s bereits erfasst.") % {
                        "id": sample.internal_id, "nat": request.POST.get("nucleic_acid_type")})
            if usage_error:
                messages.error(request, usage_error)
    else:
        form = LibraryPrepForm(initial={"step_date": timezone.localdate()})
        usage_rows = _reagent_usage_rows()

    runs = SequencingRun.objects.order_by("-run_date", "run_id")
    context = {
        "page_title": _("Bibliotheksvorbereitung erfassen"),
        "active_section": "workflow",
        "sample": sample,
        "form": form,
        "calc": calc,
        "employee_options": _employee_options(),
        "nat_options": _nat_options(exclude=recorded_nats),
        "lot_options": _reagent_lot_options(),
        "usage_rows": usage_rows,
        "run_options": [{"value": "", "label": _("— bitte wählen —")}]
        + [{"value": r.pk, "label": f"{r.run_id} · {r.run_date:%d.%m.%Y}"} for r in runs],
    }
    return render(request, "frontend/library_prep_form.html", context)


# Per-Probe-Felder der Bibliotheks-Sammelerfassung: Bereich 1 (Bibliotheksdaten)
# und Bereich 2 (Input-Rechner). Alle Werte bleiben über Roundtrips „sticky".
_LP_BEREICH1_FIELDS = ("panel", "i7", "i5", "dna_quantus", "dna_tapestation",
                       "dna_fraglen", "rna_quantus", "rna_tapestation", "rna_fraglen",
                       "comment")
_LP_CALC_FIELDS = ("dilution", "dna_conc", "dna_ul", "h2o_ul", "endvol", "input_ng")
_LP_ROW_FIELDS = _LP_BEREICH1_FIELDS + _LP_CALC_FIELDS

# Input-Rechner: Modus-Voreinstellungen (Ziel-Input ng, Endvolumen µl).
_LP_MODE_DEFAULTS = {
    LibraryPrep.LibraryMode.TARGETED_DNA: (Decimal("50"), Decimal("16.5")),
    LibraryPrep.LibraryMode.MULTIMODAL: (Decimal("100"), Decimal("11.8")),
}
# Kandidaten für Rundverdünnungen (1:n) bei zu hoher Konzentration.
_LP_DILUTION_FACTORS = (10, 20, 50, 100, 200, 500, 1000)
# Abbildung der LibraryPrepDataForm-Feldfehler auf die Zeilen-Feldnamen (DNA/RNA).
_LP_DNA_ERR = {"index_i7": "i7", "index_i5": "i5", "conc_quantus": "dna_quantus",
               "conc_tapestation": "dna_tapestation", "fragment_length_bp": "dna_fraglen",
               "comment": "comment"}
_LP_RNA_ERR = {"index_i7": "i7", "index_i5": "i5", "conc_quantus": "rna_quantus",
               "conc_tapestation": "rna_tapestation", "fragment_length_bp": "rna_fraglen",
               "comment": "comment"}


def _panel_options():
    """Auswahloptionen aller Panels (String-Werte, damit Re-Select nach Fehler greift)."""
    panels = Panel.objects.order_by("panel_name")
    return [{"value": "", "label": _("— bitte wählen —")}] + [
        {"value": str(p.pk), "label": p.panel_name} for p in panels]


def _isolation_dna_conc(samples):
    """Map sample_pk -> DNA-Isolierungskonzentration (Start DNA) für die Anzeige."""
    steps = (
        ProcessStep.objects
        .filter(sample__in=samples, step_type=ProcessStep.StepType.ISOLATION,
                nucleic_acid_type=ProcessStep.NucleicAcid.DNA)
        .select_related("isolation")
    )
    return {s.sample_id: s.detail.concentration for s in steps if s.detail}


def _lp_data_form(vals, quantus_key, tapestation_key, fraglen_key):
    """Baut ein LibraryPrepDataForm für einen DNA- bzw. RNA-Schritt aus den Zeilenwerten."""
    return LibraryPrepDataForm({
        "index_i7": vals["i7"], "index_i5": vals["i5"],
        "conc_quantus": vals[quantus_key], "conc_tapestation": vals[tapestation_key],
        "fragment_length_bp": vals[fraglen_key], "comment": vals["comment"],
    })


def _suggest_dilution(conc, target_input):
    """Schlägt eine Rundverdünnung (1:n) vor, sodass das DNA-Volumen in (1, 20) µl liegt."""
    for factor in _LP_DILUTION_FACTORS:
        dna_ul = target_input * factor / conc
        if Decimal("1") < dna_ul < Decimal("20"):
            return factor
    return None


def _input_calc(conc, target_input, end_volume, dilution):
    """Input-Rechner einer Probe (Bereich 2).

    conc: Start-DNA-Konzentration; dilution: Verdünnungsfaktor (>=1). Rückgabe als
    Dict (dna_conc, dna_ul, h2o_ul, endvol, input_ng), auf 2 NK gerundet, oder None
    bei fehlender/ungültiger Konzentration.

    Sonderfall niedrige Konzentration: reicht das DNA-Volumen über das Endvolumen
    hinaus, werden maximal 20 µl DNA verwendet und das Endvolumen entsprechend
    angepasst (kein H2O); der erreichte Input ergibt sich aus 20 µl × Konzentration.
    """
    if conc is None or conc <= 0:
        return None
    q = Decimal("0.01")
    eff_conc = conc / dilution
    dna_ul = target_input / eff_conc
    input_ng = target_input
    endvol = end_volume
    if dna_ul > endvol:
        dna_ul = min(dna_ul, Decimal("20"))
        endvol = dna_ul
        h2o_ul = Decimal("0")
        input_ng = dna_ul * eff_conc
    else:
        h2o_ul = endvol - dna_ul
    return {
        "dna_conc": eff_conc.quantize(q),
        "dna_ul": dna_ul.quantize(q),
        "h2o_ul": h2o_ul.quantize(q),
        "endvol": endvol.quantize(q),
        "input_ng": input_ng.quantize(q),
    }


def _lp_apply_calc(vals, start_conc, defaults):
    """Befüllt die Bereich-2-Felder einer Zeile (mutiert `vals`).

    Schlägt bei Konzentration > 50 ng/µl und sehr kleinem Pipettiervolumen (< 1 µl)
    automatisch eine Rundverdünnung vor, sofern der Nutzer keine gesetzt hat.
    Rückgabe: True, wenn eine Verdünnung vorgeschlagen wurde.
    """
    target_input, end_volume = defaults
    if start_conc is None or start_conc <= 0:
        return False
    dilution = _parse_decimal(vals.get("dilution")) or Decimal("1")
    if dilution < 1:
        dilution = Decimal("1")
    suggested = False
    if dilution == 1 and start_conc > 50:
        base = _input_calc(start_conc, target_input, end_volume, Decimal("1"))
        if base and base["dna_ul"] < 1:
            factor = _suggest_dilution(start_conc, target_input)
            if factor:
                dilution = Decimal(factor)
                suggested = True
    result = _input_calc(start_conc, target_input, end_volume, dilution)
    if result is None:
        return False
    vals["dilution"] = (str(int(dilution)) if dilution == dilution.to_integral_value()
                        else str(dilution))
    for key in ("dna_conc", "dna_ul", "h2o_ul", "endvol", "input_ng"):
        vals[key] = str(result[key])
    return suggested


def library_prep_batch(request):
    """Sammelerfassung der Bibliotheksdaten (Bereich 1) für mehrere Proben (No-JS).

    Zwei Phasen über denselben Endpoint (wie isolation_batch):
    1. Arbeitsliste postet markierte Proben -> Formular (Datum vorbelegt).
    2. `action=save` -> je Probe wird abhängig vom Modus ein DNA-Schritt
       (Targeted DNA) bzw. ein DNA- + ein RNA-Schritt (NGS Multimodal) gemeinsam
       in einer Transaktion angelegt; danach Weiterleitung auf die Übersicht.

    Generelle Angaben (Datum, Bearbeiter, Laufnummer, Modus, Lauf-Spezifikationen)
    gelten global; Panel/Indizes/Final-DNA/-RNA/Kommentar werden je Probe erfasst.
    Volumen/Input (Input-Rechner, Bereich 2) folgen in einem späteren Schritt.
    """
    if request.method != "POST":
        return redirect("frontend:station_library_prep")

    pks = request.POST.getlist("samples")
    samples = list(
        _samples_due_for_library_prep()
        .select_related("patient", "diagnosis")
        .filter(pk__in=pks)
        .order_by("entry_date", "internal_id")
    )
    if not samples:
        messages.info(request, _("Bitte mindestens eine fällige Probe auswählen."))
        return redirect("frontend:station_library_prep")

    Mode = LibraryPrep.LibraryMode
    action = request.POST.get("action")
    saving = action == "save"
    calculating = action == "calc"
    non_initial = saving or calculating  # Werte kommen aus dem POST (Roundtrip)
    start_dna = _isolation_dna_conc(samples)
    defaults = _LP_MODE_DEFAULTS.get((request.POST.get("library_mode") or "").strip())

    # Globale Angaben (sticky über Roundtrips).
    step_date = (request.POST.get("step_date") or "").strip() if non_initial else timezone.localdate().isoformat()
    initials = (request.POST.get("initials") or "").strip()
    run = (request.POST.get("run") or "").strip()
    mode = (request.POST.get("library_mode") or "").strip()
    dna_run_spec = (request.POST.get("dna_run_spec") or "").strip()
    rna_run_spec = (request.POST.get("rna_run_spec") or "").strip()
    upcr_spec = (request.POST.get("upcr_spec") or "").strip()
    # Materialverbrauch gilt stationsweit (alle Proben gemeinsam), nicht je Probe.
    usages, usage_error = _collect_reagent_usages(request.POST) if saving else ([], None)

    global_errors = {"step_date": "", "initials": "", "run": "", "library_mode": ""}
    rows, to_save, has_error, any_suggestion = [], [], False, False
    initials_obj = run_obj = parsed_date = None

    if saving:
        parsed_date = _parse_date(step_date)
        if parsed_date is None:
            global_errors["step_date"] = _("Bitte ein gültiges Datum angeben.")
        initials_obj = Employee.objects.filter(pk=initials).first()
        if initials_obj is None:
            global_errors["initials"] = _("Bitte einen Bearbeiter wählen.")
        run_obj = SequencingRun.objects.filter(pk=run).first()
        if run_obj is None:
            global_errors["run"] = _("Bitte einen Lauf wählen.")
        if mode not in Mode.values:
            global_errors["library_mode"] = _("Bitte einen Modus wählen.")
        has_error = any(global_errors.values())

    is_multimodal = mode == Mode.MULTIMODAL

    for sample in samples:
        sid = sample.pk
        vals = {f: ((request.POST.get(f"{f}_{sid}") or "").strip() if non_initial else "")
                for f in _LP_ROW_FIELDS}
        row = {
            "sample": sample,
            "start_dna": start_dna.get(sid),
            "names": {f: f"{f}_{sid}" for f in _LP_ROW_FIELDS},
            "vals": vals,
            "errors": {},
        }
        if calculating and defaults is not None:
            # Input-Rechner (Bereich 2): Felder vorbefüllen, ohne zu speichern.
            if _lp_apply_calc(vals, start_dna.get(sid), defaults):
                any_suggestion = True
        if saving:
            panel_obj = Panel.objects.filter(pk=vals["panel"]).first() if vals["panel"] else None
            dna_form = _lp_data_form(vals, "dna_quantus", "dna_tapestation", "dna_fraglen")
            if dna_form.is_valid():
                to_save.append({"form": dna_form, "sample": sample,
                                "nat": ProcessStep.NucleicAcid.DNA, "panel_obj": panel_obj,
                                "run_spec": dna_run_spec if is_multimodal else "",
                                "input_ng": _parse_decimal(vals["input_ng"]),
                                "dna_ul": _parse_decimal(vals["dna_ul"]),
                                "h2o_ul": _parse_decimal(vals["h2o_ul"]),
                                "dilution": _parse_decimal(vals["dilution"])})
            else:
                has_error = True
                for key, errs in dna_form.errors.items():
                    row["errors"][_LP_DNA_ERR.get(key, key)] = errs[0]
            if is_multimodal:
                rna_form = _lp_data_form(vals, "rna_quantus", "rna_tapestation", "rna_fraglen")
                if rna_form.is_valid():
                    to_save.append({"form": rna_form, "sample": sample,
                                    "nat": ProcessStep.NucleicAcid.RNA, "panel_obj": panel_obj,
                                    "run_spec": rna_run_spec})
                else:
                    has_error = True
                    for key, errs in rna_form.errors.items():
                        row["errors"].setdefault(_LP_RNA_ERR.get(key, key), errs[0])
        rows.append(row)

    if saving and not has_error and not usage_error:
        with transaction.atomic():
            for item in to_save:
                step = item["form"].save(commit=False)
                step.sample = item["sample"]
                step.run = run_obj
                step.step_date = parsed_date
                step.initials = initials_obj
                step.nucleic_acid_type = item["nat"]
                step.panel = item["panel_obj"]
                step.library_mode = mode
                step.run_spec = item["run_spec"]
                step.upcr_spec = upcr_spec if mode == Mode.TARGETED_DNA else ""
                if item["nat"] == ProcessStep.NucleicAcid.DNA:
                    # Input-Rechner-Ergebnisse (Bereich 2) am DNA-Schritt ablegen.
                    step.input_ng = item.get("input_ng")
                    step.dna_volume_ul = item.get("dna_ul")
                    step.h2o_volume_ul = item.get("h2o_ul")
                    dil = item.get("dilution")
                    if dil and dil > 1:
                        step.dilution_remark = "1:%d" % int(dil)
                step.save()
            station_run = _save_station_usages(
                ProcessStep.StepType.LIBRARY_PREP, parsed_date, initials_obj, usages)
        messages.success(
            request, _("Bibliotheksdaten für %(count)s Probe(n) erfasst.") % {"count": len(samples)})
        return HttpResponseRedirect(
            _batch_done_url("frontend:library_prep_batch_done", samples, station_run))
    if saving:
        messages.error(request, usage_error or _("Bitte die markierten Felder prüfen."))
    elif calculating:
        if defaults is None:
            messages.info(request, _("Bitte zuerst einen Modus wählen."))
        elif any_suggestion:
            messages.info(request, _("Für einige Proben wurde eine Verdünnung vorgeschlagen; bitte prüfen und ggf. anpassen."))

    context = {
        "page_title": _("Bibliotheksverarbeitung – Sammelerfassung"),
        "active_section": "workflow",
        "rows": rows,
        "sample_pks": [sample.pk for sample in samples],
        "step_date": step_date,
        "initials": initials,
        "run": run,
        "library_mode": mode,
        "is_multimodal": is_multimodal,
        "dna_run_spec": dna_run_spec,
        "rna_run_spec": rna_run_spec,
        "upcr_spec": upcr_spec,
        "global_errors": global_errors,
        "employee_options": _employee_options(),
        "panel_options": _panel_options(),
        "mode_options": [{"value": "", "label": _("— bitte wählen —")}]
        + [{"value": c, "label": l} for c, l in Mode.choices],
        "run_options": [{"value": "", "label": _("— bitte wählen —")}]
        + [{"value": r.pk, "label": f"{r.run_id} · {r.run_date:%d.%m.%Y}"}
           for r in SequencingRun.objects.order_by("-run_date", "run_id")],
        "lot_options": _reagent_lot_options(),
        "usage_rows": _reagent_usage_rows(request.POST),
    }
    return render(request, "frontend/library_prep_batch.html", context)


def library_prep_batch_done(request):
    """Übersicht der gerade gemeinsam erfassten Bibliotheksdaten (Proben via ?ids=)."""
    ids = [int(x) for x in request.GET.get("ids", "").split(",") if x.strip().isdigit()]
    steps = (
        ProcessStep.objects
        .filter(sample_id__in=ids, step_type=ProcessStep.StepType.LIBRARY_PREP)
        .select_related("sample", "sample__patient", "initials", "libraryprep",
                        "libraryprep__panel")
        .order_by("sample__entry_date", "sample__internal_id", "nucleic_acid_type")
    )
    rows = []
    for step in steps:
        d = step.detail
        rows.append({
            "sample": step.sample,
            "nat": step.nucleic_acid_type,
            "panel": d.panel.panel_name if d and d.panel else "—",
            "mode": d.get_library_mode_display() if d and d.library_mode else "—",
            "conc_quantus": d.conc_quantus if d else None,
            "conc_tapestation": d.conc_tapestation if d else None,
            "fragment_length_bp": d.fragment_length_bp if d else None,
            "run": d.run_id if d else "—",
            "date": step.step_date,
            "initials": step.initials,
        })
    context = {
        "page_title": _("Bibliotheksverarbeitung – Übersicht"),
        "active_section": "workflow",
        "rows": rows,
        "station_usages": _station_usages(request.GET.get("run")),
    }
    return render(request, "frontend/library_prep_batch_done.html", context)


def _samples_due_for_sequencing():
    """Proben für die Sequenzierbeladung: Bibliik erfasst, Beladung noch nicht."""
    St = ProcessStep.StepType
    return (
        Sample.objects
        .filter(process_steps__step_type=St.LIBRARY_PREP)
        .exclude(process_steps__step_type=St.SEQUENCING_LOADING)
        .distinct()
    )


# Per-Probe-Eingabefelder der Sequenzier-Sammelerfassung. `sample_conc` wird aus
# Qubit-Konz. × Verdünnungsfaktor berechnet (nicht erfasst); `ffpe_bp`/`ccfna_bp`
# gelten global (unter der Tabelle).
_SEQ_INPUT_FIELDS = ("measured_conc_qubit", "dilution_factor",
                     "estimated_library_size_bp", "molarity_nm", "final_4nm",
                     "library_ul", "reads")


def _library_prep_run(samples):
    """Map sample_pk -> Lauf (SequencingRun) aus dem ersten Library-Prep-Schritt."""
    steps = (
        ProcessStep.objects
        .filter(sample__in=samples, step_type=ProcessStep.StepType.LIBRARY_PREP)
        .select_related("libraryprep", "libraryprep__run")
        .order_by("sample_id", "pk")
    )
    runs = {}
    for step in steps:
        detail = step.detail
        if detail and step.sample_id not in runs:
            runs[step.sample_id] = detail.run
    return runs


def _seq_sample_conc(measured, dilution):
    """sample conc. [ng/µl] = gemessene Qubit-Konz. × Verdünnungsfaktor (oder None)."""
    if measured is None or dilution is None:
        return None
    return (measured * dilution).quantize(Decimal("0.01"))


def station_sequencing(request):
    """Arbeitsliste der Station Sequenzierbeladung (älteste zuerst).

    Anders als die übrigen Stationen ohne manuelle Auswahl: alle fälligen Proben
    (Bibliothek erfasst, Beladung noch nicht) werden gemeinsam in die
    Sammelerfassung geladen. Der Lauf wird je Probe aus dem Library-Prep-Schritt
    abgeleitet (nur Anzeige).
    """
    samples = list(
        _samples_due_for_sequencing()
        .select_related("patient", "diagnosis")
        .order_by("entry_date", "internal_id")
    )
    runs = _library_prep_run(samples)
    rows = [{"sample": sample, "run": runs.get(sample.pk)} for sample in samples]
    context = {
        "page_title": _("Station Sequenzierbeladung"),
        "active_section": "workflow",
        "rows": rows,
        "sample_pks": [sample.pk for sample in samples],
    }
    return render(request, "frontend/station_sequencing.html", context)


def sequencing_create(request, pk):
    """Dokumentiert eine Sequenzierbeladung für eine Probe."""
    sample = get_object_or_404(
        Sample.objects.select_related("patient", "diagnosis"), pk=pk)
    St = ProcessStep.StepType

    # Reihenfolge der Kette absichern: Bibliik zuerst. DNA und RNA je einmal
    # erfassbar (Mehrfacherfassung); ist beides schon da -> fertig.
    if not sample.process_steps.filter(step_type=St.LIBRARY_PREP).exists():
        messages.info(
            request, _("Für %(id)s muss zuerst eine Bibliotheksvorbereitung erfasst werden.") % {"id": sample.internal_id})
        return redirect("frontend:station_sequencing")
    recorded_nats = _recorded_nats(sample, St.SEQUENCING_LOADING)
    if _BOTH_NATS <= recorded_nats:
        messages.info(
            request, _("Für %(id)s sind bereits DNA und RNA erfasst.") % {"id": sample.internal_id})
        return redirect("frontend:station_sequencing")

    if request.method == "POST":
        form = SequencingLoadingForm(request.POST)
        usages, usage_error = _collect_reagent_usages(request.POST)
        duplicate_nat = request.POST.get("nucleic_acid_type") in recorded_nats
        if form.is_valid() and not usage_error and not duplicate_nat:
            with transaction.atomic():
                step = form.save(commit=False)
                step.sample = sample
                step.save()
                for lot, qty, unit in usages:
                    UsesReagent.objects.create(
                        process_step=step, lot=lot, quantity_used=qty, unit=unit)
            messages.success(
                request, _("Sequenzierbeladung für %(id)s wurde erfasst.") % {"id": sample.internal_id})
            return redirect("frontend:station_sequencing")
        if duplicate_nat:
            messages.error(
                request, _("Für %(id)s ist %(nat)s bereits erfasst.") % {
                    "id": sample.internal_id, "nat": request.POST.get("nucleic_acid_type")})
        if usage_error:
            messages.error(request, usage_error)
        usage_rows = _reagent_usage_rows(request.POST)
    else:
        form = SequencingLoadingForm(initial={"step_date": timezone.localdate()})
        usage_rows = _reagent_usage_rows()

    context = {
        "page_title": _("Sequenzierbeladung erfassen"),
        "active_section": "workflow",
        "sample": sample,
        "form": form,
        "employee_options": _employee_options(),
        "nat_options": _nat_options(exclude=recorded_nats),
        "lot_options": _reagent_lot_options(),
        "usage_rows": usage_rows,
    }
    return render(request, "frontend/sequencing_form.html", context)


def sequencing_batch(request):
    """Sammelerfassung der Sequenzierbeladung für alle fälligen Proben (No-JS).

    Anders als Isolierung/Bibliothek ohne manuelle Auswahl: die Station lädt alle
    fälligen Proben direkt. Drei Phasen über denselben Endpoint:
    1. Anzeige (Datum=heute, leere Probenzeilen).
    2. `action=calc` -> sample conc. (= Qubit × Verdünnung) und die Reads-Summe
       berechnen, ohne zu speichern.
    3. `action=save` -> je Probe eine Sequenzierbeladung (probenweit, NAT=keine)
       gemeinsam in einer Transaktion anlegen; danach Weiterleitung auf die Übersicht.

    Datum/Bearbeiter gelten global; FFPE/ccfNA (bp) gelten global (unter der
    Tabelle). Der Lauf wird je Probe aus dem Library-Prep-Schritt abgeleitet (nur
    Anzeige). sample conc. wird berechnet, nicht erfasst. Nur fällige Proben werden
    zugelassen (serverseitige Filterung der mitgeschickten IDs).
    """
    if request.method != "POST":
        return redirect("frontend:station_sequencing")

    pks = request.POST.getlist("samples")
    samples = list(
        _samples_due_for_sequencing()
        .select_related("patient", "diagnosis")
        .filter(pk__in=pks)
        .order_by("entry_date", "internal_id")
    )
    if not samples:
        messages.info(request, _("Keine fälligen Proben."))
        return redirect("frontend:station_sequencing")

    action = request.POST.get("action")
    saving = action == "save"
    calculating = action == "calc"
    non_initial = saving or calculating  # Werte kommen aus dem POST (Roundtrip)
    runs = _library_prep_run(samples)

    # Globale Angaben (sticky über Roundtrips).
    step_date = (request.POST.get("step_date") or "").strip() if non_initial else timezone.localdate().isoformat()
    initials = (request.POST.get("initials") or "").strip()
    ffpe_bp = (request.POST.get("ffpe_bp") or "").strip()
    ccfna_bp = (request.POST.get("ccfna_bp") or "").strip()
    # Materialverbrauch gilt stationsweit (alle Proben gemeinsam), nicht je Probe.
    usages, usage_error = _collect_reagent_usages(request.POST) if saving else ([], None)

    global_errors = {"step_date": "", "initials": ""}
    rows, to_save, has_error, reads_total = [], [], False, 0

    for sample in samples:
        sid = sample.pk
        vals = {f: ((request.POST.get(f"{f}_{sid}") or "").strip() if non_initial else "")
                for f in _SEQ_INPUT_FIELDS}
        sample_conc = _seq_sample_conc(
            _parse_decimal(vals["measured_conc_qubit"]), _parse_decimal(vals["dilution_factor"]))
        reads_val = _parse_decimal(vals["reads"])
        if reads_val is not None and reads_val > 0:
            reads_total += int(reads_val)
        row = {
            "sample": sample,
            "run": runs.get(sid),
            "names": {f: f"{f}_{sid}" for f in _SEQ_INPUT_FIELDS},
            "vals": vals,
            "sample_conc": str(sample_conc) if sample_conc is not None else "",
            "errors": {},
        }
        if saving:
            form = SequencingLoadingForm({
                "step_date": step_date, "initials": initials,
                "nucleic_acid_type": ProcessStep.NucleicAcid.NONE,
                "measured_conc_qubit": vals["measured_conc_qubit"],
                "dilution_factor": vals["dilution_factor"],
                "sample_conc": str(sample_conc) if sample_conc is not None else "",
                "estimated_library_size_bp": vals["estimated_library_size_bp"],
                "molarity_nm": vals["molarity_nm"], "final_4nm": vals["final_4nm"],
                "library_ul": vals["library_ul"], "reads": vals["reads"],
                "ffpe_bp": ffpe_bp, "ccfna_bp": ccfna_bp, "remark": "",
            })
            if form.is_valid():
                to_save.append((form, sample))
            else:
                has_error = True
                for key, errs in form.errors.items():
                    if key in global_errors:
                        # Globale Felder sind für alle Zeilen identisch -> Fehler einmal übernehmen.
                        global_errors[key] = global_errors[key] or errs[0]
                    elif key != "sample_conc":
                        # sample_conc wird berechnet (kein Eingabefeld) -> Fehler nicht anzeigen;
                        # die fehlenden Eingaben (Qubit/Verdünnung) melden sich selbst.
                        row["errors"][key] = errs[0]
        rows.append(row)

    if saving and not has_error and not usage_error:
        with transaction.atomic():
            for form, sample in to_save:
                step = form.save(commit=False)
                step.sample = sample
                step.save()
            station_run = _save_station_usages(
                ProcessStep.StepType.SEQUENCING_LOADING, _parse_date(step_date),
                Employee.objects.filter(pk=initials).first(), usages)
        messages.success(
            request, _("Sequenzierbeladung für %(count)s Probe(n) erfasst.") % {"count": len(to_save)})
        return HttpResponseRedirect(
            _batch_done_url("frontend:sequencing_batch_done", samples, station_run))
    if saving:
        messages.error(request, usage_error or _("Bitte die markierten Felder prüfen."))

    run_labels = sorted({run.run_id for run in runs.values() if run})
    context = {
        "page_title": _("Sequenzierbeladung – Sammelerfassung"),
        "active_section": "workflow",
        "rows": rows,
        "sample_pks": [sample.pk for sample in samples],
        "step_date": step_date,
        "initials": initials,
        "ffpe_bp": ffpe_bp,
        "ccfna_bp": ccfna_bp,
        "reads_total": reads_total,
        "run_label": ", ".join(run_labels) if run_labels else "—",
        "global_errors": global_errors,
        "employee_options": _employee_options(),
        "lot_options": _reagent_lot_options(),
        "usage_rows": _reagent_usage_rows(request.POST),
    }
    return render(request, "frontend/sequencing_batch.html", context)


def sequencing_batch_done(request):
    """Übersicht der gerade gemeinsam erfassten Sequenzierbeladungen (Proben via ?ids=)."""
    ids = [int(x) for x in request.GET.get("ids", "").split(",") if x.strip().isdigit()]
    steps = (
        ProcessStep.objects
        .filter(sample_id__in=ids, step_type=ProcessStep.StepType.SEQUENCING_LOADING)
        .select_related("sample", "sample__patient", "initials", "sequencingloading")
        .order_by("sample__entry_date", "sample__internal_id", "nucleic_acid_type")
    )
    rows, reads_total = [], 0
    for step in steps:
        d = step.detail
        if d and d.reads:
            reads_total += d.reads
        rows.append({
            "sample": step.sample,
            "measured_conc_qubit": d.measured_conc_qubit if d else None,
            "dilution_factor": d.dilution_factor if d else None,
            "sample_conc": d.sample_conc if d else None,
            "estimated_library_size_bp": d.estimated_library_size_bp if d else None,
            "molarity_nm": d.molarity_nm if d else None,
            "final_4nm": d.final_4nm if d else None,
            "library_ul": d.library_ul if d else None,
            "reads": d.reads if d else None,
            "date": step.step_date,
            "initials": step.initials,
        })
    context = {
        "page_title": _("Sequenzierbeladung – Übersicht"),
        "active_section": "workflow",
        "rows": rows,
        "reads_total": reads_total,
        "station_usages": _station_usages(request.GET.get("run")),
    }
    return render(request, "frontend/sequencing_batch_done.html", context)


def _paginate(request, queryset, per_page=20):
    """Standard-Pagination: liefert (page_obj, querystring ohne page, page_label)."""
    paginator = Paginator(queryset, per_page)
    page_obj = paginator.get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    page_label = _("Seite %(current)s von %(total)s") % {
        "current": page_obj.number, "total": paginator.num_pages}
    return page_obj, params.urlencode(), page_label


# Fenster (Tage), innerhalb dessen eine Charge als „läuft bald ab" gilt.
_EXPIRY_SOON_DAYS = 30


def _lot_expiry_status(expiry_date, today, soon):
    """Ablaufstatus einer Charge: '' (kein Datum) / valid / expiring / expired."""
    if not expiry_date:
        return ""
    if expiry_date < today:
        return "expired"
    if expiry_date <= soon:
        return "expiring"
    return "valid"


def inventory_overview(request):
    """Bestandsübersicht: Reagenzien, Geräte und Chargen mit Kennzahlen."""
    today = timezone.localdate()
    soon = today + timedelta(days=_EXPIRY_SOON_DAYS)
    context = {
        "page_title": _("Geräte & Reagenzien"),
        "active_section": "inventory",
        "reagent_count": Reagent.objects.count(),
        "device_count": Device.objects.count(),
        "lot_count": ReagentLot.objects.count(),
        "low_reagents": Reagent.objects.filter(current_stock__lt=F("minimum_stock")).count(),
        "expiring_lots": ReagentLot.objects.filter(expiry_date__lte=soon).count(),
    }
    return render(request, "frontend/inventory.html", context)


def reagent_list(request):
    """Reagenzienliste mit Suche, Mindestbestands-Filter und Bestandsstatus."""
    q = request.GET.get("q", "").strip()
    only_low = request.GET.get("low", "") == "1"

    reagents = Reagent.objects.all()
    if q:
        reagents = reagents.filter(
            Q(reagent_name__icontains=q)
            | Q(article_number__icontains=q)
            | Q(manufacturer__icontains=q)
        )
    if only_low:
        reagents = reagents.filter(current_stock__lt=F("minimum_stock"))
    reagents = reagents.order_by("reagent_name")

    page_obj, querystring, page_label = _paginate(request, reagents)
    context = {
        "page_title": _("Reagenzien"),
        "active_section": "inventory",
        "page_obj": page_obj,
        "querystring": querystring,
        "page_label": page_label,
        "q": q,
        "only_low": only_low,
        "has_filters": bool(q or only_low),
    }
    return render(request, "frontend/reagent_list.html", context)


def device_list(request):
    """Geräteliste mit Suche."""
    q = request.GET.get("q", "").strip()

    devices = Device.objects.all()
    if q:
        devices = devices.filter(
            Q(device_name__icontains=q)
            | Q(inventory_number__icontains=q)
            | Q(manufacturer__icontains=q)
            | Q(location__icontains=q)
        )
    devices = devices.order_by("device_name")

    page_obj, querystring, page_label = _paginate(request, devices)
    context = {
        "page_title": _("Geräte"),
        "active_section": "inventory",
        "page_obj": page_obj,
        "querystring": querystring,
        "page_label": page_label,
        "q": q,
        "has_filters": bool(q),
    }
    return render(request, "frontend/device_list.html", context)


def reagent_create(request):
    """Legt ein neues Reagenz an (Bestandsverwaltung)."""
    form = ReagentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        reagent = form.save()
        messages.success(request, _("Reagenz %(name)s wurde angelegt.") % {"name": reagent.reagent_name})
        return redirect("frontend:reagent_list")
    context = {
        "page_title": _("Neues Reagenz"),
        "active_section": "inventory",
        "form": form,
        "is_edit": False,
    }
    return render(request, "frontend/reagent_form.html", context)


def reagent_edit(request, pk):
    """Bearbeitet ein Reagenz; die Artikelnummer (PK) bleibt unveränderlich."""
    reagent = get_object_or_404(Reagent, pk=pk)
    form = ReagentForm(request.POST or None, instance=reagent)
    form.fields["article_number"].disabled = True
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Reagenz %(name)s wurde aktualisiert.") % {"name": reagent.reagent_name})
        return redirect("frontend:reagent_list")
    context = {
        "page_title": _("Reagenz bearbeiten"),
        "active_section": "inventory",
        "form": form,
        "is_edit": True,
        "reagent": reagent,
    }
    return render(request, "frontend/reagent_form.html", context)


def reagent_adjust_stock(request, pk):
    """Passt den Bestand eines Reagenzes per Zu-/Abgang an.

    Jede Anpassung schreibt zusätzlich eine `StockMovement`-Zeile; Bestands-
    fortschreibung und Bewegung entstehen **atomar** (`transaction.atomic`).
    """
    reagent = get_object_or_404(Reagent, pk=pk)
    form = StockAdjustForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        qty = form.cleaned_data["quantity"]
        direction = form.cleaned_data["direction"]
        if direction == "out" and qty > reagent.current_stock:
            form.add_error("quantity", _("Abgang übersteigt den aktuellen Bestand."))
        else:
            movement_type = (
                StockMovement.MovementType.IN if direction == "in"
                else StockMovement.MovementType.OUT
            )
            with transaction.atomic():
                reagent.current_stock += qty if direction == "in" else -qty
                reagent.save(update_fields=["current_stock"])
                StockMovement.objects.create(
                    reagent=reagent,
                    movement_type=movement_type,
                    quantity=qty,
                    note=form.cleaned_data["note"],
                    performed_by=form.cleaned_data["performed_by"],
                )
            messages.success(request, _("Bestand von %(name)s wurde angepasst.") % {"name": reagent.reagent_name})
            return redirect("frontend:reagent_list")
    context = {
        "page_title": _("Bestand anpassen"),
        "active_section": "inventory",
        "reagent": reagent,
        "form": form,
        "direction_options": [
            {"value": "in", "label": _("Zugang")},
            {"value": "out", "label": _("Abgang")},
        ],
        "employee_options": _employee_options(),
    }
    return render(request, "frontend/reagent_stock_form.html", context)


def reagent_movements(request, pk):
    """Read-only Bestands-Bewegungshistorie eines Reagenzes (neueste zuerst)."""
    reagent = get_object_or_404(Reagent, pk=pk)
    movements = (
        reagent.movements.select_related("performed_by")
        .order_by("-created_at", "-movement_id")
    )
    page_obj, querystring, page_label = _paginate(request, movements)
    context = {
        "page_title": _("Bestandsbewegungen"),
        "active_section": "inventory",
        "reagent": reagent,
        "page_obj": page_obj,
        "querystring": querystring,
        "page_label": page_label,
    }
    return render(request, "frontend/reagent_movement_list.html", context)


def reagent_delete(request, pk):
    """Löscht ein Reagenz nach Bestätigung; durch Chargen referenzierte sind geschützt."""
    reagent = get_object_or_404(Reagent, pk=pk)
    blocked = reagent.lots.exists()
    protected_message = _(
        "Reagenz %(name)s kann nicht gelöscht werden, da Chargen darauf verweisen."
    ) % {"name": reagent.reagent_name}

    if request.method == "POST":
        if not blocked:
            try:
                reagent.delete()
                messages.success(
                    request, _("Reagenz %(name)s wurde gelöscht.") % {"name": reagent.reagent_name})
                return redirect("frontend:reagent_list")
            except ProtectedError:
                pass
        messages.error(request, protected_message)
        return redirect("frontend:reagent_list")

    context = {
        "page_title": _("Reagenz löschen"),
        "active_section": "inventory",
        "heading": _("Reagenz löschen"),
        "object_name": reagent.reagent_name,
        "cancel_url": reverse("frontend:reagent_list"),
        "back_label": _("Reagenzien"),
        "action_url": reverse("frontend:reagent_delete", args=[reagent.pk]),
        "blocker_message": protected_message if blocked else "",
    }
    return render(request, "frontend/confirm_delete.html", context)


def device_create(request):
    """Legt ein neues Gerät an (Bestandsverwaltung)."""
    form = DeviceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        device = form.save()
        messages.success(request, _("Gerät %(name)s wurde angelegt.") % {"name": device.device_name})
        return redirect("frontend:device_list")
    context = {
        "page_title": _("Neues Gerät"),
        "active_section": "inventory",
        "form": form,
        "is_edit": False,
    }
    return render(request, "frontend/device_form.html", context)


def device_edit(request, pk):
    """Bearbeitet ein Gerät; die Inventarnummer (PK) bleibt unveränderlich."""
    device = get_object_or_404(Device, pk=pk)
    form = DeviceForm(request.POST or None, instance=device)
    form.fields["inventory_number"].disabled = True
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Gerät %(name)s wurde aktualisiert.") % {"name": device.device_name})
        return redirect("frontend:device_list")
    context = {
        "page_title": _("Gerät bearbeiten"),
        "active_section": "inventory",
        "form": form,
        "is_edit": True,
        "device": device,
    }
    return render(request, "frontend/device_form.html", context)


def device_delete(request, pk):
    """Löscht ein Gerät nach Bestätigung; durch Sequenzierläufe referenzierte sind geschützt."""
    device = get_object_or_404(Device, pk=pk)
    blocked = device.runs.exists()
    protected_message = _(
        "Gerät %(name)s kann nicht gelöscht werden, da es von Sequenzierläufen verwendet wird."
    ) % {"name": device.device_name}

    if request.method == "POST":
        if not blocked:
            try:
                device.delete()
                messages.success(
                    request, _("Gerät %(name)s wurde gelöscht.") % {"name": device.device_name})
                return redirect("frontend:device_list")
            except ProtectedError:
                pass
        messages.error(request, protected_message)
        return redirect("frontend:device_list")

    context = {
        "page_title": _("Gerät löschen"),
        "active_section": "inventory",
        "heading": _("Gerät löschen"),
        "object_name": device.device_name,
        "cancel_url": reverse("frontend:device_list"),
        "back_label": _("Geräte"),
        "action_url": reverse("frontend:device_delete", args=[device.pk]),
        "blocker_message": protected_message if blocked else "",
    }
    return render(request, "frontend/confirm_delete.html", context)


def reagent_lot_list(request):
    """Chargenliste (ReagentLot): Ablaufstatus und dokumentierter Verbrauch je Charge.

    Suche (Charge/Reagenz/Artikelnummer), Status-Filter (läuft bald ab/abgelaufen)
    und – via `?article=` aus der Reagenzienliste – Eingrenzung auf ein Reagenz.
    Verbrauch wird annotiert (Summe der `UsesReagent`-Mengen), um N+1 zu vermeiden.
    """
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    article = request.GET.get("article", "").strip()

    today = timezone.localdate()
    soon = today + timedelta(days=_EXPIRY_SOON_DAYS)

    lots = (
        ReagentLot.objects
        .select_related("article")
        .annotate(consumed_total=Sum("usages__quantity_used"))
    )
    if q:
        lots = lots.filter(
            Q(lot_id__icontains=q)
            | Q(article__article_number__icontains=q)
            | Q(article__reagent_name__icontains=q)
        )
    reagent = None
    if article:
        lots = lots.filter(article__article_number=article)
        reagent = Reagent.objects.filter(pk=article).first()
    if status == "expired":
        lots = lots.filter(expiry_date__lt=today)
    elif status == "expiring":
        lots = lots.filter(expiry_date__gte=today, expiry_date__lte=soon)
    lots = lots.order_by(F("expiry_date").asc(nulls_last=True), "lot_id")

    page_obj, querystring, page_label = _paginate(request, lots)
    lot_rows = [{
        "lot": lot,
        "expiry_status": _lot_expiry_status(lot.expiry_date, today, soon),
        "consumed": lot.consumed_total or 0,
    } for lot in page_obj]

    context = {
        "page_title": _("Chargen"),
        "active_section": "inventory",
        "page_obj": page_obj,
        "lot_rows": lot_rows,
        "querystring": querystring,
        "page_label": page_label,
        "q": q,
        "status": status,
        "article": article,
        "reagent": reagent,
        "status_options": [
            {"value": "", "label": _("Alle")},
            {"value": "expiring", "label": _("Läuft bald ab")},
            {"value": "expired", "label": _("Abgelaufen")},
        ],
        "has_filters": bool(q or status or article),
    }
    return render(request, "frontend/reagent_lot_list.html", context)


def _reagent_options():
    """Auswahloptionen aller Reagenzien für das Artikel-Feld der Charge."""
    reagents = Reagent.objects.order_by("reagent_name")
    return [{"value": "", "label": _("— bitte wählen —")}] + [
        {"value": r.pk, "label": f"{r.reagent_name} ({r.article_number})"} for r in reagents
    ]


def reagent_lot_create(request):
    """Legt eine neue Charge an (Bestandsverwaltung).

    `?article=` (aus der Chargenliste eines Reagenzes) wählt das Reagenz vor.
    """
    initial = {}
    article = request.GET.get("article")
    if article and Reagent.objects.filter(pk=article).exists():
        initial["article"] = article
    form = ReagentLotForm(request.POST or None, initial=initial or None)
    if request.method == "POST" and form.is_valid():
        lot = form.save()
        messages.success(request, _("Charge %(id)s wurde angelegt.") % {"id": lot.lot_id})
        return redirect("frontend:reagent_lot_list")
    context = {
        "page_title": _("Neue Charge"),
        "active_section": "inventory",
        "form": form,
        "is_edit": False,
        "reagent_options": _reagent_options(),
    }
    return render(request, "frontend/reagent_lot_form.html", context)


def reagent_lot_edit(request, pk):
    """Bearbeitet eine Charge; die Chargennummer (PK) bleibt unveränderlich."""
    lot = get_object_or_404(ReagentLot, pk=pk)
    form = ReagentLotForm(request.POST or None, instance=lot)
    form.fields["lot_id"].disabled = True
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Charge %(id)s wurde aktualisiert.") % {"id": lot.lot_id})
        return redirect("frontend:reagent_lot_list")
    context = {
        "page_title": _("Charge bearbeiten"),
        "active_section": "inventory",
        "form": form,
        "is_edit": True,
        "lot": lot,
        "reagent_options": _reagent_options(),
    }
    return render(request, "frontend/reagent_lot_form.html", context)


def reagent_lot_delete(request, pk):
    """Löscht eine Charge nach Bestätigung; bei dokumentiertem Verbrauch geschützt."""
    lot = get_object_or_404(ReagentLot, pk=pk)
    blocked = lot.usages.exists()
    protected_message = _(
        "Charge %(name)s kann nicht gelöscht werden, da Verbrauch dokumentiert ist."
    ) % {"name": lot.lot_id}

    if request.method == "POST":
        if not blocked:
            try:
                lot.delete()
                messages.success(
                    request, _("Charge %(name)s wurde gelöscht.") % {"name": lot.lot_id})
                return redirect("frontend:reagent_lot_list")
            except ProtectedError:
                pass
        messages.error(request, protected_message)
        return redirect("frontend:reagent_lot_list")

    context = {
        "page_title": _("Charge löschen"),
        "active_section": "inventory",
        "heading": _("Charge löschen"),
        "object_name": lot.lot_id,
        "cancel_url": reverse("frontend:reagent_lot_list"),
        "back_label": _("Chargen"),
        "action_url": reverse("frontend:reagent_lot_delete", args=[lot.pk]),
        "blocker_message": protected_message if blocked else "",
    }
    return render(request, "frontend/confirm_delete.html", context)


def user_area(request):
    """Nutzerbereich: eigenes Profil (angemeldeter Django-Benutzer) + Einstiege.

    Profil/Rollen stammen vom Django-`request.user`; Mitarbeiter sind das
    `Employee`-Modell. Für Dokumente/Kalender gibt es (noch) kein Modell.
    """
    user = request.user
    roles = []
    if user.is_authenticated:
        if user.is_superuser:
            roles.append(_("Administrator"))
        elif user.is_staff:
            roles.append(_("Mitarbeiter"))
        roles += list(user.groups.values_list("name", flat=True))
    context = {
        "page_title": _("Nutzerbereich"),
        "active_section": "user",
        "auth_user": user if user.is_authenticated else None,
        "roles": roles,
        "employee_count": Employee.objects.count(),
        "document_count": Document.objects.count(),
        "event_count": CalendarEvent.objects.count(),
    }
    return render(request, "frontend/user_area.html", context)


def employee_list(request):
    """Mitarbeiterliste mit Suche und Status-Filter (aktiv/inaktiv)."""
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")

    employees = Employee.objects.all()
    if q:
        employees = employees.filter(
            Q(initials__icontains=q)
            | Q(last_name__icontains=q)
            | Q(first_name__icontains=q)
            | Q(email__icontains=q)
        )
    if status == "active":
        employees = employees.filter(active=True)
    elif status == "inactive":
        employees = employees.filter(active=False)
    employees = employees.order_by("last_name", "first_name", "initials")

    page_obj, querystring, page_label = _paginate(request, employees)
    context = {
        "page_title": _("Mitarbeiter"),
        "active_section": "user",
        "page_obj": page_obj,
        "querystring": querystring,
        "page_label": page_label,
        "q": q,
        "status": status,
        "status_options": [
            {"value": "", "label": _("Alle")},
            {"value": "active", "label": _("Aktiv")},
            {"value": "inactive", "label": _("Inaktiv")},
        ],
        "has_filters": bool(q or status),
    }
    return render(request, "frontend/employee_list.html", context)


def employee_detail(request, pk):
    """Mitarbeiter-Detail: Stammdaten + erfasste Arbeitsschritte (echte Aktivität)."""
    employee = get_object_or_404(Employee, pk=pk)
    base = ProcessStep.objects.filter(initials=employee)
    recent = base.select_related("sample").order_by("-step_date", "-pk")[:8]
    steps = [{
        "sample": s.sample,
        "type_label": s.get_step_type_display(),
        "date": s.step_date,
    } for s in recent]
    context = {
        "page_title": _("Mitarbeiter %(initials)s") % {"initials": employee.initials},
        "active_section": "user",
        "employee": employee,
        "step_count": base.count(),
        "steps": steps,
    }
    return render(request, "frontend/employee_detail.html", context)


def employee_create(request):
    """Legt einen neuen Mitarbeiter an (Nutzerbereich)."""
    form = EmployeeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        employee = form.save()
        messages.success(
            request, _("Mitarbeiter %(initials)s wurde angelegt.") % {"initials": employee.initials})
        return redirect("frontend:employee_detail", pk=employee.pk)
    context = {
        "page_title": _("Neuer Mitarbeiter"),
        "active_section": "user",
        "form": form,
        "is_edit": False,
    }
    return render(request, "frontend/employee_form.html", context)


def employee_edit(request, pk):
    """Bearbeitet einen Mitarbeiter; das Kürzel (PK) bleibt unveränderlich.

    Über das `active`-Feld erfolgt die (De-)Aktivierung; gelöscht wird nicht
    (Mitarbeiter sind u. a. durch Prozessschritte geschützt).
    """
    employee = get_object_or_404(Employee, pk=pk)
    form = EmployeeForm(request.POST or None, instance=employee)
    form.fields["initials"].disabled = True
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(
            request, _("Mitarbeiter %(initials)s wurde aktualisiert.") % {"initials": employee.initials})
        return redirect("frontend:employee_detail", pk=employee.pk)
    context = {
        "page_title": _("Mitarbeiter bearbeiten"),
        "active_section": "user",
        "form": form,
        "is_edit": True,
        "employee": employee,
    }
    return render(request, "frontend/employee_form.html", context)


def document_list(request):
    """Dokumentenliste im Nutzerbereich: freigegebene Dokumente (read-only).

    Suche (Titel/Beschreibung) und Kategorie-Filter. Pflege/Upload erfolgt im
    Admin; hier wird nur gelistet und auf die Datei verlinkt. Neueste zuerst.
    """
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "")

    documents = Document.objects.select_related("uploaded_by")
    if q:
        documents = documents.filter(
            Q(title__icontains=q) | Q(description__icontains=q)
        )
    if category:
        documents = documents.filter(category=category)
    documents = documents.order_by("-uploaded_at", "-document_id")

    page_obj, querystring, page_label = _paginate(request, documents)
    context = {
        "page_title": _("Dokumente"),
        "active_section": "user",
        "page_obj": page_obj,
        "querystring": querystring,
        "page_label": page_label,
        "q": q,
        "category": category,
        "category_options": [{"value": "", "label": _("Alle")}]
        + [{"value": code, "label": label} for code, label in Document.Category.choices],
        "has_filters": bool(q or category),
    }
    return render(request, "frontend/document_list.html", context)


def document_create(request):
    """Dokument im Frontend hochladen (sonst nur über den Admin).

    Mehrteiliges Formular (Datei-Upload); `uploaded_by` (Mitarbeiter) optional.
    """
    form = DocumentForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        doc = form.save()
        messages.success(request, _("Dokument %(title)s wurde hochgeladen.") % {"title": doc.title})
        return redirect("frontend:document_list")
    context = {
        "page_title": _("Dokument hochladen"),
        "active_section": "user",
        "form": form,
        "category_options": [
            {"value": code, "label": label} for code, label in Document.Category.choices
        ],
        "employee_options": _employee_options(),
    }
    return render(request, "frontend/document_form.html", context)


def calendar_list(request):
    """Kalender im Nutzerbereich: Termine als Liste (read-only).

    Standardmäßig die kommenden Termine (ab heute, nächste zuerst); per
    Zeitraum-Filter auch vergangene oder alle. Suche (Titel/Beschreibung/Ort)
    und Kategorie-Filter. Pflege erfolgt im Admin.
    """
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "")
    scope = request.GET.get("scope", "upcoming")
    if scope not in ("upcoming", "past", "all"):
        scope = "upcoming"

    events = CalendarEvent.objects.select_related("responsible")
    if q:
        events = events.filter(
            Q(title__icontains=q)
            | Q(description__icontains=q)
            | Q(location__icontains=q)
        )
    if category:
        events = events.filter(category=category)

    # Tagesgrenze (heute 00:00) als Datetime-Vergleich – robust ohne CONVERT_TZ
    # (Termine, die heute beginnen, zählen als „kommend").
    today_start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if scope == "past":
        events = events.filter(start__lt=today_start).order_by("-start")
    elif scope == "all":
        events = events.order_by("start")
    else:  # upcoming (Standard)
        events = events.filter(start__gte=today_start).order_by("start")

    page_obj, querystring, page_label = _paginate(request, events)
    context = {
        "page_title": _("Kalender"),
        "active_section": "user",
        "page_obj": page_obj,
        "querystring": querystring,
        "page_label": page_label,
        "q": q,
        "category": category,
        "scope": scope,
        "category_options": [{"value": "", "label": _("Alle")}]
        + [{"value": code, "label": label} for code, label in CalendarEvent.Category.choices],
        "scope_options": [
            {"value": "upcoming", "label": _("Kommende")},
            {"value": "past", "label": _("Vergangene")},
            {"value": "all", "label": _("Alle")},
        ],
        "has_filters": bool(q or category or scope != "upcoming"),
    }
    return render(request, "frontend/calendar_list.html", context)


def calendar_month(request):
    """Kalender als Monatsraster (reine CSS-Tabelle, kein JavaScript).

    Monat über GET (?year=&month=) wählbar; Vor/Zurück per Server-Roundtrip.
    Termine erscheinen an ihrem Starttag. Ergänzt die Listenansicht.
    """
    today = timezone.localdate()
    try:
        year = int(request.GET.get("year", today.year))
        month = int(request.GET.get("month", today.month))
    except (TypeError, ValueError):
        year, month = today.year, today.month
    if not (1 <= month <= 12):
        year, month = today.year, today.month

    # Volle Wochen (Montag–Sonntag) inkl. Rand-Tage der Nachbarmonate.
    weeks_dates = _calendar.Calendar(firstweekday=0).monthdatescalendar(year, month)
    grid_start, grid_end = weeks_dates[0][0], weeks_dates[-1][-1]

    # Termine im Rasterbereich; Datetime-Grenzen (kein CONVERT_TZ nötig).
    start_dt = timezone.make_aware(datetime.combine(grid_start, time.min))
    end_dt = timezone.make_aware(datetime.combine(grid_end + timedelta(days=1), time.min))
    events = (
        CalendarEvent.objects
        .select_related("responsible")
        .filter(start__gte=start_dt, start__lt=end_dt)
        .order_by("start")
    )
    by_day = {}
    for event in events:
        by_day.setdefault(timezone.localdate(event.start), []).append(event)

    weeks = [
        [{
            "date": d,
            "in_month": d.month == month,
            "is_today": d == today,
            "events": by_day.get(d, []),
        } for d in week]
        for week in weeks_dates
    ]

    prev_year, prev_month = (year - 1, 12) if month == 1 else (year, month - 1)
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)

    context = {
        "page_title": _("Kalender"),
        "active_section": "user",
        "weeks": weeks,
        "month_date": date(year, month, 1),
        "prev_params": f"year={prev_year}&month={prev_month}",
        "next_params": f"year={next_year}&month={next_month}",
    }
    return render(request, "frontend/calendar_month.html", context)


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
        "gender_options": blank + [{"value": code, "label": label} for code, label in Patient.Gender.choices],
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
            {"value": "FFPE", "label": _("FFPE-Gewebe")},
            {"value": "LB", "label": _("Liquid Biopsy")},
            {"value": "FRESH", "label": _("Frischgewebe")},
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
