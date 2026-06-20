from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from labor.models import (
    Diagnosis, Employee, Patient, ProcessStep, Reagent, Sample, Sectioning,
)


class DashboardTests(TestCase):
    def test_empty_dashboard_renders(self):
        response = self.client.get(reverse("frontend:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Noch keine Proben erfasst")

    def test_dashboard_derives_sample_status(self):
        emp = Employee.objects.create(initials="AB", last_name="Beispiel", first_name="Anna")
        diag = Diagnosis.objects.create(diagnosis_name="Adenokarzinom")
        pat = Patient.objects.create(
            patient_id="P1", last_name="Muster", first_name="Max", birth_date=date(1970, 1, 1),
        )
        common = dict(material_type="FFPE", tumor_content=Decimal("30"), patient=pat, diagnosis=diag)

        # 1) ohne Schritte -> "Eingegangen"
        Sample.objects.create(hist_sample_id="H1", internal_id="NGS-1", entry_date=date(2026, 6, 1), **common)
        # 2) nur Schnitte -> "In Bearbeitung" mit Stufenlabel "Schnitte"
        s2 = Sample.objects.create(hist_sample_id="H2", internal_id="NGS-2", entry_date=date(2026, 6, 2), **common)
        Sectioning.objects.create(sample=s2, step_date=date(2026, 6, 3), initials=emp, section_count=4)
        # 3) Sequenzierbeladung vorhanden -> "Abgeschlossen"
        s3 = Sample.objects.create(hist_sample_id="H3", internal_id="NGS-3", entry_date=date(2026, 6, 3), **common)
        ProcessStep.objects.create(
            sample=s3, step_type=ProcessStep.StepType.SEQUENCING_LOADING,
            nucleic_acid_type=ProcessStep.NucleicAcid.DNA, step_date=date(2026, 6, 5), initials=emp,
        )

        # KPI „Reagenzien unter Mindestbestand"
        Reagent.objects.create(article_number="R1", reagent_name="Kit", unit="Stk", current_stock=2, minimum_stock=5)
        Reagent.objects.create(article_number="R2", reagent_name="Puffer", unit="ml", current_stock=10, minimum_stock=5)

        response = self.client.get(reverse("frontend:home"))
        self.assertEqual(response.status_code, 200)
        for internal_id in ("NGS-1", "NGS-2", "NGS-3"):
            self.assertContains(response, internal_id)
        self.assertContains(response, "Eingegangen")     # received
        self.assertContains(response, "Schnitte")        # in_progress-Stufenlabel
        self.assertContains(response, "Abgeschlossen")   # completed
