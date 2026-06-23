"""Formulare der Laboroberfläche.

`SampleForm` ist das Probeneingangs-Formular. Besonderheiten:
* Patient wird als Freitext (Name + Geburtsdatum) erfasst und per
  Name+Geburtsdatum wiederverwendet bzw. neu angelegt (ID automatisch).
* Material und Diagnose sind echte Auswahl-Dropdowns (<select>). Neue Diagnosen
  werden im Verwaltungsbereich des Probeneingangs angelegt/gelöscht.
* Die fachliche Regel „Tumoranteil ist Pflicht, außer bei Liquid Biopsy"
  spiegelt den CheckConstraint `chk_sample_tumor_content` des Modells.
"""
import uuid

from django import forms
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from labor.models import (
    Device, Document, Employee, Isolation, LibraryPrep, Patient, Reagent,
    ReagentLot, Sample, Sectioning, SequencingLoading,
)


class SampleForm(forms.ModelForm):
    # Patient als Freitext statt FK-Dropdown.
    patient_last_name = forms.CharField(max_length=100, label=_("Nachname"))
    patient_first_name = forms.CharField(max_length=100, label=_("Vorname"))
    patient_birth_date = forms.DateField(label=_("Geburtsdatum"))
    # Geschlecht als Dropdown (männlich/weiblich/divers); optional.
    patient_gender = forms.ChoiceField(
        label=_("Geschlecht"), required=False,
        choices=[("", _("— bitte wählen —"))] + list(Patient.Gender.choices),
    )

    class Meta:
        model = Sample
        # diagnosis (FK) und material_type (Choices) werden als <select> gerendert;
        # patient wird manuell in save() gesetzt.
        fields = [
            "internal_id", "hist_sample_id", "diagnosis", "material_type",
            "entry_date", "tumor_content", "block", "is_repeat", "remark",
        ]

    def clean_tumor_content(self):
        value = self.cleaned_data.get("tumor_content")
        if value is not None and not (0 <= value <= 100):
            raise forms.ValidationError(_("Tumoranteil muss zwischen 0 und 100 liegen."))
        return value

    def clean(self):
        cleaned = super().clean()
        material = cleaned.get("material_type")
        # Pflichtfeld außer bei Liquid Biopsy (vgl. CheckConstraint des Modells).
        if (material and material != Sample.Material.LIQUID_BIOPSY
                and cleaned.get("tumor_content") is None):
            self.add_error(
                "tumor_content",
                _("Tumoranteil ist außer bei Liquid Biopsy erforderlich."),
            )
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        sample = super().save(commit=False)
        gender = self.cleaned_data.get("patient_gender") or ""
        patient, created = Patient.objects.get_or_create(
            last_name=self.cleaned_data["patient_last_name"],
            first_name=self.cleaned_data["patient_first_name"],
            birth_date=self.cleaned_data["patient_birth_date"],
            defaults={"patient_id": "P-" + uuid.uuid4().hex[:10].upper(),
                      "gender": gender},
        )
        # Bestehenden Patienten nur ergänzen, wenn noch kein Geschlecht hinterlegt
        # ist (kein stilles Überschreiben einer vorhandenen Angabe).
        if not created and gender and not patient.gender:
            patient.gender = gender
            patient.save(update_fields=["gender"])
        sample.patient = patient
        if commit:
            sample.save()
        return sample


class SectioningForm(forms.ModelForm):
    """Erfassung eines Schnitt-Schritts (Station Schnitte).

    `step_type` und `nucleic_acid_type` setzt `Sectioning.save()` automatisch;
    `sample` wird in der View aus der URL gesetzt (nicht im Formular).
    """
    class Meta:
        model = Sectioning
        fields = ["step_date", "initials", "section_count", "remark"]

    def clean_section_count(self):
        value = self.cleaned_data.get("section_count")
        if value is not None and value < 1:
            raise forms.ValidationError(_("Die Schnittanzahl muss mindestens 1 betragen."))
        return value


class IsolationForm(forms.ModelForm):
    """Erfassung eines Isolierungs-Schritts (Station Isolierung).

    `step_type` setzt `Isolation.save()` automatisch; `nucleic_acid_type`
    (DNA/RNA) wird hier erfasst, `sample` in der View aus der URL gesetzt.
    """
    # Explizit nicht required: unchecked = False ist ein gültiger Zustand
    # (NOT-NULL-Boolean; Default-Verhalten würde "required" erzwingen).
    negative_control_ltb = forms.BooleanField(required=False)

    class Meta:
        model = Isolation
        fields = ["step_date", "initials", "nucleic_acid_type", "concentration",
                  "negative_control_ltb", "remark"]

    def clean_concentration(self):
        value = self.cleaned_data.get("concentration")
        if value is not None and value < 0:
            raise forms.ValidationError(_("Die Konzentration darf nicht negativ sein."))
        return value


class LibraryPrepForm(forms.ModelForm):
    """Erfassung einer Bibliotheksvorbereitung (Station Bibliotheksvorbereitung).

    `step_type` setzt `LibraryPrep.save()` automatisch; `nucleic_acid_type`
    (DNA/RNA) und der `run` (Sequenzierlauf) werden hier erfasst, `sample` in der
    View aus der URL gesetzt. Die Geschlechtskontrolle (`gender_check_*`) ist
    optional; Datum und Bearbeiter sind nur gemeinsam sinnvoll.
    """
    class Meta:
        model = LibraryPrep
        fields = [
            "step_date", "initials", "nucleic_acid_type", "run",
            "index_i7", "index_i5",
            "conc_quantus", "conc_tapestation", "fragment_length_bp",
            "input_ng", "dna_volume_ul", "h2o_volume_ul",
            "upcr_spec", "block_remark", "dilution_remark", "comment", "remark",
            "gender_check_date", "gender_check_initials",
        ]

    # Mengen/Konzentrationen dürfen nicht negativ sein (fragment_length_bp ist
    # bereits PositiveIntegerField).
    _NON_NEGATIVE = ("conc_quantus", "conc_tapestation", "input_ng",
                     "dna_volume_ul", "h2o_volume_ul")

    def clean(self):
        cleaned = super().clean()
        for field in self._NON_NEGATIVE:
            value = cleaned.get(field)
            if value is not None and value < 0:
                self.add_error(field, _("Wert darf nicht negativ sein."))
        # Geschlechtskontrolle: Datum und Bearbeiter nur zusammen sinnvoll.
        gc_date = cleaned.get("gender_check_date")
        gc_initials = cleaned.get("gender_check_initials")
        if bool(gc_date) != bool(gc_initials):
            msg = _("Geschlechtskontrolle braucht Datum und Bearbeiter zusammen.")
            self.add_error("gender_check_date" if not gc_date else "gender_check_initials", msg)
        return cleaned


class LibraryPrepDataForm(forms.ModelForm):
    """Bereich-1-Bibliotheksdaten je (Probe, NAT) für die Sammelerfassung.

    Validiert nur die je Schritt erfassten Bibliotheksfelder (Indizes, Final
    Library Prep Quantus/TapeStation/Fragmentlänge, Kommentar). Die globalen
    Felder (run/step_date/initials/panel/library_mode/run_spec/upcr_spec) und die
    per-NAT-/Modus-Logik setzt die View; Volumen/Input (Bereich 2) bleiben offen.
    """
    class Meta:
        model = LibraryPrep
        fields = ["index_i7", "index_i5", "conc_quantus", "conc_tapestation",
                  "fragment_length_bp", "comment"]

    def clean(self):
        cleaned = super().clean()
        for field in ("conc_quantus", "conc_tapestation"):
            value = cleaned.get(field)
            if value is not None and value < 0:
                self.add_error(field, _("Wert darf nicht negativ sein."))
        return cleaned


class ReagentForm(forms.ModelForm):
    """Anlegen/Bearbeiten eines Reagenzes (Bestandsverwaltung).

    Beim Bearbeiten wird `article_number` (Primärschlüssel) in der View per
    `disabled` festgesetzt; beim Anlegen wird er erfasst und auf Eindeutigkeit
    geprüft (sonst würde ein doppelter PK den vorhandenen Datensatz überschreiben).
    """
    class Meta:
        model = Reagent
        fields = ["article_number", "reagent_name", "manufacturer", "unit",
                  "current_stock", "minimum_stock"]

    def clean_article_number(self):
        value = self.cleaned_data["article_number"]
        if self.instance._state.adding and Reagent.objects.filter(pk=value).exists():
            raise forms.ValidationError(_("Diese Artikelnummer ist bereits vergeben."))
        return value

    def clean_current_stock(self):
        value = self.cleaned_data.get("current_stock")
        if value is not None and value < 0:
            raise forms.ValidationError(_("Wert darf nicht negativ sein."))
        return value

    def clean_minimum_stock(self):
        value = self.cleaned_data.get("minimum_stock")
        if value is not None and value < 0:
            raise forms.ValidationError(_("Wert darf nicht negativ sein."))
        return value


class StockAdjustForm(forms.Form):
    """Bestand eines Reagenzes per Zu-/Abgang anpassen (Menge > 0).

    Optional werden Grund (`note`) und ausführender Mitarbeiter (`performed_by`)
    erfasst; beide werden in der Bewegungshistorie (`StockMovement`) abgelegt.
    """
    direction = forms.ChoiceField(choices=[("in", _("Zugang")), ("out", _("Abgang"))])
    quantity = forms.IntegerField(min_value=1, label=_("Menge"))
    performed_by = forms.ModelChoiceField(
        queryset=Employee.objects.filter(active=True), required=False,
        label=_("Durchgeführt von"),
    )
    note = forms.CharField(max_length=255, required=False, label=_("Grund / Notiz"))


class ReagentLotForm(forms.ModelForm):
    """Anlegen/Bearbeiten einer Reagenzcharge (Bestandsverwaltung).

    `lot_id` (Primärschlüssel) wird beim Bearbeiten in der View per `disabled`
    festgesetzt und beim Anlegen auf Eindeutigkeit geprüft (sonst würde ein
    doppelter PK den vorhandenen Datensatz überschreiben — wie bei Reagent/Device).
    `expiry_date` darf nicht vor `received_date` liegen.
    """
    class Meta:
        model = ReagentLot
        fields = ["lot_id", "article", "received_date", "expiry_date"]

    def clean_lot_id(self):
        value = self.cleaned_data["lot_id"]
        if self.instance._state.adding and ReagentLot.objects.filter(pk=value).exists():
            raise forms.ValidationError(_("Diese Chargennummer ist bereits vergeben."))
        return value

    def clean(self):
        cleaned = super().clean()
        received = cleaned.get("received_date")
        expiry = cleaned.get("expiry_date")
        if received and expiry and expiry < received:
            self.add_error("expiry_date", _("Ablaufdatum darf nicht vor dem Eingang liegen."))
        return cleaned


class DeviceForm(forms.ModelForm):
    """Anlegen/Bearbeiten eines Geräts (Bestandsverwaltung).

    `inventory_number` (Primärschlüssel) wird beim Bearbeiten in der View per
    `disabled` festgesetzt und beim Anlegen auf Eindeutigkeit geprüft (sonst
    würde ein doppelter PK den vorhandenen Datensatz überschreiben).
    """
    class Meta:
        model = Device
        fields = ["inventory_number", "device_name", "manufacturer", "location",
                  "purchase_date"]

    def clean_inventory_number(self):
        value = self.cleaned_data["inventory_number"]
        if self.instance._state.adding and Device.objects.filter(pk=value).exists():
            raise forms.ValidationError(_("Diese Inventarnummer ist bereits vergeben."))
        return value


class SequencingLoadingForm(forms.ModelForm):
    """Erfassung einer Sequenzierbeladung (Station Sequenzierbeladung).

    `step_type` setzt `SequencingLoading.save()` automatisch; `nucleic_acid_type`
    (DNA/RNA) wird hier erfasst, `sample` in der View aus der URL gesetzt.
    """
    class Meta:
        model = SequencingLoading
        fields = [
            "step_date", "initials", "nucleic_acid_type",
            "measured_conc_qubit", "dilution_factor", "sample_conc",
            "estimated_library_size_bp", "molarity_nm", "final_4nm",
            "library_ul", "reads", "ffpe_bp", "ccfna_bp", "remark",
        ]

    # Mengen/Konzentrationen dürfen nicht negativ sein (die *_bp- und reads-Felder
    # sind bereits PositiveInteger/-BigInteger).
    _NON_NEGATIVE = ("measured_conc_qubit", "dilution_factor", "sample_conc",
                     "molarity_nm", "final_4nm", "library_ul")

    def clean(self):
        cleaned = super().clean()
        for field in self._NON_NEGATIVE:
            value = cleaned.get(field)
            if value is not None and value < 0:
                self.add_error(field, _("Wert darf nicht negativ sein."))
        return cleaned


class DocumentForm(forms.ModelForm):
    """Upload eines Dokuments im Frontend (sonst nur über den Admin).

    `file` ist Pflicht; `uploaded_by` (Mitarbeiter) ist optional. `uploaded_at`
    wird automatisch gesetzt (auto_now_add).
    """
    class Meta:
        model = Document
        fields = ["title", "category", "description", "file", "uploaded_by"]


class EmployeeForm(forms.ModelForm):
    """Anlegen/Bearbeiten eines Mitarbeiters (Nutzerbereich).

    `initials` (Primärschlüssel) wird beim Bearbeiten in der View per `disabled`
    festgesetzt und beim Anlegen auf Eindeutigkeit geprüft (gleiches Muster wie
    Reagent/Device). `active` steuert die (De-)Aktivierung; Mitarbeiter werden
    nicht gelöscht (durch Prozessschritte u. a. geschützt), sondern deaktiviert.
    """
    # Explizit nicht required: unchecked = inaktiv ist ein gültiger Zustand.
    active = forms.BooleanField(required=False)

    class Meta:
        model = Employee
        fields = ["initials", "last_name", "first_name", "email", "active"]

    def clean_initials(self):
        value = self.cleaned_data["initials"]
        if self.instance._state.adding and Employee.objects.filter(pk=value).exists():
            raise forms.ValidationError(_("Dieses Kürzel ist bereits vergeben."))
        return value
