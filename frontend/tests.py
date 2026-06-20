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


class SampleIntakeTests(TestCase):
    url = None  # gesetzt in setUp

    def setUp(self):
        self.url = reverse("frontend:sample_create")

    def _post_data(self, **overrides):
        nsclc = Diagnosis.objects.get(diagnosis_name="NSCLC")
        data = {
            "internal_id": "NGS-100",
            "hist_sample_id": "H-100",
            "patient_last_name": "Muster",
            "patient_first_name": "Max",
            "patient_birth_date": "1970-01-01",
            "diagnosis": str(nsclc.pk),
            "material_type": "FFPE",
            "entry_date": "2026-06-20",
            "tumor_content": "40",
            "block": "",
            "remark": "",
        }
        data.update(overrides)
        return data

    def test_form_page_renders(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Neue Probe erfassen")

    def test_seeded_diagnoses_listed(self):
        response = self.client.get(self.url)
        self.assertContains(response, "NSCLC")
        self.assertContains(response, "Sarkom")

    def test_valid_post_creates_sample_patient_and_redirects(self):
        response = self.client.post(self.url, self._post_data())
        self.assertRedirects(response, reverse("frontend:home"))
        sample = Sample.objects.get(internal_id="NGS-100")
        self.assertEqual(sample.material_type, "FFPE")
        self.assertEqual(sample.tumor_content, Decimal("40"))
        self.assertEqual(sample.patient.last_name, "Muster")
        self.assertEqual(sample.patient.birth_date, date(1970, 1, 1))
        self.assertEqual(sample.diagnosis.diagnosis_name, "NSCLC")

    def test_add_new_diagnosis(self):
        response = self.client.post(
            reverse("frontend:diagnosis_create"), {"diagnosis_name": "Seltene Entität"})
        self.assertRedirects(response, self.url)
        self.assertTrue(Diagnosis.objects.filter(diagnosis_name="Seltene Entität").exists())

    def test_non_lb_requires_tumor_content(self):
        response = self.client.post(self.url, self._post_data(tumor_content=""))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Sample.objects.filter(internal_id="NGS-100").exists())
        self.assertContains(response, "außer bei Liquid Biopsy erforderlich")

    def test_liquid_biopsy_allows_empty_tumor_content(self):
        response = self.client.post(
            self.url, self._post_data(material_type="LB", tumor_content=""))
        self.assertRedirects(response, reverse("frontend:home"))
        sample = Sample.objects.get(internal_id="NGS-100")
        self.assertEqual(sample.material_type, "LB")
        self.assertIsNone(sample.tumor_content)

    def test_tumor_content_out_of_range_rejected(self):
        response = self.client.post(self.url, self._post_data(tumor_content="150"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Sample.objects.filter(internal_id="NGS-100").exists())
        self.assertContains(response, "zwischen 0 und 100")

    def test_delete_unused_diagnosis(self):
        diag = Diagnosis.objects.create(diagnosis_name="Temporär")
        response = self.client.post(reverse("frontend:diagnosis_delete", args=[diag.pk]))
        self.assertRedirects(response, self.url)
        self.assertFalse(Diagnosis.objects.filter(pk=diag.pk).exists())

    def test_delete_used_diagnosis_is_protected(self):
        self.client.post(self.url, self._post_data())
        used = Sample.objects.get(internal_id="NGS-100").diagnosis
        response = self.client.post(reverse("frontend:diagnosis_delete", args=[used.pk]))
        self.assertRedirects(response, self.url)
        self.assertTrue(Diagnosis.objects.filter(pk=used.pk).exists())


class SampleListTests(TestCase):
    def setUp(self):
        self.url = reverse("frontend:sample_list")
        self.emp = Employee.objects.create(initials="AB", last_name="Beispiel", first_name="Anna")
        self.diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        self.pat = Patient.objects.create(
            patient_id="P1", last_name="Mustermann", first_name="Erika", birth_date=date(1980, 1, 1))
        self.pat2 = Patient.objects.create(
            patient_id="P2", last_name="Normalverbraucher", first_name="Otto", birth_date=date(1975, 5, 5))

        # received (keine Schritte), FFPE
        Sample.objects.create(
            hist_sample_id="H-1", internal_id="NGS-1", entry_date=date(2026, 6, 1),
            material_type="FFPE", tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)
        # in_progress (Schnitte), LB
        prog = Sample.objects.create(
            hist_sample_id="H-2", internal_id="NGS-2", entry_date=date(2026, 6, 2),
            material_type="LB", patient=self.pat2, diagnosis=self.diag)
        Sectioning.objects.create(sample=prog, step_date=date(2026, 6, 3), initials=self.emp, section_count=3)
        # completed (Sequenzierbeladung), FFPE
        done = Sample.objects.create(
            hist_sample_id="H-3", internal_id="NGS-3", entry_date=date(2026, 6, 3),
            material_type="FFPE", tumor_content=Decimal("50"), patient=self.pat, diagnosis=self.diag)
        ProcessStep.objects.create(
            sample=done, step_type=ProcessStep.StepType.SEQUENCING_LOADING,
            nucleic_acid_type=ProcessStep.NucleicAcid.DNA, step_date=date(2026, 6, 5), initials=self.emp)

    def test_list_shows_all_samples(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        for iid in ("NGS-1", "NGS-2", "NGS-3"):
            self.assertContains(response, iid)

    def test_filter_by_material(self):
        response = self.client.get(self.url, {"material": "LB"})
        self.assertContains(response, "NGS-2")
        self.assertNotContains(response, "NGS-1")
        self.assertNotContains(response, "NGS-3")

    def test_filter_status_received(self):
        response = self.client.get(self.url, {"status": "received"})
        self.assertContains(response, "NGS-1")
        self.assertNotContains(response, "NGS-2")
        self.assertNotContains(response, "NGS-3")

    def test_filter_status_in_progress(self):
        response = self.client.get(self.url, {"status": "in_progress"})
        self.assertContains(response, "NGS-2")
        self.assertNotContains(response, "NGS-1")
        self.assertNotContains(response, "NGS-3")

    def test_filter_status_completed(self):
        response = self.client.get(self.url, {"status": "completed"})
        self.assertContains(response, "NGS-3")
        self.assertNotContains(response, "NGS-1")
        self.assertNotContains(response, "NGS-2")

    def test_search_by_patient_name(self):
        response = self.client.get(self.url, {"q": "Normalverbraucher"})
        self.assertContains(response, "NGS-2")
        self.assertNotContains(response, "NGS-1")
        self.assertNotContains(response, "NGS-3")

    def test_empty_state(self):
        response = self.client.get(self.url, {"q": "GIBTESNICHT"})
        self.assertContains(response, "Keine Proben gefunden")

    def test_internal_id_links_to_detail(self):
        sample = Sample.objects.get(internal_id="NGS-1")
        response = self.client.get(self.url)
        self.assertContains(response, reverse("frontend:sample_detail", args=[sample.pk]))


class SampleDetailTests(TestCase):
    def setUp(self):
        self.emp = Employee.objects.create(initials="AB", last_name="Beispiel", first_name="Anna")
        self.diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        self.pat = Patient.objects.create(
            patient_id="P1", last_name="Mustermann", first_name="Erika", birth_date=date(1980, 1, 1))
        self.sample = Sample.objects.create(
            hist_sample_id="H-1", internal_id="NGS-1", entry_date=date(2026, 6, 1),
            material_type="FFPE", tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)

    def _url(self):
        return reverse("frontend:sample_detail", args=[self.sample.pk])

    def test_detail_renders_master_data(self):
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NGS-1")
        self.assertContains(response, "Mustermann")
        self.assertContains(response, "NSCLC")
        self.assertContains(response, "Eingegangen")          # abgeleiteter Status

    def test_detail_empty_workflow(self):
        response = self.client.get(self._url())
        self.assertContains(response, "Noch keine Arbeitsschritte erfasst")

    def test_detail_shows_recorded_step(self):
        Sectioning.objects.create(
            sample=self.sample, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)
        response = self.client.get(self._url())
        self.assertContains(response, "Schnittanzahl")         # Detail-Label des Schritts
        self.assertContains(response, "Erledigt")              # Pipeline-Stufe abgehakt
        self.assertContains(response, "AB")                    # Actor (Initialen)
        # in_progress: Badge zeigt den Stufennamen (wie im Dashboard), nicht "Eingegangen"
        self.assertNotContains(response, "Eingegangen")

    def test_detail_pipeline_is_monotonic_despite_gaps(self):
        # Schnitte + Sequenzierbeladung erfasst, Isolierung/Bibliik fehlen:
        # die Pipeline darf keine spätere Stufe als erledigt zeigen, während
        # eine frühere noch "Aktuell"/"Ausstehend" ist (gemeldeter Widerspruch).
        Sectioning.objects.create(
            sample=self.sample, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)
        ProcessStep.objects.create(
            sample=self.sample, step_type=ProcessStep.StepType.SEQUENCING_LOADING,
            nucleic_acid_type=ProcessStep.NucleicAcid.DNA,
            step_date=date(2026, 6, 5), initials=self.emp)
        response = self.client.get(self._url())
        self.assertContains(response, "Abgeschlossen")   # Status-Badge
        # Bis zur weitesten Stufe alles erledigt -> kein Widerspruch in der Pipeline.
        self.assertNotContains(response, "Aktuell")
        self.assertNotContains(response, "Ausstehend")

    def test_detail_404_for_unknown_sample(self):
        response = self.client.get(reverse("frontend:sample_detail", args=[999999]))
        self.assertEqual(response.status_code, 404)
