from django.db import models


# ---------------------------------------------------------------------------
# Stammdaten / Lookup-Tabellen
# ---------------------------------------------------------------------------

class Panel(models.Model):
    """Sequenzier-Panel (z. B. Lung, PAN)."""

    name = models.CharField("Panel", max_length=50, unique=True)
    beschreibung = models.CharField("Beschreibung", max_length=255, blank=True)

    class Meta:
        verbose_name = "Panel"
        verbose_name_plural = "Panels"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Diagnose(models.Model):
    """Tumor-/Diagnose-Schlüssel (z. B. NSCLC, Kolon-Ca.)."""

    bezeichnung = models.CharField("Diagnose", max_length=100, unique=True)

    class Meta:
        verbose_name = "Diagnose"
        verbose_name_plural = "Diagnosen"
        ordering = ["bezeichnung"]

    def __str__(self):
        return self.bezeichnung


class Mitarbeiter(models.Model):
    """Labormitarbeiter; in der Excel über das Kürzel referenziert."""

    kuerzel = models.CharField("Kürzel", max_length=10, unique=True)
    name = models.CharField("Name", max_length=100, blank=True)
    aktiv = models.BooleanField("Aktiv", default=True)

    class Meta:
        verbose_name = "Mitarbeiter"
        verbose_name_plural = "Mitarbeiter"
        ordering = ["kuerzel"]

    def __str__(self):
        return self.kuerzel


# ---------------------------------------------------------------------------
# Kern-Entitäten
# ---------------------------------------------------------------------------

class Patient(models.Model):
    """Patient – pseudonymisiert (kein Klarname in der DB)."""

    pseudonym = models.CharField("Pseudonym", max_length=50, unique=True)
    geburtsdatum = models.DateField("Geburtsdatum", null=True, blank=True)

    class Meta:
        verbose_name = "Patient"
        verbose_name_plural = "Patienten"
        ordering = ["pseudonym"]

    def __str__(self):
        return self.pseudonym


class Probe(models.Model):
    """Eine Zeile des Laufzettels: eine Probe im NGS-Workflow."""

    intern_id = models.CharField("Intern ID", max_length=20)
    probe_id = models.CharField("Probe ID", max_length=50)

    patient = models.ForeignKey(
        Patient, on_delete=models.PROTECT, related_name="proben",
        verbose_name="Patient",
    )
    panel = models.ForeignKey(
        Panel, on_delete=models.PROTECT, related_name="proben",
        verbose_name="Panel", null=True, blank=True,
    )
    diagnose = models.ForeignKey(
        Diagnose, on_delete=models.SET_NULL, related_name="proben",
        verbose_name="Diagnose", null=True, blank=True,
    )

    eingangsdatum = models.DateField("Eingang", null=True, blank=True)
    block = models.CharField("Block", max_length=20, blank=True)
    tumoranteil = models.DecimalField(
        "Tumoranteil (TA)", max_digits=4, decimal_places=2,
        null=True, blank=True,
        help_text="Anteil 0–1 (z. B. 0,80 = 80 %)",
    )

    class Meta:
        verbose_name = "Probe"
        verbose_name_plural = "Proben"
        ordering = ["-eingangsdatum", "intern_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["intern_id", "eingangsdatum"],
                name="uniq_intern_id_pro_eingang",
            ),
        ]

    def __str__(self):
        return f"{self.intern_id} ({self.probe_id})"


# ---------------------------------------------------------------------------
# Workflow / Laufzettel-Schritte
# ---------------------------------------------------------------------------

class Prozessschritt(models.Model):
    """Ein Arbeitsschritt einer Probe (Isolierung, Library Prep, Sequenzierung).

    Fehlt der Schritt zu einer Probe, ist er noch nicht erledigt – daraus
    lässt sich der Bearbeitungsstatus der Probe ableiten.
    """

    class Typ(models.TextChoices):
        ISOLIERUNG = "ISO", "Isolierung"
        LIBRARY_PREP = "LIB", "Library Prep"
        SEQUENZIERUNG = "SEQ", "Sequenzierung"

    probe = models.ForeignKey(
        Probe, on_delete=models.CASCADE, related_name="schritte",
        verbose_name="Probe",
    )
    schritt_typ = models.CharField("Schritt", max_length=3, choices=Typ.choices)
    datum = models.DateField("Datum", null=True, blank=True)
    mitarbeiter = models.ForeignKey(
        Mitarbeiter, on_delete=models.SET_NULL, related_name="schritte",
        verbose_name="Bearbeiter", null=True, blank=True,
    )

    # Schritt-spezifische Messwerte (v. a. Isolierung)
    konzentration = models.DecimalField(
        "Konzentration [ng/µl]", max_digits=8, decimal_places=2,
        null=True, blank=True,
    )
    negativ_kontrolle = models.CharField(
        "Negativ-Kontrolle", max_length=50, blank=True,
    )
    bemerkung = models.CharField("Bemerkung", max_length=255, blank=True)

    class Meta:
        verbose_name = "Prozessschritt"
        verbose_name_plural = "Prozessschritte"
        ordering = ["probe", "schritt_typ"]
        constraints = [
            models.UniqueConstraint(
                fields=["probe", "schritt_typ"],
                name="uniq_schritt_pro_probe",
            ),
        ]

    def __str__(self):
        return f"{self.probe.intern_id} – {self.get_schritt_typ_display()}"
