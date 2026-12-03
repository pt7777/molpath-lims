"""
Django-Models fuer das Molekularpathologie-LIMS.

Abgeleitet aus SQL_2_revised_v2.sql. Abgedeckt ist die Workflow-Kerndomaene
(Probe -> Prozessschritte -> Reagenzienverbrauch) inkl. der direkt benoetigten
Stammdaten sowie der Nutzerbereich-Module Dokumente und Kalender. Weitere
periphere Module (Rollen/Rechte, Wartung, Ringversuche/Kontrollen, Telefon,
Panel-Attribute) folgen demselben Muster und sind hier bewusst ausgespart, um
den Fokus auf das Geforderte zu halten.

Mapping SQL -> ORM (bewusste Abweichungen):
* PROCESSSTEP nutzt im ORM einen Surrogat-Schluessel (id) statt des zusammen-
  gesetzten Schluessels (sample, step_type, nucleic_acid_type) -- Django
  unterstuetzt keine Fremdschluessel auf zusammengesetzte Primaerschluessel.
  Der fachliche Schluessel bleibt als UniqueConstraint erhalten.
* Die Subtypen erben per Multi-Table-Inheritance von ProcessStep (konkrete
  Basisklasse). ProcessStep ist damit echte Tabelle und FK-Ziel fuer den
  Reagenzienverbrauch -- genau das, was eine Python-abstrakte Basis nicht
  leisten koennte.
* Der Diskriminator step_type wird in save() jedes Subtyps automatisch gesetzt;
  die Subtyp-CHECKs der DDL werden so zu Anwendungsinvarianten.

Zielversion: Django >= 5.1 (CheckConstraint(condition=...)), MySQL 8.0.16+.
"""

from django.core.exceptions import ObjectDoesNotExist
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Prefetch, Q, Sum
from django.utils.translation import gettext_lazy as _


# =====================================================================
#  Stammdaten
# =====================================================================

class Patient(models.Model):
    class Gender(models.TextChoices):
        MALE = "male", _("männlich")
        FEMALE = "female", _("weiblich")
        DIVERSE = "diverse", _("divers")

    patient_id = models.CharField(max_length=30, primary_key=True)
    last_name = models.CharField(max_length=100)
    first_name = models.CharField(max_length=100)
    birth_date = models.DateField()
    gender = models.CharField(max_length=10, choices=Gender.choices, blank=True)

    class Meta:
        db_table = "PATIENT"
        verbose_name = "Patient"
        verbose_name_plural = "Patienten"

    def __str__(self):
        return f"{self.last_name}, {self.first_name}"


class Diagnosis(models.Model):
    diagnosis_id = models.AutoField(primary_key=True)
    diagnosis_name = models.CharField(max_length=150, unique=True)
    icd_10_code = models.CharField(max_length=30, blank=True)
    icd_o_code = models.CharField(max_length=30, blank=True)

    class Meta:
        db_table = "DIAGNOSIS"
        verbose_name = "Diagnose"
        verbose_name_plural = "Diagnosen"

    def __str__(self):
        return self.diagnosis_name


class Device(models.Model):
    inventory_number = models.CharField(max_length=30, primary_key=True)
    device_name = models.CharField(max_length=150)
    manufacturer = models.CharField(max_length=100, blank=True)
    location = models.CharField(max_length=100, blank=True)
    purchase_date = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "DEVICE"
        verbose_name = "Gerät"
        verbose_name_plural = "Geräte"

    def __str__(self):
        return f"{self.device_name} ({self.inventory_number})"


class Employee(models.Model):
    initials = models.CharField(max_length=10, primary_key=True)
    last_name = models.CharField(max_length=100)
    first_name = models.CharField(max_length=100)
    email = models.EmailField(max_length=100, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        db_table = "EMPLOYEE"
        verbose_name = "Mitarbeiter"
        verbose_name_plural = "Mitarbeiter"

    def __str__(self):
        return self.initials


class Method(models.Model):
    method_id = models.AutoField(primary_key=True)
    method_name = models.CharField(max_length=100, unique=True)
    method_type = models.CharField(max_length=100)
    description = models.CharField(max_length=255, blank=True)
    sequencing_platform = models.CharField(max_length=100, blank=True)
    pcr_type = models.CharField(max_length=100, blank=True)

    class Meta:
        db_table = "METHOD"
        verbose_name = "Methode"
        verbose_name_plural = "Methoden"

    def __str__(self):
        return self.method_name


class Panel(models.Model):
    panel_id = models.AutoField(primary_key=True)
    panel_name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "PANEL"
        verbose_name = "Panel"
        verbose_name_plural = "Panels"

    def __str__(self):
        return self.panel_name


class Reagent(models.Model):
    article_number = models.CharField(max_length=30, primary_key=True)
    reagent_name = models.CharField(max_length=150)
    manufacturer = models.CharField(max_length=150, blank=True)
    unit = models.CharField(max_length=30)               # Basiseinheit (ul, ng, Stk ...)
    current_stock = models.IntegerField()
    minimum_stock = models.IntegerField()

    class Meta:
        db_table = "REAGENT"
        verbose_name = "Reagenz"
        verbose_name_plural = "Reagenzien"

    def __str__(self):
        return f"{self.reagent_name} ({self.article_number})"

    @property
    def below_minimum(self):
        return self.current_stock < self.minimum_stock


class ReagentLot(models.Model):
    lot_id = models.CharField(max_length=30, primary_key=True)
    article = models.ForeignKey(
        Reagent, on_delete=models.PROTECT, related_name="lots",
        db_column="article_number",
    )
    expiry_date = models.DateField(null=True, blank=True)
    received_date = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "REAGENT_LOT"
        verbose_name = "Reagenzcharge"
        verbose_name_plural = "Reagenzchargen"

    def __str__(self):
        return f"{self.article_id} / {self.lot_id}"

    def consumed(self):
        """Gesamter dokumentierter Verbrauch dieser Charge (Verbrauchstracking)."""
        return self.usages.aggregate(total=Sum("quantity_used"))["total"] or 0


class SequencingRun(models.Model):
    run_id = models.CharField(max_length=30, primary_key=True)
    run_date = models.DateField()
    device = models.ForeignKey(
        Device, on_delete=models.PROTECT, related_name="runs",
        db_column="inventory_number",
    )

    class Meta:
        db_table = "SEQUENCINGRUN"
        verbose_name = "Sequenzierlauf"
        verbose_name_plural = "Sequenzierläufe"

    def __str__(self):
        return self.run_id


# =====================================================================
#  Manager / QuerySets  (vor den Models definiert, da via as_manager()
#  in den Model-Bodies referenziert; Model-Referenzen sind lazy)
# =====================================================================

class ProcessStepQuerySet(models.QuerySet):
    """Optimierte Ladepfade ab Schrittebene."""

    def with_actor(self):
        return self.select_related("initials")

    def with_subtypes(self):
        # Reverse-OneToOne der MTI-Kinder -> ein Query mit LEFT JOINs.
        return self.select_related(
            "sectioning", "isolation", "libraryprep", "sequencingloading",
        )

    def with_reagents(self):
        # Schritt -> Verbrauch -> Charge -> Artikel
        return self.prefetch_related(
            Prefetch(
                "reagent_usages",
                queryset=UsesReagent.objects.select_related("lot__article"),
            )
        )

    def full(self):
        return self.with_actor().with_subtypes().with_reagents()


class SampleQuerySet(models.QuerySet):
    def with_clinical(self):
        return self.select_related("patient", "diagnosis")

    def with_workflow(self):
        """Probe -> Schritte (prefetch) -> Subtyp (join) -> Reagenzienchargen."""
        steps = (
            ProcessStep.objects
            .with_actor()
            .with_subtypes()
            .with_reagents()
            .order_by("step_date", "step_type")
        )
        return self.with_clinical().prefetch_related(
            Prefetch("process_steps", queryset=steps)
        )


# =====================================================================
#  Probe
# =====================================================================

class Sample(models.Model):
    class Material(models.TextChoices):
        FFPE = "FFPE", _("FFPE-Gewebe")
        LIQUID_BIOPSY = "LB", _("Liquid Biopsy")
        FRESH = "FRESH", _("Frischgewebe")

    sample_id = models.AutoField(primary_key=True)
    hist_sample_id = models.CharField(max_length=30)
    internal_id = models.CharField(max_length=30, unique=True)
    entry_date = models.DateField()
    material_type = models.CharField(max_length=20, choices=Material.choices)
    is_repeat = models.BooleanField(default=False)              # Wiederholer (wdh)
    block = models.CharField(max_length=10, blank=True)
    tumor_content = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,  # LB: kein Tumoranteil
    )
    remark = models.CharField(max_length=255, blank=True)
    patient = models.ForeignKey(
        Patient, on_delete=models.PROTECT, related_name="samples",
        db_column="patient_id",
    )
    diagnosis = models.ForeignKey(
        Diagnosis, on_delete=models.PROTECT, related_name="samples",
        db_column="diagnosis_id",
    )
    panels = models.ManyToManyField(Panel, through="SamplePanel", related_name="samples")
    methods = models.ManyToManyField(Method, through="SampleMethod", related_name="samples")

    objects = SampleQuerySet.as_manager()

    class Meta:
        db_table = "SAMPLE"
        verbose_name = "Probe"
        verbose_name_plural = "Proben"
        constraints = [
            models.CheckConstraint(
                name="chk_sample_tumor_content",
                condition=Q(material_type="LB") | Q(tumor_content__isnull=False),
            ),
        ]

    def __str__(self):
        return self.internal_id

    @property
    def is_liquid_biopsy(self):
        return self.material_type == self.Material.LIQUID_BIOPSY

    def total_reads(self):
        """Abgeleitete 'Summe Reads' ueber alle Sequencing-Loading-Zeilen der Probe."""
        return (
            SequencingLoading.objects
            .filter(sample=self)
            .aggregate(total=Sum("reads"))["total"] or 0
        )


# =====================================================================
#  Prozessschritte – konkrete Basisklasse + Subtypen (Multi-Table-Inheritance)
# =====================================================================

class ProcessStep(models.Model):
    """
    Konkreter Supertyp aller Prozessschritte.

    Konkret (nicht abstract), weil:
      * UsesReagent per FK auf einen generischen Schritt zeigen muss,
      * man 'alle Schritte einer Probe' typunabhaengig abfragen will.
    Eine Zeile entsteht erst beim Durchfuehren des Schritts.
    """

    class StepType(models.TextChoices):
        SECTIONING = "SECTIONING", _("Schnitte")
        ISOLATION = "ISOLATION", _("Isolierung")
        LIBRARY_PREP = "LIBRARY_PREP", _("Bibliotheksvorbereitung")
        SEQUENCING_LOADING = "SEQUENCING_LOADING", _("Sequenzierbeladung")

    class NucleicAcid(models.TextChoices):
        DNA = "DNA", _("DNA")
        RNA = "RNA", _("RNA")
        NONE = "NONE", _("keine (probenweit)")

    _SUBTYPE_ACCESSOR = {
        StepType.SECTIONING: "sectioning",
        StepType.ISOLATION: "isolation",
        StepType.LIBRARY_PREP: "libraryprep",
        StepType.SEQUENCING_LOADING: "sequencingloading",
    }

    sample = models.ForeignKey(
        Sample, on_delete=models.CASCADE, related_name="process_steps",
        db_column="sample_id",
    )
    step_type = models.CharField(max_length=30, choices=StepType.choices)
    nucleic_acid_type = models.CharField(max_length=10, choices=NucleicAcid.choices)
    step_date = models.DateField()
    initials = models.ForeignKey(
        Employee, on_delete=models.PROTECT, related_name="process_steps",
        db_column="initials",
    )
    remark = models.CharField(max_length=255, blank=True)

    objects = ProcessStepQuerySet.as_manager()

    class Meta:
        db_table = "PROCESSSTEP"
        verbose_name = "Prozessschritt"
        verbose_name_plural = "Prozessschritte"
        constraints = [
            models.UniqueConstraint(
                fields=["sample", "step_type", "nucleic_acid_type"],
                name="uq_processstep_business_key",
            ),
            models.CheckConstraint(
                name="chk_processstep_nat",
                condition=Q(nucleic_acid_type__in=["DNA", "RNA", "NONE"]),
            ),
        ]

    def __str__(self):
        return f"#{self.sample_id} · {self.get_step_type_display()} · {self.nucleic_acid_type}"

    @property
    def detail(self):
        """Liefert die konkrete Subtyp-Instanz (oder None)."""
        accessor = self._SUBTYPE_ACCESSOR.get(self.step_type)
        if not accessor:
            return None
        try:
            return getattr(self, accessor)
        except ObjectDoesNotExist:
            return None


class Sectioning(ProcessStep):
    """Schritt 2: Schnitte (probenweit)."""
    section_count = models.PositiveIntegerField()

    class Meta:
        db_table = "SECTIONING"
        verbose_name = "Schnitt"
        verbose_name_plural = "Schnitte"

    def save(self, *args, **kwargs):
        self.step_type = ProcessStep.StepType.SECTIONING
        self.nucleic_acid_type = ProcessStep.NucleicAcid.NONE
        super().save(*args, **kwargs)


class Isolation(ProcessStep):
    """Schritt 3: DNA-/RNA-Isolierung."""
    concentration = models.DecimalField(max_digits=8, decimal_places=2)   # ng/ul
    negative_control_ltb = models.BooleanField()                          # LTB ok?

    class Meta:
        db_table = "ISOLATION"
        verbose_name = "Isolierung"
        verbose_name_plural = "Isolierungen"

    def save(self, *args, **kwargs):
        self.step_type = ProcessStep.StepType.ISOLATION
        super().save(*args, **kwargs)


class LibraryPrep(ProcessStep):
    """Schritt 4: Library Preparation (je Nukleinsaeure)."""

    class LibraryMode(models.TextChoices):
        MULTIMODAL = "MULTIMODAL", _("NGS Multimodal")
        TARGETED_DNA = "TARGETED_DNA", _("Targeted DNA")

    run = models.ForeignKey(
        SequencingRun, on_delete=models.PROTECT, related_name="library_preps",
        db_column="run_id",
    )
    # Panel (Bibliotheksdaten); nullable, da Altbestand ohne Panel-Zuordnung.
    panel = models.ForeignKey(
        Panel, on_delete=models.PROTECT, related_name="library_preps",
        null=True, blank=True, db_column="panel_id",
    )
    # Modus der Bibliotheksdaten: NGS Multimodal (DNA+RNA) vs. Targeted DNA (nur DNA).
    library_mode = models.CharField(max_length=20, choices=LibraryMode.choices, blank=True)
    index_i7 = models.CharField(max_length=20)            # z.B. BC N7 / BC N70#
    index_i5 = models.CharField(max_length=20)            # z.B. BC S5 / BC S502
    conc_quantus = models.DecimalField(max_digits=8, decimal_places=2)
    conc_tapestation = models.DecimalField(max_digits=8, decimal_places=2)
    fragment_length_bp = models.PositiveIntegerField()
    # Volumen/Input entstehen erst im Input-Rechner (Bereich 2) -> nullable, blank=False
    # belaesst sie im Einzelformular (LibraryPrepForm) weiterhin als Pflichtfelder.
    dna_volume_ul = models.DecimalField(max_digits=8, decimal_places=2, null=True)
    h2o_volume_ul = models.DecimalField(max_digits=8, decimal_places=2, null=True)
    input_ng = models.DecimalField(max_digits=8, decimal_places=2, null=True)
    upcr_spec = models.CharField(max_length=50, blank=True)
    # Lauf-Spezifikation je NAT (Multimodal: DNA-/RNA-Spez.); UPCR nutzt upcr_spec.
    run_spec = models.CharField(max_length=100, blank=True)
    gender_check_date = models.DateField(null=True, blank=True)
    gender_check_initials = models.ForeignKey(
        Employee, on_delete=models.PROTECT, null=True, blank=True,
        related_name="gender_checks", db_column="gender_check_initials",
    )
    block_remark = models.CharField(max_length=255, blank=True)
    dilution_remark = models.CharField(max_length=255, blank=True)
    comment = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "LIBRARY_PREP"
        verbose_name = "Bibliotheksvorbereitung"
        verbose_name_plural = "Bibliotheksvorbereitungen"

    def save(self, *args, **kwargs):
        self.step_type = ProcessStep.StepType.LIBRARY_PREP
        super().save(*args, **kwargs)


class SequencingLoading(ProcessStep):
    """Schritt 5: Beladung Sequenziergeraet (je Nukleinsaeure)."""
    measured_conc_qubit = models.DecimalField(max_digits=8, decimal_places=2)
    dilution_factor = models.DecimalField(max_digits=8, decimal_places=2)
    sample_conc = models.DecimalField(max_digits=8, decimal_places=2)
    estimated_library_size_bp = models.PositiveIntegerField()
    molarity_nm = models.DecimalField(max_digits=8, decimal_places=2)
    final_4nm = models.DecimalField(max_digits=8, decimal_places=2)
    library_ul = models.DecimalField(max_digits=8, decimal_places=2)
    reads = models.PositiveBigIntegerField()
    ffpe_bp = models.PositiveIntegerField(null=True, blank=True)
    ccfna_bp = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        db_table = "SEQUENCING_LOADING"
        verbose_name = "Sequenzierbeladung"
        verbose_name_plural = "Sequenzierbeladungen"

    def save(self, *args, **kwargs):
        self.step_type = ProcessStep.StepType.SEQUENCING_LOADING
        super().save(*args, **kwargs)


# =====================================================================
#  Reagenzienverbrauch (auf Chargenebene, mit Menge)
# =====================================================================

class UsesReagent(models.Model):
    process_step = models.ForeignKey(
        ProcessStep, on_delete=models.CASCADE, related_name="reagent_usages",
    )
    lot = models.ForeignKey(
        ReagentLot, on_delete=models.PROTECT, related_name="usages",
        db_column="lot_id",
    )
    quantity_used = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(0)],
    )
    unit = models.CharField(max_length=30)               # i.d.R. = Reagent.unit

    class Meta:
        db_table = "USES_REAGENT"
        verbose_name = "Reagenzienverbrauch"
        verbose_name_plural = "Reagenzienverbräuche"
        constraints = [
            models.UniqueConstraint(
                fields=["process_step", "lot"], name="uq_uses_reagent",
            ),
        ]

    def __str__(self):
        return f"{self.lot_id}: {self.quantity_used} {self.unit}"


# =====================================================================
#  Stationsweiter Reagenzienverbrauch (je Stationslauf, alle Proben gemeinsam)
# =====================================================================

class StationRun(models.Model):
    """Ein Stationslauf der Sammelerfassung.

    Hält den Materialverbrauch **einer Workflowstation für alle gemeinsam
    verarbeiteten Proben** fest (nicht je Probe — dafür gibt es `UsesReagent`).
    Beispiel: „Station Bibliotheksvorbereitung, Lauf vom 23.06.2026" verbrauchte
    Charge X: 5 µl, Charge Y: 2 Stk. Entsteht nur, wenn mindestens eine
    Verbrauchszeile erfasst wird.
    """
    station_run_id = models.AutoField(primary_key=True)
    # Welche Station (Diskriminator = ProcessStep.StepType, gleiche Werte).
    step_type = models.CharField(max_length=30, choices=ProcessStep.StepType.choices)
    run_date = models.DateField()
    initials = models.ForeignKey(
        Employee, on_delete=models.PROTECT, related_name="station_runs",
        db_column="initials",
    )

    class Meta:
        db_table = "STATION_RUN"
        verbose_name = "Stationslauf"
        verbose_name_plural = "Stationsläufe"

    def __str__(self):
        return f"{self.get_step_type_display()} · {self.run_date}"


class StationReagentUsage(models.Model):
    """Eine Verbrauchszeile eines Stationslaufs (Charge + Menge)."""
    run = models.ForeignKey(
        StationRun, on_delete=models.CASCADE, related_name="reagent_usages",
    )
    lot = models.ForeignKey(
        ReagentLot, on_delete=models.PROTECT, related_name="station_usages",
        db_column="lot_id",
    )
    quantity_used = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(0)],
    )
    unit = models.CharField(max_length=30)               # i.d.R. = Reagent.unit

    class Meta:
        db_table = "STATION_REAGENT_USAGE"
        verbose_name = "Stations-Reagenzienverbrauch"
        verbose_name_plural = "Stations-Reagenzienverbräuche"
        constraints = [
            models.UniqueConstraint(
                fields=["run", "lot"], name="uq_station_reagent_usage",
            ),
        ]

    def __str__(self):
        return f"{self.lot_id}: {self.quantity_used} {self.unit}"


# =====================================================================
#  M:N-Durchgangstabellen
# =====================================================================

class SamplePanel(models.Model):
    sample = models.ForeignKey(Sample, on_delete=models.CASCADE, db_column="sample_id")
    panel = models.ForeignKey(Panel, on_delete=models.PROTECT, db_column="panel_id")

    class Meta:
        db_table = "SAMPLE_PANEL"
        verbose_name = "Probe-Panel"
        verbose_name_plural = "Probe-Panels"
        constraints = [
            models.UniqueConstraint(fields=["sample", "panel"], name="uq_sample_panel"),
        ]


class SampleMethod(models.Model):
    sample = models.ForeignKey(Sample, on_delete=models.CASCADE, db_column="sample_id")
    method = models.ForeignKey(Method, on_delete=models.PROTECT, db_column="method_id")

    class Meta:
        db_table = "SAMPLE_METHOD"
        verbose_name = "Probe-Methode"
        verbose_name_plural = "Probe-Methoden"
        constraints = [
            models.UniqueConstraint(fields=["sample", "method"], name="uq_sample_method"),
        ]


# =====================================================================
#  Nutzerbereich: Dokumente & Kalender
# =====================================================================

class Document(models.Model):
    """Freigegebenes Dokument (SOP, Protokoll, Formular, Handbuch) fuer das
    Laborpersonal.

    Upload/Pflege erfolgt im Admin (CRUD-Backoffice); die Laboroberflaeche
    listet die Dokumente und verlinkt die Dateien nur (read-only). Die Datei
    selbst landet unter MEDIA_ROOT/documents/.
    """

    class Category(models.TextChoices):
        SOP = "SOP", _("SOP / Arbeitsanweisung")
        PROTOCOL = "PROTOCOL", _("Protokoll")
        FORM = "FORM", _("Formular")
        MANUAL = "MANUAL", _("Handbuch")
        OTHER = "OTHER", _("Sonstiges")

    document_id = models.AutoField(primary_key=True)
    title = models.CharField(max_length=200)
    category = models.CharField(
        max_length=20, choices=Category.choices, default=Category.OTHER,
    )
    description = models.CharField(max_length=255, blank=True)
    file = models.FileField(upload_to="documents/")
    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.ForeignKey(
        Employee, on_delete=models.PROTECT, null=True, blank=True,
        related_name="documents", db_column="uploaded_by",
    )

    class Meta:
        db_table = "DOCUMENT"
        verbose_name = "Dokument"
        verbose_name_plural = "Dokumente"

    def __str__(self):
        return self.title


class CalendarEvent(models.Model):
    """Termin/Ereignis im Laborkalender (Wartung, Schulung, Frist, Besprechung).

    Pflege im Admin; die Laboroberflaeche zeigt die Termine (read-only). Ein
    Termin kann ganztaegig sein (`all_day`) oder einen Zeitraum (`start`/`end`)
    abbilden; `end` ist optional, muss aber -- falls gesetzt -- hinter `start`
    liegen (CheckConstraint).
    """

    class Category(models.TextChoices):
        MAINTENANCE = "MAINTENANCE", _("Wartung")
        TRAINING = "TRAINING", _("Schulung")
        DEADLINE = "DEADLINE", _("Frist")
        MEETING = "MEETING", _("Besprechung")
        OTHER = "OTHER", _("Sonstiges")

    event_id = models.AutoField(primary_key=True)
    title = models.CharField(max_length=200)
    category = models.CharField(
        max_length=20, choices=Category.choices, default=Category.OTHER,
    )
    description = models.CharField(max_length=255, blank=True)
    location = models.CharField(max_length=100, blank=True)
    start = models.DateTimeField()
    end = models.DateTimeField(null=True, blank=True)
    all_day = models.BooleanField(default=False)
    responsible = models.ForeignKey(
        Employee, on_delete=models.PROTECT, null=True, blank=True,
        related_name="calendar_events", db_column="responsible",
    )

    class Meta:
        db_table = "CALENDAR_EVENT"
        verbose_name = "Termin"
        verbose_name_plural = "Termine"
        constraints = [
            models.CheckConstraint(
                name="chk_calendarevent_end_after_start",
                condition=Q(end__isnull=True) | Q(end__gte=F("start")),
            ),
        ]

    def __str__(self):
        return self.title


# =====================================================================
#  Bestand: Bewegungshistorie
# =====================================================================

class StockMovement(models.Model):
    """Einzelne Bestandsbewegung eines Reagenzes (Zu- oder Abgang).

    Ersetzt die bloße Mutation von `Reagent.current_stock` durch eine
    nachvollziehbare Historie: jede Anpassung legt zusaetzlich eine Zeile hier
    an. `quantity` ist immer positiv; die Richtung steckt in `movement_type`,
    die bestandswirksame (vorzeichenbehaftete) Menge liefert `signed_quantity`.
    Pflege im Frontend (Bestand anpassen); im Admin als Log einsehbar.
    """

    class MovementType(models.TextChoices):
        IN = "IN", _("Zugang")
        OUT = "OUT", _("Abgang")

    movement_id = models.AutoField(primary_key=True)
    reagent = models.ForeignKey(
        Reagent, on_delete=models.PROTECT, related_name="movements",
        db_column="article_number",
    )
    movement_type = models.CharField(max_length=3, choices=MovementType.choices)
    quantity = models.IntegerField(validators=[MinValueValidator(1)])
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    performed_by = models.ForeignKey(
        Employee, on_delete=models.PROTECT, null=True, blank=True,
        related_name="stock_movements", db_column="performed_by",
    )

    class Meta:
        db_table = "STOCK_MOVEMENT"
        verbose_name = "Bestandsbewegung"
        verbose_name_plural = "Bestandsbewegungen"
        constraints = [
            models.CheckConstraint(
                name="chk_stockmovement_quantity_positive",
                condition=Q(quantity__gt=0),
            ),
        ]

    def __str__(self):
        sign = "+" if self.movement_type == self.MovementType.IN else "-"
        return f"{self.reagent_id}: {sign}{self.quantity}"

    @property
    def signed_quantity(self):
        """Bestandswirksame Menge (Zugang positiv, Abgang negativ)."""
        if self.movement_type == self.MovementType.IN:
            return self.quantity
        return -self.quantity
