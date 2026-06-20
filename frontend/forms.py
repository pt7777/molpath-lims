"""Formulare der Laboroberfläche.

`SampleForm` ist das Probeneingangs-Formular. Besonderheiten:
* Patient wird als Freitext (Name + Geburtsdatum) erfasst und per
  Name+Geburtsdatum wiederverwendet bzw. neu angelegt (ID automatisch).
* Material und Diagnose sind echte Auswahl-Dropdowns (<select>). Neue Diagnosen
  werden im Verwaltungsbereich des Probeneingangs angelegt/gelöscht.
* Die fachliche Regel „Tumorgehalt ist Pflicht, außer bei Liquid Biopsy"
  spiegelt den CheckConstraint `chk_sample_tumor_content` des Modells.
"""
import uuid

from django import forms
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from labor.models import Patient, Sample


class SampleForm(forms.ModelForm):
    # Patient als Freitext statt FK-Dropdown.
    patient_last_name = forms.CharField(max_length=100, label=_("Nachname"))
    patient_first_name = forms.CharField(max_length=100, label=_("Vorname"))
    patient_birth_date = forms.DateField(label=_("Geburtsdatum"))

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
            raise forms.ValidationError(_("Tumorgehalt muss zwischen 0 und 100 liegen."))
        return value

    def clean(self):
        cleaned = super().clean()
        material = cleaned.get("material_type")
        # Pflichtfeld außer bei Liquid Biopsy (vgl. CheckConstraint des Modells).
        if (material and material != Sample.Material.LIQUID_BIOPSY
                and cleaned.get("tumor_content") is None):
            self.add_error(
                "tumor_content",
                _("Tumorgehalt ist außer bei Liquid Biopsy erforderlich."),
            )
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        sample = super().save(commit=False)
        patient, _created = Patient.objects.get_or_create(
            last_name=self.cleaned_data["patient_last_name"],
            first_name=self.cleaned_data["patient_first_name"],
            birth_date=self.cleaned_data["patient_birth_date"],
            defaults={"patient_id": "P-" + uuid.uuid4().hex[:10].upper()},
        )
        sample.patient = patient
        if commit:
            sample.save()
        return sample
