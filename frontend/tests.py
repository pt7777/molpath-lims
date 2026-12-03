import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from labor.models import (
    CalendarEvent, Device, Diagnosis, Document, Employee, Isolation,
    LibraryPrep, Panel, Patient, ProcessStep, Reagent, ReagentLot, Sample,
    Sectioning, SequencingLoading, SequencingRun, StationReagentUsage,
    StationRun, StockMovement, UsesReagent,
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

    def test_form_has_gender_dropdown(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'name="patient_gender"')
        for label in ("männlich", "weiblich", "divers"):
            self.assertContains(response, label)

    def test_gender_saved_on_patient(self):
        response = self.client.post(self.url, self._post_data(patient_gender="female"))
        self.assertRedirects(response, reverse("frontend:home"))
        sample = Sample.objects.get(internal_id="NGS-100")
        self.assertEqual(sample.patient.gender, "female")

    def test_gender_is_optional(self):
        response = self.client.post(self.url, self._post_data())
        self.assertRedirects(response, reverse("frontend:home"))
        sample = Sample.objects.get(internal_id="NGS-100")
        self.assertEqual(sample.patient.gender, "")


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


class WorkflowSectioningTests(TestCase):
    def setUp(self):
        self.emp = Employee.objects.create(initials="AB", last_name="Beispiel", first_name="Anna")
        self.diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        self.pat = Patient.objects.create(
            patient_id="P1", last_name="Mustermann", first_name="Erika", birth_date=date(1980, 1, 1))
        # Fällige Probe (ohne Schritte) ...
        self.due = Sample.objects.create(
            hist_sample_id="H-1", internal_id="NGS-DUE", entry_date=date(2026, 6, 1),
            material_type="FFPE", tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)
        # ... und eine bereits geschnittene Probe (nicht mehr fällig).
        self.done = Sample.objects.create(
            hist_sample_id="H-2", internal_id="NGS-DONE", entry_date=date(2026, 6, 1),
            material_type="FFPE", tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)
        Sectioning.objects.create(
            sample=self.done, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)

    def test_hub_lists_sectioning_station_with_due_count(self):
        response = self.client.get(reverse("frontend:workflow"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Schnitte")
        self.assertContains(response, reverse("frontend:station_sectioning"))

    def test_station_lists_only_due_samples(self):
        response = self.client.get(reverse("frontend:station_sectioning"))
        self.assertContains(response, "NGS-DUE")
        self.assertNotContains(response, "NGS-DONE")   # bereits geschnitten

    def test_form_renders_for_due_sample(self):
        response = self.client.get(reverse("frontend:sectioning_create", args=[self.due.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Schnittanzahl")
        self.assertContains(response, "AB")            # Bearbeiter-Option

    def test_post_creates_sectioning_and_removes_from_list(self):
        response = self.client.post(
            reverse("frontend:sectioning_create", args=[self.due.pk]),
            {"step_date": "2026-06-03", "initials": self.emp.pk, "section_count": 5},
        )
        self.assertRedirects(response, reverse("frontend:station_sectioning"))
        step = self.due.process_steps.get()
        self.assertEqual(step.step_type, ProcessStep.StepType.SECTIONING)
        self.assertEqual(step.sectioning.section_count, 5)
        # Auto-gesetzte Felder des Subtyps.
        self.assertEqual(step.nucleic_acid_type, ProcessStep.NucleicAcid.NONE)

    def test_post_rejects_zero_section_count(self):
        response = self.client.post(
            reverse("frontend:sectioning_create", args=[self.due.pk]),
            {"step_date": "2026-06-03", "initials": self.emp.pk, "section_count": 0},
        )
        self.assertEqual(response.status_code, 200)          # Formular erneut angezeigt
        self.assertFalse(self.due.process_steps.exists())

    def test_already_sectioned_sample_redirects_without_duplicate(self):
        response = self.client.get(reverse("frontend:sectioning_create", args=[self.done.pk]))
        self.assertRedirects(response, reverse("frontend:station_sectioning"))
        self.assertEqual(self.done.process_steps.count(), 1)


class WorkflowIsolationTests(TestCase):
    def setUp(self):
        self.emp = Employee.objects.create(initials="AB", last_name="Beispiel", first_name="Anna")
        self.diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        self.pat = Patient.objects.create(
            patient_id="P1", last_name="Mustermann", first_name="Erika", birth_date=date(1980, 1, 1))

        def _sample(internal_id):
            return Sample.objects.create(
                hist_sample_id="H-" + internal_id, internal_id=internal_id,
                entry_date=date(2026, 6, 1), material_type="FFPE",
                tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)

        # Geschnitten, aber noch nicht isoliert -> fällig für Isolierung.
        self.due = _sample("NGS-ISO-DUE")
        Sectioning.objects.create(
            sample=self.due, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)
        # Noch ohne Schnitte -> nicht fällig (Reihenfolge).
        self.fresh = _sample("NGS-FRESH")
        # Bereits isoliert -> nicht mehr fällig.
        self.done = _sample("NGS-ISO-DONE")
        Sectioning.objects.create(
            sample=self.done, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)
        Isolation.objects.create(
            sample=self.done, step_date=date(2026, 6, 3), initials=self.emp,
            nucleic_acid_type=ProcessStep.NucleicAcid.DNA,
            concentration=Decimal("12.00"), negative_control_ltb=True)

    def test_hub_marks_isolation_station_ready(self):
        response = self.client.get(reverse("frontend:workflow"))
        self.assertContains(response, reverse("frontend:station_isolation"))

    def test_station_lists_only_due_samples(self):
        response = self.client.get(reverse("frontend:station_isolation"))
        self.assertContains(response, "NGS-ISO-DUE")
        self.assertNotContains(response, "NGS-FRESH")    # erst Schnitte nötig
        self.assertNotContains(response, "NGS-ISO-DONE")  # bereits isoliert

    def test_form_renders_isolation_specific_fields(self):
        response = self.client.get(reverse("frontend:isolation_create", args=[self.due.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nukleinsäure")
        self.assertContains(response, "Konzentration")

    def test_post_creates_isolation_with_nucleic_acid(self):
        response = self.client.post(
            reverse("frontend:isolation_create", args=[self.due.pk]),
            {"step_date": "2026-06-04", "initials": self.emp.pk,
             "nucleic_acid_type": "RNA", "concentration": "9.40"},
        )
        self.assertRedirects(response, reverse("frontend:station_isolation"))
        iso = self.due.process_steps.get(step_type=ProcessStep.StepType.ISOLATION)
        self.assertEqual(iso.nucleic_acid_type, "RNA")
        self.assertEqual(iso.isolation.concentration, Decimal("9.40"))
        self.assertFalse(iso.isolation.negative_control_ltb)   # unchecked = False

    def test_post_rejects_negative_concentration(self):
        response = self.client.post(
            reverse("frontend:isolation_create", args=[self.due.pk]),
            {"step_date": "2026-06-04", "initials": self.emp.pk,
             "nucleic_acid_type": "DNA", "concentration": "-1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            self.due.process_steps.filter(step_type=ProcessStep.StepType.ISOLATION).exists())

    def test_requires_sectioning_first(self):
        response = self.client.get(reverse("frontend:isolation_create", args=[self.fresh.pk]))
        self.assertRedirects(response, reverse("frontend:station_isolation"))
        self.assertFalse(self.fresh.process_steps.exists())

    def test_second_nat_can_be_recorded(self):
        # self.done hat bereits eine DNA-Isolierung -> RNA ist ergänzbar.
        response = self.client.post(
            reverse("frontend:isolation_create", args=[self.done.pk]),
            {"step_date": "2026-06-05", "initials": self.emp.pk,
             "nucleic_acid_type": "RNA", "concentration": "7.00"})
        self.assertRedirects(response, reverse("frontend:station_isolation"))
        nats = set(self.done.process_steps.filter(
            step_type=ProcessStep.StepType.ISOLATION).values_list(
                "nucleic_acid_type", flat=True))
        self.assertEqual(nats, {"DNA", "RNA"})

    def test_duplicate_nat_is_rejected(self):
        # self.done hat schon DNA -> erneutes DNA wird abgelehnt (kein Duplikat).
        response = self.client.post(
            reverse("frontend:isolation_create", args=[self.done.pk]),
            {"step_date": "2026-06-05", "initials": self.emp.pk,
             "nucleic_acid_type": "DNA", "concentration": "7.00"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.done.process_steps.filter(step_type=ProcessStep.StepType.ISOLATION).count(), 1)

    def test_both_nats_recorded_redirects(self):
        Isolation.objects.create(
            sample=self.done, step_date=date(2026, 6, 5), initials=self.emp,
            nucleic_acid_type=ProcessStep.NucleicAcid.RNA,
            concentration=Decimal("8.00"), negative_control_ltb=True)
        response = self.client.get(reverse("frontend:isolation_create", args=[self.done.pk]))
        self.assertRedirects(response, reverse("frontend:station_isolation"))
        self.assertEqual(
            self.done.process_steps.filter(step_type=ProcessStep.StepType.ISOLATION).count(), 2)

    def test_detail_offers_second_nat_link(self):
        response = self.client.get(reverse("frontend:sample_detail", args=[self.done.pk]))
        self.assertContains(response, "Weitere Erfassung")
        self.assertContains(
            response, reverse("frontend:isolation_create", args=[self.done.pk]))

    def _make_lot(self, lot_id="LOT-A", unit="µl"):
        reagent = Reagent.objects.create(
            article_number="ART-" + lot_id, reagent_name="Extraktionskit",
            unit=unit, current_stock=10, minimum_stock=1)
        return ReagentLot.objects.create(
            lot_id=lot_id, article=reagent,
            received_date=date(2026, 5, 1), expiry_date=date(2027, 5, 1))

    def test_form_renders_reagent_usage_section(self):
        self._make_lot()
        response = self.client.get(reverse("frontend:isolation_create", args=[self.due.pk]))
        self.assertContains(response, "Reagenzienverbrauch")
        self.assertContains(response, "Extraktionskit")        # Charge-Option
        self.assertContains(response, 'name="usage_lot_0"')

    def test_post_creates_isolation_with_reagent_usage(self):
        lot = self._make_lot(unit="µl")
        response = self.client.post(
            reverse("frontend:isolation_create", args=[self.due.pk]),
            {"step_date": "2026-06-04", "initials": self.emp.pk,
             "nucleic_acid_type": "DNA", "concentration": "10.00",
             "usage_lot_0": lot.pk, "usage_qty_0": "2.50"},
        )
        self.assertRedirects(response, reverse("frontend:station_isolation"))
        iso = self.due.process_steps.get(step_type=ProcessStep.StepType.ISOLATION)
        usage = iso.reagent_usages.get()
        self.assertEqual(usage.lot_id, lot.pk)
        self.assertEqual(usage.quantity_used, Decimal("2.50"))
        self.assertEqual(usage.unit, "µl")                     # Einheit aus dem Reagenz

    def test_selected_lot_without_quantity_is_rejected_atomically(self):
        lot = self._make_lot()
        response = self.client.post(
            reverse("frontend:isolation_create", args=[self.due.pk]),
            {"step_date": "2026-06-04", "initials": self.emp.pk,
             "nucleic_acid_type": "DNA", "concentration": "10.00",
             "usage_lot_0": lot.pk, "usage_qty_0": ""},
        )
        self.assertEqual(response.status_code, 200)
        # Weder Schritt noch Verbrauch werden angelegt.
        self.assertFalse(
            self.due.process_steps.filter(step_type=ProcessStep.StepType.ISOLATION).exists())
        self.assertEqual(UsesReagent.objects.count(), 0)

    def test_same_lot_twice_is_rejected(self):
        lot = self._make_lot()
        response = self.client.post(
            reverse("frontend:isolation_create", args=[self.due.pk]),
            {"step_date": "2026-06-04", "initials": self.emp.pk,
             "nucleic_acid_type": "DNA", "concentration": "10.00",
             "usage_lot_0": lot.pk, "usage_qty_0": "1.00",
             "usage_lot_1": lot.pk, "usage_qty_1": "2.00"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            self.due.process_steps.filter(step_type=ProcessStep.StepType.ISOLATION).exists())
        self.assertEqual(UsesReagent.objects.count(), 0)


class WorkflowIsolationBatchTests(TestCase):
    """Sammelerfassung der Isolierung: mehrere Proben gleichzeitig verarbeiten."""

    def setUp(self):
        self.emp = Employee.objects.create(initials="CD", last_name="Demo", first_name="Carla")
        self.diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        self.pat = Patient.objects.create(
            patient_id="PB1", last_name="Normalverbraucher", first_name="Otto", birth_date=date(1975, 5, 5))

        def _due(internal_id):
            s = Sample.objects.create(
                hist_sample_id="H-" + internal_id, internal_id=internal_id,
                entry_date=date(2026, 6, 1), material_type="FFPE",
                tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)
            Sectioning.objects.create(
                sample=s, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)
            return s

        self.a = _due("NGS-BAT-A")
        self.b = _due("NGS-BAT-B")
        # Ohne Schnitte -> nicht fällig für die Isolierung.
        self.fresh = Sample.objects.create(
            hist_sample_id="H-FRESH2", internal_id="NGS-FRESH2",
            entry_date=date(2026, 6, 1), material_type="FFPE",
            tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)

    def test_worklist_is_multiselect_form(self):
        response = self.client.get(reverse("frontend:station_isolation"))
        self.assertContains(response, reverse("frontend:isolation_batch"))
        self.assertContains(response, 'name="samples"')

    def test_batch_display_lists_selected_samples(self):
        response = self.client.post(
            reverse("frontend:isolation_batch"), {"samples": [self.a.pk, self.b.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NGS-BAT-A")
        self.assertContains(response, "NGS-BAT-B")
        self.assertContains(response, 'name="dna_conc_%s"' % self.a.pk)
        self.assertContains(response, 'name="rna_conc_%s"' % self.b.pk)

    def test_empty_selection_redirects(self):
        response = self.client.post(reverse("frontend:isolation_batch"), {"samples": []})
        self.assertRedirects(response, reverse("frontend:station_isolation"))

    def test_batch_save_creates_steps_for_all_selected(self):
        # Probe A: DNA und RNA gemeinsam; Probe B: nur DNA.
        response = self.client.post(
            reverse("frontend:isolation_batch"),
            {"action": "save", "samples": [self.a.pk, self.b.pk],
             "step_date": "2026-06-04", "initials": self.emp.pk,
             "negative_control_ltb": "1",
             "dna_conc_%s" % self.a.pk: "10.00", "rna_conc_%s" % self.a.pk: "8.00",
             "dna_conc_%s" % self.b.pk: "5.50", "rna_conc_%s" % self.b.pk: ""})
        self.assertRedirects(
            response,
            "%s?ids=%s,%s" % (reverse("frontend:isolation_batch_done"), self.a.pk, self.b.pk))
        a_nats = {s.nucleic_acid_type: s.isolation for s in
                  self.a.process_steps.filter(step_type=ProcessStep.StepType.ISOLATION)}
        self.assertEqual(set(a_nats), {"DNA", "RNA"})
        self.assertEqual(a_nats["DNA"].concentration, Decimal("10.00"))
        self.assertEqual(a_nats["RNA"].concentration, Decimal("8.00"))
        self.assertTrue(a_nats["DNA"].negative_control_ltb)   # global gesetzt
        b_steps = self.b.process_steps.filter(step_type=ProcessStep.StepType.ISOLATION)
        self.assertEqual([s.nucleic_acid_type for s in b_steps], ["DNA"])
        self.assertEqual(b_steps.get().isolation.concentration, Decimal("5.50"))

    def test_single_sample_can_get_both_dna_and_rna(self):
        self.client.post(
            reverse("frontend:isolation_batch"),
            {"action": "save", "samples": [self.a.pk],
             "step_date": "2026-06-04", "initials": self.emp.pk,
             "dna_conc_%s" % self.a.pk: "12.00", "rna_conc_%s" % self.a.pk: "9.00"})
        nats = set(self.a.process_steps.filter(
            step_type=ProcessStep.StepType.ISOLATION).values_list(
                "nucleic_acid_type", flat=True))
        self.assertEqual(nats, {"DNA", "RNA"})

    def test_batch_requires_at_least_one_nat(self):
        # Probe B ohne DNA und ohne RNA -> nichts wird angelegt (gemeinsame Transaktion).
        response = self.client.post(
            reverse("frontend:isolation_batch"),
            {"action": "save", "samples": [self.a.pk, self.b.pk],
             "step_date": "2026-06-04", "initials": self.emp.pk,
             "dna_conc_%s" % self.a.pk: "10.00", "rna_conc_%s" % self.a.pk: "",
             "dna_conc_%s" % self.b.pk: "", "rna_conc_%s" % self.b.pk: ""})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "mindestens DNA- oder RNA")
        self.assertFalse(
            ProcessStep.objects.filter(step_type=ProcessStep.StepType.ISOLATION).exists())

    def test_batch_ignores_non_due_samples(self):
        # fresh (ohne Schnitte) wird herausgefiltert.
        response = self.client.post(
            reverse("frontend:isolation_batch"), {"samples": [self.a.pk, self.fresh.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NGS-BAT-A")
        self.assertNotContains(response, "NGS-FRESH2")

    def test_overview_lists_recorded_samples(self):
        Isolation.objects.create(
            sample=self.a, step_date=date(2026, 6, 4), initials=self.emp,
            nucleic_acid_type=ProcessStep.NucleicAcid.DNA,
            concentration=Decimal("10.00"), negative_control_ltb=True)
        response = self.client.get(
            reverse("frontend:isolation_batch_done") + "?ids=%s" % self.a.pk)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NGS-BAT-A")
        self.assertContains(response, "10,00")   # deutsche Dezimaldarstellung (Komma)

    # --- Stationsweiter Materialverbrauch ---

    def _make_lot(self, lot_id="LOT-ISO", unit="µl"):
        reagent = Reagent.objects.create(
            article_number="ART-" + lot_id, reagent_name="Isolation Kit",
            unit=unit, current_stock=10, minimum_stock=1)
        return ReagentLot.objects.create(
            lot_id=lot_id, article=reagent,
            received_date=date(2026, 5, 1), expiry_date=date(2027, 5, 1))

    def _valid_save(self, **extra):
        data = {"action": "save", "samples": [self.a.pk, self.b.pk],
                "step_date": "2026-06-04", "initials": self.emp.pk,
                "dna_conc_%s" % self.a.pk: "10.00",
                "dna_conc_%s" % self.b.pk: "5.50"}
        data.update(extra)
        return data

    def test_station_usage_recorded_for_run(self):
        lot = self._make_lot(unit="µl")
        response = self.client.post(
            reverse("frontend:isolation_batch"),
            self._valid_save(usage_lot_0=lot.pk, usage_qty_0="7.50"))
        run = StationRun.objects.get()
        self.assertEqual(run.step_type, ProcessStep.StepType.ISOLATION)
        self.assertEqual(run.initials_id, self.emp.pk)
        self.assertEqual(run.run_date, date(2026, 6, 4))
        usage = StationReagentUsage.objects.get()
        self.assertEqual(usage.run_id, run.pk)
        self.assertEqual(usage.lot_id, lot.pk)
        self.assertEqual(usage.quantity_used, Decimal("7.50"))
        self.assertEqual(usage.unit, "µl")          # Einheit aus dem Reagenz
        self.assertRedirects(response, "%s?ids=%s,%s&run=%s" % (
            reverse("frontend:isolation_batch_done"), self.a.pk, self.b.pk, run.pk))

    def test_no_usage_creates_no_station_run(self):
        self.client.post(reverse("frontend:isolation_batch"), self._valid_save())
        self.assertFalse(StationRun.objects.exists())

    def test_usage_without_quantity_blocks_save_atomically(self):
        lot = self._make_lot()
        response = self.client.post(
            reverse("frontend:isolation_batch"),
            self._valid_save(usage_lot_0=lot.pk, usage_qty_0=""))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            ProcessStep.objects.filter(step_type=ProcessStep.StepType.ISOLATION).exists())
        self.assertFalse(StationRun.objects.exists())
        self.assertEqual(StationReagentUsage.objects.count(), 0)


class WorkflowLibraryPrepTests(TestCase):
    def setUp(self):
        self.emp = Employee.objects.create(initials="AB", last_name="Beispiel", first_name="Anna")
        self.diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        self.pat = Patient.objects.create(
            patient_id="P1", last_name="Mustermann", first_name="Erika", birth_date=date(1980, 1, 1))
        device = Device.objects.create(inventory_number="DEV1", device_name="NextSeq 550")
        self.run = SequencingRun.objects.create(
            run_id="RUN1", run_date=date(2026, 6, 1), device=device)

        def _sample(internal_id, with_isolation):
            s = Sample.objects.create(
                hist_sample_id="H-" + internal_id, internal_id=internal_id,
                entry_date=date(2026, 6, 1), material_type="FFPE",
                tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)
            Sectioning.objects.create(
                sample=s, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)
            if with_isolation:
                Isolation.objects.create(
                    sample=s, step_date=date(2026, 6, 3), initials=self.emp,
                    nucleic_acid_type=ProcessStep.NucleicAcid.DNA,
                    concentration=Decimal("12.00"), negative_control_ltb=True)
            return s

        # Isoliert, aber noch keine Bibliik -> fällig.
        self.due = _sample("NGS-LP-DUE", with_isolation=True)
        # Nur geschnitten -> nicht fällig (Isolierung fehlt).
        self.needs_iso = _sample("NGS-LP-NOISO", with_isolation=False)
        # Bereits Bibliik -> nicht mehr fällig.
        self.done = _sample("NGS-LP-DONE", with_isolation=True)
        LibraryPrep.objects.create(
            sample=self.done, step_date=date(2026, 6, 4), initials=self.emp,
            nucleic_acid_type=ProcessStep.NucleicAcid.DNA, run=self.run,
            index_i7="BC N701", index_i5="BC S502",
            conc_quantus=Decimal("12.30"), conc_tapestation=Decimal("11.80"),
            fragment_length_bp=320, dna_volume_ul=Decimal("8.00"),
            h2o_volume_ul=Decimal("12.00"), input_ng=Decimal("100.00"))

    def _valid_post(self, **overrides):
        data = {
            "step_date": "2026-06-10", "initials": self.emp.pk,
            "nucleic_acid_type": "DNA", "run": self.run.pk,
            "index_i7": "BC N702", "index_i5": "BC S503",
            "conc_quantus": "10.50", "conc_tapestation": "9.80",
            "fragment_length_bp": "300", "input_ng": "90.00",
            "dna_volume_ul": "7.00", "h2o_volume_ul": "13.00",
        }
        data.update(overrides)
        return data

    def test_hub_marks_library_prep_station_ready(self):
        response = self.client.get(reverse("frontend:workflow"))
        self.assertContains(response, reverse("frontend:station_library_prep"))

    def test_station_lists_only_due_samples(self):
        response = self.client.get(reverse("frontend:station_library_prep"))
        self.assertContains(response, "NGS-LP-DUE")
        self.assertNotContains(response, "NGS-LP-NOISO")   # Isolierung fehlt
        self.assertNotContains(response, "NGS-LP-DONE")    # bereits erfasst

    def test_form_renders_library_prep_fields(self):
        response = self.client.get(reverse("frontend:library_prep_create", args=[self.due.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Index i7")
        self.assertContains(response, "Fragmentlänge")
        self.assertContains(response, "RUN1")             # Lauf-Option

    def test_post_creates_library_prep(self):
        response = self.client.post(
            reverse("frontend:library_prep_create", args=[self.due.pk]), self._valid_post())
        self.assertRedirects(response, reverse("frontend:station_library_prep"))
        lp = self.due.process_steps.get(step_type=ProcessStep.StepType.LIBRARY_PREP)
        self.assertEqual(lp.libraryprep.run_id, "RUN1")
        self.assertEqual(lp.libraryprep.index_i7, "BC N702")
        self.assertEqual(lp.nucleic_acid_type, "DNA")

    def test_post_rejects_negative_concentration(self):
        response = self.client.post(
            reverse("frontend:library_prep_create", args=[self.due.pk]),
            self._valid_post(conc_quantus="-1"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            self.due.process_steps.filter(step_type=ProcessStep.StepType.LIBRARY_PREP).exists())

    def test_requires_isolation_first(self):
        response = self.client.get(
            reverse("frontend:library_prep_create", args=[self.needs_iso.pk]))
        self.assertRedirects(response, reverse("frontend:station_library_prep"))
        self.assertFalse(
            self.needs_iso.process_steps.filter(
                step_type=ProcessStep.StepType.LIBRARY_PREP).exists())

    def _add_rna_library_prep(self, sample):
        LibraryPrep.objects.create(
            sample=sample, step_date=date(2026, 6, 5), initials=self.emp,
            nucleic_acid_type=ProcessStep.NucleicAcid.RNA, run=self.run,
            index_i7="BC N702", index_i5="BC S503",
            conc_quantus=Decimal("11.00"), conc_tapestation=Decimal("10.50"),
            fragment_length_bp=300, dna_volume_ul=Decimal("7.00"),
            h2o_volume_ul=Decimal("13.00"), input_ng=Decimal("90.00"))

    def test_second_nat_can_be_recorded(self):
        # self.done hat bereits DNA -> RNA-Bibliik ergänzbar.
        response = self.client.post(
            reverse("frontend:library_prep_create", args=[self.done.pk]),
            self._valid_post(nucleic_acid_type="RNA"))
        self.assertRedirects(response, reverse("frontend:station_library_prep"))
        nats = set(self.done.process_steps.filter(
            step_type=ProcessStep.StepType.LIBRARY_PREP).values_list(
                "nucleic_acid_type", flat=True))
        self.assertEqual(nats, {"DNA", "RNA"})

    def test_duplicate_nat_is_rejected(self):
        response = self.client.post(
            reverse("frontend:library_prep_create", args=[self.done.pk]),
            self._valid_post(nucleic_acid_type="DNA"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.done.process_steps.filter(
                step_type=ProcessStep.StepType.LIBRARY_PREP).count(), 1)

    def test_both_nats_recorded_redirects(self):
        self._add_rna_library_prep(self.done)
        response = self.client.get(reverse("frontend:library_prep_create", args=[self.done.pk]))
        self.assertRedirects(response, reverse("frontend:station_library_prep"))

    def test_calculator_prefills_volumes_without_saving(self):
        # input_ng / Konzentration = 200 / 8 = 25.00; Zielvolumen − DNA = 40 − 25 = 15.00.
        response = self.client.post(
            reverse("frontend:library_prep_create", args=[self.due.pk]),
            {"action": "calc", "calc_concentration": "8",
             "calc_input_ng": "200", "calc_target_volume": "40"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="dna_volume_ul"')
        self.assertContains(response, 'value="25.00"')   # DNA-Volumen
        self.assertContains(response, 'value="15.00"')   # H2O-Volumen
        # Vorschau speichert nichts.
        self.assertFalse(
            self.due.process_steps.filter(
                step_type=ProcessStep.StepType.LIBRARY_PREP).exists())

    def test_calculator_warns_on_invalid_input(self):
        # Konzentration 0 -> keine Berechnung, Hinweis statt Division durch null.
        response = self.client.post(
            reverse("frontend:library_prep_create", args=[self.due.pk]),
            {"action": "calc", "calc_concentration": "0",
             "calc_input_ng": "200", "calc_target_volume": "40"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            self.due.process_steps.filter(
                step_type=ProcessStep.StepType.LIBRARY_PREP).exists())

    def _make_lot(self, lot_id="LOT-LP", unit="rxn"):
        reagent = Reagent.objects.create(
            article_number="ART-" + lot_id, reagent_name="Library Kit",
            unit=unit, current_stock=10, minimum_stock=1)
        return ReagentLot.objects.create(
            lot_id=lot_id, article=reagent,
            received_date=date(2026, 5, 1), expiry_date=date(2027, 5, 1))

    def test_form_renders_reagent_usage_section(self):
        self._make_lot()
        response = self.client.get(reverse("frontend:library_prep_create", args=[self.due.pk]))
        self.assertContains(response, "Reagenzienverbrauch")
        self.assertContains(response, "Library Kit")            # Charge-Option
        self.assertContains(response, 'name="usage_lot_0"')

    def test_post_creates_library_prep_with_reagent_usage(self):
        lot = self._make_lot(unit="rxn")
        response = self.client.post(
            reverse("frontend:library_prep_create", args=[self.due.pk]),
            self._valid_post(usage_lot_0=lot.pk, usage_qty_0="1.00"))
        self.assertRedirects(response, reverse("frontend:station_library_prep"))
        lp = self.due.process_steps.get(step_type=ProcessStep.StepType.LIBRARY_PREP)
        usage = lp.reagent_usages.get()
        self.assertEqual(usage.lot_id, lot.pk)
        self.assertEqual(usage.quantity_used, Decimal("1.00"))
        self.assertEqual(usage.unit, "rxn")                     # Einheit aus dem Reagenz

    def test_selected_lot_without_quantity_is_rejected_atomically(self):
        lot = self._make_lot()
        response = self.client.post(
            reverse("frontend:library_prep_create", args=[self.due.pk]),
            self._valid_post(usage_lot_0=lot.pk, usage_qty_0=""))
        self.assertEqual(response.status_code, 200)
        # Weder Schritt noch Verbrauch werden angelegt.
        self.assertFalse(
            self.due.process_steps.filter(
                step_type=ProcessStep.StepType.LIBRARY_PREP).exists())
        self.assertEqual(UsesReagent.objects.count(), 0)

    def test_form_renders_gender_check_section(self):
        response = self.client.get(reverse("frontend:library_prep_create", args=[self.due.pk]))
        self.assertContains(response, "Geschlechtskontrolle")
        self.assertContains(response, 'name="gender_check_date"')

    def test_post_saves_gender_check_and_shows_it(self):
        response = self.client.post(
            reverse("frontend:library_prep_create", args=[self.due.pk]),
            self._valid_post(gender_check_date="2026-06-11", gender_check_initials=self.emp.pk))
        self.assertRedirects(response, reverse("frontend:station_library_prep"))
        lp = self.due.process_steps.get(
            step_type=ProcessStep.StepType.LIBRARY_PREP).libraryprep
        self.assertEqual(lp.gender_check_date, date(2026, 6, 11))
        self.assertEqual(lp.gender_check_initials_id, self.emp.pk)
        # Erfasste Kontrolle erscheint in der Detailansicht.
        detail = self.client.get(reverse("frontend:sample_detail", args=[self.due.pk]))
        self.assertContains(detail, "Geschlechtskontrolle")

    def test_gender_check_requires_both_date_and_operator(self):
        response = self.client.post(
            reverse("frontend:library_prep_create", args=[self.due.pk]),
            self._valid_post(gender_check_date="2026-06-11"))   # ohne Bearbeiter
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            self.due.process_steps.filter(
                step_type=ProcessStep.StepType.LIBRARY_PREP).exists())


class WorkflowLibraryPrepBatchTests(TestCase):
    """Sammelerfassung der Bibliotheksdaten (Bereich 1): mehrere Proben, Modus-Logik."""

    def setUp(self):
        self.emp = Employee.objects.create(initials="EF", last_name="Fiktiv", first_name="Erika")
        self.diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        self.pat = Patient.objects.create(
            patient_id="PLB", last_name="Testfall", first_name="Max", birth_date=date(1970, 2, 2))
        device = Device.objects.create(inventory_number="DEVB", device_name="NextSeq 550")
        self.run = SequencingRun.objects.create(
            run_id="RUNB", run_date=date(2026, 6, 1), device=device)
        self.panel = Panel.objects.create(panel_name="TSO500")

        def _due(internal_id, conc="12.00"):
            s = Sample.objects.create(
                hist_sample_id="H-" + internal_id, internal_id=internal_id,
                entry_date=date(2026, 6, 1), material_type="FFPE",
                tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)
            Sectioning.objects.create(
                sample=s, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)
            Isolation.objects.create(
                sample=s, step_date=date(2026, 6, 3), initials=self.emp,
                nucleic_acid_type=ProcessStep.NucleicAcid.DNA,
                concentration=Decimal(conc), negative_control_ltb=True)
            return s

        self.a = _due("NGS-LPB-A")
        self.b = _due("NGS-LPB-B")
        self.hi = _due("NGS-LPB-HI", conc="55.00")   # hohe Konzentration -> Verdünnung
        self.lo = _due("NGS-LPB-LO", conc="2.00")    # niedrige Konzentration -> Cap 20 µl
        # Nur geschnitten -> keine Isolierung -> nicht fällig.
        self.fresh = Sample.objects.create(
            hist_sample_id="H-LPB-F", internal_id="NGS-LPB-F",
            entry_date=date(2026, 6, 1), material_type="FFPE",
            tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)
        Sectioning.objects.create(
            sample=self.fresh, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)

    def _row(self, sample, **fields):
        return {"%s_%s" % (key, sample.pk): value for key, value in fields.items()}

    def test_worklist_is_multiselect_form(self):
        response = self.client.get(reverse("frontend:station_library_prep"))
        self.assertContains(response, reverse("frontend:library_prep_batch"))
        self.assertContains(response, 'name="samples"')

    def test_batch_display_lists_selected_samples(self):
        response = self.client.post(
            reverse("frontend:library_prep_batch"), {"samples": [self.a.pk, self.b.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NGS-LPB-A")
        self.assertContains(response, 'name="i7_%s"' % self.a.pk)
        self.assertContains(response, 'name="dna_quantus_%s"' % self.b.pk)
        self.assertContains(response, "12,00")   # Start DNA aus Isolierung

    def test_empty_selection_redirects(self):
        response = self.client.post(reverse("frontend:library_prep_batch"), {"samples": []})
        self.assertRedirects(response, reverse("frontend:station_library_prep"))

    def test_targeted_dna_creates_only_dna_step(self):
        data = {"action": "save", "samples": [self.a.pk],
                "step_date": "2026-06-10", "initials": self.emp.pk, "run": self.run.pk,
                "library_mode": "TARGETED_DNA", "upcr_spec": "UPCR-1"}
        data.update(self._row(self.a, panel=self.panel.pk, i7="BC N701", i5="BC S502",
                               dna_quantus="10.50", dna_tapestation="9.80", dna_fraglen="300",
                               comment="ok"))
        response = self.client.post(reverse("frontend:library_prep_batch"), data)
        self.assertRedirects(
            response,
            "%s?ids=%s" % (reverse("frontend:library_prep_batch_done"), self.a.pk))
        steps = self.a.process_steps.filter(step_type=ProcessStep.StepType.LIBRARY_PREP)
        self.assertEqual([s.nucleic_acid_type for s in steps], ["DNA"])
        lp = steps.get().libraryprep
        self.assertEqual(lp.library_mode, "TARGETED_DNA")
        self.assertEqual(lp.panel_id, self.panel.pk)
        self.assertEqual(lp.conc_quantus, Decimal("10.50"))
        self.assertEqual(lp.upcr_spec, "UPCR-1")
        self.assertIsNone(lp.input_ng)   # Bereich 2 folgt später

    def test_multimodal_creates_dna_and_rna_steps(self):
        data = {"action": "save", "samples": [self.a.pk],
                "step_date": "2026-06-10", "initials": self.emp.pk, "run": self.run.pk,
                "library_mode": "MULTIMODAL", "dna_run_spec": "D-spec", "rna_run_spec": "R-spec"}
        data.update(self._row(self.a, panel=self.panel.pk, i7="BC N701", i5="BC S502",
                               dna_quantus="10.50", dna_tapestation="9.80", dna_fraglen="300",
                               rna_quantus="8.20", rna_tapestation="7.90", rna_fraglen="250",
                               comment="ok"))
        response = self.client.post(reverse("frontend:library_prep_batch"), data)
        self.assertEqual(response.status_code, 302)
        steps = {s.nucleic_acid_type: s.libraryprep for s in
                 self.a.process_steps.filter(step_type=ProcessStep.StepType.LIBRARY_PREP)}
        self.assertEqual(set(steps), {"DNA", "RNA"})
        self.assertEqual(steps["DNA"].conc_quantus, Decimal("10.50"))
        self.assertEqual(steps["DNA"].run_spec, "D-spec")
        self.assertEqual(steps["RNA"].conc_quantus, Decimal("8.20"))
        self.assertEqual(steps["RNA"].run_spec, "R-spec")

    def test_batch_save_is_atomic_on_error(self):
        # Probe b ohne Quantus -> gesamte Sammelerfassung schlägt fehl.
        data = {"action": "save", "samples": [self.a.pk, self.b.pk],
                "step_date": "2026-06-10", "initials": self.emp.pk, "run": self.run.pk,
                "library_mode": "TARGETED_DNA"}
        data.update(self._row(self.a, i7="BC N701", i5="BC S502",
                               dna_quantus="10.50", dna_tapestation="9.80", dna_fraglen="300"))
        data.update(self._row(self.b, i7="BC N702", i5="BC S503",
                               dna_quantus="", dna_tapestation="9.80", dna_fraglen="300"))
        response = self.client.post(reverse("frontend:library_prep_batch"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            ProcessStep.objects.filter(step_type=ProcessStep.StepType.LIBRARY_PREP).exists())

    def test_missing_run_is_rejected(self):
        data = {"action": "save", "samples": [self.a.pk],
                "step_date": "2026-06-10", "initials": self.emp.pk, "run": "",
                "library_mode": "TARGETED_DNA"}
        data.update(self._row(self.a, i7="BC N701", i5="BC S502",
                               dna_quantus="10.50", dna_tapestation="9.80", dna_fraglen="300"))
        response = self.client.post(reverse("frontend:library_prep_batch"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            ProcessStep.objects.filter(step_type=ProcessStep.StepType.LIBRARY_PREP).exists())

    def test_batch_ignores_non_due_samples(self):
        response = self.client.post(
            reverse("frontend:library_prep_batch"), {"samples": [self.a.pk, self.fresh.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NGS-LPB-A")
        self.assertNotContains(response, "NGS-LPB-F")

    def test_overview_lists_recorded_samples(self):
        LibraryPrep.objects.create(
            sample=self.a, step_date=date(2026, 6, 10), initials=self.emp, run=self.run,
            nucleic_acid_type=ProcessStep.NucleicAcid.DNA, panel=self.panel,
            library_mode="TARGETED_DNA", index_i7="BC N701", index_i5="BC S502",
            conc_quantus=Decimal("10.50"), conc_tapestation=Decimal("9.80"),
            fragment_length_bp=300)
        response = self.client.get(
            reverse("frontend:library_prep_batch_done") + "?ids=%s" % self.a.pk)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NGS-LPB-A")
        self.assertContains(response, "TSO500")          # Panel
        self.assertContains(response, "Targeted DNA")    # Modus-Label

    # --- Bereich 2: Input-Rechner ---

    def test_calculator_prefills_values_without_saving(self):
        # Targeted DNA: Ziel-Input 50 ng, Endvolumen 16,5 µl; Start-DNA 12 ng/µl.
        # DNA µl = 50/12 = 4,17; H2O = 16,5 − 4,17 = 12,33.
        response = self.client.post(
            reverse("frontend:library_prep_batch"),
            {"action": "calc", "samples": [self.a.pk], "library_mode": "TARGETED_DNA"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="4.17"')    # DNA µl
        self.assertContains(response, 'value="12.33"')   # H2O µl
        self.assertContains(response, 'value="50.00"')   # Input DNA ng
        self.assertFalse(
            ProcessStep.objects.filter(step_type=ProcessStep.StepType.LIBRARY_PREP).exists())

    def test_calculator_suggests_dilution_for_high_concentration(self):
        # 55 ng/µl > 50 und DNA-Volumen 0,91 µl < 1 -> 1:10 vorschlagen (9,09 µl).
        response = self.client.post(
            reverse("frontend:library_prep_batch"),
            {"action": "calc", "samples": [self.hi.pk], "library_mode": "TARGETED_DNA"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="dilution_%s"' % self.hi.pk)
        self.assertContains(response, 'value="9.09"')        # DNA µl nach 1:10
        self.assertContains(response, "vorgeschlagen")       # Hinweis-Message

    def test_calculator_caps_dna_at_20ul_for_low_concentration(self):
        # 2 ng/µl: DNA µl = 50/2 = 25 > Endvolumen -> auf 20 µl gekappt, Input = 40 ng.
        response = self.client.post(
            reverse("frontend:library_prep_batch"),
            {"action": "calc", "samples": [self.lo.pk], "library_mode": "TARGETED_DNA"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="20.00"')   # DNA µl gekappt
        self.assertContains(response, 'value="40.00"')   # Input = 20 × 2
        self.assertContains(response, 'value="0.00"')    # H2O µl

    def test_calculator_requires_mode(self):
        response = self.client.post(
            reverse("frontend:library_prep_batch"),
            {"action": "calc", "samples": [self.a.pk]})   # ohne Modus
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "zuerst einen Modus")   # Hinweis-Message

    def test_save_stores_calculated_volumes(self):
        data = {"action": "save", "samples": [self.hi.pk],
                "step_date": "2026-06-10", "initials": self.emp.pk, "run": self.run.pk,
                "library_mode": "TARGETED_DNA"}
        data.update(self._row(self.hi, i7="BC N701", i5="BC S502",
                              dna_quantus="10.50", dna_tapestation="9.80", dna_fraglen="300",
                              dilution="10", dna_ul="9.09", h2o_ul="7.41", input_ng="50.00"))
        response = self.client.post(reverse("frontend:library_prep_batch"), data)
        self.assertEqual(response.status_code, 302)
        lp = self.hi.process_steps.get(
            step_type=ProcessStep.StepType.LIBRARY_PREP).libraryprep
        self.assertEqual(lp.input_ng, Decimal("50.00"))
        self.assertEqual(lp.dna_volume_ul, Decimal("9.09"))
        self.assertEqual(lp.h2o_volume_ul, Decimal("7.41"))
        self.assertEqual(lp.dilution_remark, "1:10")

    # --- Stationsweiter Materialverbrauch ---

    def _make_lot(self, lot_id="LOT-LP", unit="µl"):
        reagent = Reagent.objects.create(
            article_number="ART-" + lot_id, reagent_name="Library Kit",
            unit=unit, current_stock=10, minimum_stock=1)
        return ReagentLot.objects.create(
            lot_id=lot_id, article=reagent,
            received_date=date(2026, 5, 1), expiry_date=date(2027, 5, 1))

    def test_station_usage_recorded_and_shown_in_overview(self):
        lot = self._make_lot(unit="µl")
        data = {"action": "save", "samples": [self.a.pk],
                "step_date": "2026-06-10", "initials": self.emp.pk, "run": self.run.pk,
                "library_mode": "TARGETED_DNA",
                "usage_lot_0": lot.pk, "usage_qty_0": "12.00"}
        data.update(self._row(self.a, i7="BC N701", i5="BC S502",
                              dna_quantus="10.50", dna_tapestation="9.80", dna_fraglen="300"))
        response = self.client.post(reverse("frontend:library_prep_batch"), data)
        run = StationRun.objects.get()
        self.assertEqual(run.step_type, ProcessStep.StepType.LIBRARY_PREP)
        self.assertEqual(run.run_date, date(2026, 6, 10))
        usage = StationReagentUsage.objects.get()
        self.assertEqual(usage.lot_id, lot.pk)
        self.assertEqual(usage.quantity_used, Decimal("12.00"))
        # Übersicht (?run=) zeigt den Stationsverbrauch.
        done = self.client.get(response.url)
        self.assertContains(done, "Library Kit")
        self.assertContains(done, "12,00")

    def test_usage_without_quantity_blocks_save_atomically(self):
        lot = self._make_lot()
        data = {"action": "save", "samples": [self.a.pk],
                "step_date": "2026-06-10", "initials": self.emp.pk, "run": self.run.pk,
                "library_mode": "TARGETED_DNA",
                "usage_lot_0": lot.pk, "usage_qty_0": ""}
        data.update(self._row(self.a, i7="BC N701", i5="BC S502",
                              dna_quantus="10.50", dna_tapestation="9.80", dna_fraglen="300"))
        response = self.client.post(reverse("frontend:library_prep_batch"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            ProcessStep.objects.filter(step_type=ProcessStep.StepType.LIBRARY_PREP).exists())
        self.assertFalse(StationRun.objects.exists())


class WorkflowSequencingTests(TestCase):
    def setUp(self):
        self.emp = Employee.objects.create(initials="AB", last_name="Beispiel", first_name="Anna")
        self.diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        self.pat = Patient.objects.create(
            patient_id="P1", last_name="Mustermann", first_name="Erika", birth_date=date(1980, 1, 1))
        device = Device.objects.create(inventory_number="DEV1", device_name="NextSeq 550")
        self.run = SequencingRun.objects.create(
            run_id="RUN1", run_date=date(2026, 6, 1), device=device)

        def _sample(internal_id, with_library_prep):
            s = Sample.objects.create(
                hist_sample_id="H-" + internal_id, internal_id=internal_id,
                entry_date=date(2026, 6, 1), material_type="FFPE",
                tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)
            Sectioning.objects.create(
                sample=s, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)
            Isolation.objects.create(
                sample=s, step_date=date(2026, 6, 3), initials=self.emp,
                nucleic_acid_type=ProcessStep.NucleicAcid.DNA,
                concentration=Decimal("12.00"), negative_control_ltb=True)
            if with_library_prep:
                LibraryPrep.objects.create(
                    sample=s, step_date=date(2026, 6, 4), initials=self.emp,
                    nucleic_acid_type=ProcessStep.NucleicAcid.DNA, run=self.run,
                    index_i7="BC N701", index_i5="BC S502",
                    conc_quantus=Decimal("12.30"), conc_tapestation=Decimal("11.80"),
                    fragment_length_bp=320, dna_volume_ul=Decimal("8.00"),
                    h2o_volume_ul=Decimal("12.00"), input_ng=Decimal("100.00"))
            return s

        # Bibliik erfasst, aber noch keine Beladung -> fällig.
        self.due = _sample("NGS-SQ-DUE", with_library_prep=True)
        # Nur bis Isolierung -> nicht fällig (Bibliik fehlt).
        self.needs_lp = _sample("NGS-SQ-NOLP", with_library_prep=False)
        # Bereits beladen -> nicht mehr fällig (= abgeschlossen).
        self.done = _sample("NGS-SQ-DONE", with_library_prep=True)
        SequencingLoading.objects.create(
            sample=self.done, step_date=date(2026, 6, 5), initials=self.emp,
            nucleic_acid_type=ProcessStep.NucleicAcid.DNA,
            measured_conc_qubit=Decimal("10.50"), dilution_factor=Decimal("2.00"),
            sample_conc=Decimal("5.25"), estimated_library_size_bp=350,
            molarity_nm=Decimal("4.00"), final_4nm=Decimal("4.00"),
            library_ul=Decimal("10.00"), reads=5000000)

    def _valid_post(self, **overrides):
        data = {
            "step_date": "2026-06-12", "initials": self.emp.pk, "nucleic_acid_type": "DNA",
            "measured_conc_qubit": "9.80", "dilution_factor": "2.00", "sample_conc": "4.90",
            "estimated_library_size_bp": "340", "molarity_nm": "4.00", "final_4nm": "4.00",
            "library_ul": "10.00", "reads": "4500000",
        }
        data.update(overrides)
        return data

    def test_hub_marks_sequencing_station_ready(self):
        response = self.client.get(reverse("frontend:workflow"))
        self.assertContains(response, reverse("frontend:station_sequencing"))

    def test_station_lists_only_due_samples(self):
        response = self.client.get(reverse("frontend:station_sequencing"))
        self.assertContains(response, "NGS-SQ-DUE")
        self.assertNotContains(response, "NGS-SQ-NOLP")   # Bibliik fehlt
        self.assertNotContains(response, "NGS-SQ-DONE")   # bereits beladen

    def test_form_renders_sequencing_fields(self):
        response = self.client.get(reverse("frontend:sequencing_create", args=[self.due.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Reads")
        self.assertContains(response, "Molarität")

    def test_post_creates_sequencing_and_completes_sample(self):
        response = self.client.post(
            reverse("frontend:sequencing_create", args=[self.due.pk]), self._valid_post())
        self.assertRedirects(response, reverse("frontend:station_sequencing"))
        sl = self.due.process_steps.get(step_type=ProcessStep.StepType.SEQUENCING_LOADING)
        self.assertEqual(sl.sequencingloading.reads, 4500000)
        # Mit erfasster Beladung gilt die Probe als abgeschlossen.
        detail = self.client.get(reverse("frontend:sample_detail", args=[self.due.pk]))
        self.assertContains(detail, "Abgeschlossen")

    def test_post_rejects_negative_value(self):
        response = self.client.post(
            reverse("frontend:sequencing_create", args=[self.due.pk]),
            self._valid_post(molarity_nm="-1"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            self.due.process_steps.filter(
                step_type=ProcessStep.StepType.SEQUENCING_LOADING).exists())

    def test_requires_library_prep_first(self):
        response = self.client.get(
            reverse("frontend:sequencing_create", args=[self.needs_lp.pk]))
        self.assertRedirects(response, reverse("frontend:station_sequencing"))
        self.assertFalse(
            self.needs_lp.process_steps.filter(
                step_type=ProcessStep.StepType.SEQUENCING_LOADING).exists())

    def _add_rna_loading(self, sample):
        SequencingLoading.objects.create(
            sample=sample, step_date=date(2026, 6, 6), initials=self.emp,
            nucleic_acid_type=ProcessStep.NucleicAcid.RNA,
            measured_conc_qubit=Decimal("9.00"), dilution_factor=Decimal("2.00"),
            sample_conc=Decimal("4.50"), estimated_library_size_bp=340,
            molarity_nm=Decimal("4.00"), final_4nm=Decimal("4.00"),
            library_ul=Decimal("10.00"), reads=4000000)

    def test_second_nat_can_be_recorded(self):
        response = self.client.post(
            reverse("frontend:sequencing_create", args=[self.done.pk]),
            self._valid_post(nucleic_acid_type="RNA"))
        self.assertRedirects(response, reverse("frontend:station_sequencing"))
        nats = set(self.done.process_steps.filter(
            step_type=ProcessStep.StepType.SEQUENCING_LOADING).values_list(
                "nucleic_acid_type", flat=True))
        self.assertEqual(nats, {"DNA", "RNA"})

    def test_duplicate_nat_is_rejected(self):
        response = self.client.post(
            reverse("frontend:sequencing_create", args=[self.done.pk]),
            self._valid_post(nucleic_acid_type="DNA"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.done.process_steps.filter(
                step_type=ProcessStep.StepType.SEQUENCING_LOADING).count(), 1)

    def test_both_nats_recorded_redirects(self):
        self._add_rna_loading(self.done)
        response = self.client.get(reverse("frontend:sequencing_create", args=[self.done.pk]))
        self.assertRedirects(response, reverse("frontend:station_sequencing"))

    def _make_lot(self, lot_id="LOT-SQ", unit="µl"):
        reagent = Reagent.objects.create(
            article_number="ART-" + lot_id, reagent_name="Sequencing Kit",
            unit=unit, current_stock=10, minimum_stock=1)
        return ReagentLot.objects.create(
            lot_id=lot_id, article=reagent,
            received_date=date(2026, 5, 1), expiry_date=date(2027, 5, 1))

    def test_form_renders_reagent_usage_section(self):
        self._make_lot()
        response = self.client.get(reverse("frontend:sequencing_create", args=[self.due.pk]))
        self.assertContains(response, "Reagenzienverbrauch")
        self.assertContains(response, "Sequencing Kit")        # Charge-Option
        self.assertContains(response, 'name="usage_lot_0"')

    def test_post_creates_sequencing_with_reagent_usage(self):
        lot = self._make_lot(unit="µl")
        response = self.client.post(
            reverse("frontend:sequencing_create", args=[self.due.pk]),
            self._valid_post(usage_lot_0=lot.pk, usage_qty_0="3.00"))
        self.assertRedirects(response, reverse("frontend:station_sequencing"))
        sl = self.due.process_steps.get(step_type=ProcessStep.StepType.SEQUENCING_LOADING)
        usage = sl.reagent_usages.get()
        self.assertEqual(usage.lot_id, lot.pk)
        self.assertEqual(usage.quantity_used, Decimal("3.00"))
        self.assertEqual(usage.unit, "µl")                     # Einheit aus dem Reagenz

    def test_selected_lot_without_quantity_is_rejected_atomically(self):
        lot = self._make_lot()
        response = self.client.post(
            reverse("frontend:sequencing_create", args=[self.due.pk]),
            self._valid_post(usage_lot_0=lot.pk, usage_qty_0=""))
        self.assertEqual(response.status_code, 200)
        # Weder Schritt noch Verbrauch werden angelegt.
        self.assertFalse(
            self.due.process_steps.filter(
                step_type=ProcessStep.StepType.SEQUENCING_LOADING).exists())
        self.assertEqual(UsesReagent.objects.count(), 0)


class WorkflowSequencingBatchTests(TestCase):
    """Sammelerfassung der Sequenzierbeladung: alle fälligen Proben gemeinsam."""

    def setUp(self):
        self.emp = Employee.objects.create(initials="SB", last_name="Blindtext", first_name="Sara")
        self.diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        self.pat = Patient.objects.create(
            patient_id="PSB", last_name="Demo", first_name="Otto", birth_date=date(1975, 3, 3))
        device = Device.objects.create(inventory_number="DEVS", device_name="NovaSeq")
        self.run = SequencingRun.objects.create(
            run_id="RUNS", run_date=date(2026, 6, 1), device=device)

        def _due(internal_id, with_library_prep=True):
            s = Sample.objects.create(
                hist_sample_id="H-" + internal_id, internal_id=internal_id,
                entry_date=date(2026, 6, 1), material_type="FFPE",
                tumor_content=Decimal("40"), patient=self.pat, diagnosis=self.diag)
            Sectioning.objects.create(
                sample=s, step_date=date(2026, 6, 2), initials=self.emp, section_count=4)
            Isolation.objects.create(
                sample=s, step_date=date(2026, 6, 3), initials=self.emp,
                nucleic_acid_type=ProcessStep.NucleicAcid.DNA,
                concentration=Decimal("12.00"), negative_control_ltb=True)
            if with_library_prep:
                LibraryPrep.objects.create(
                    sample=s, step_date=date(2026, 6, 4), initials=self.emp,
                    nucleic_acid_type=ProcessStep.NucleicAcid.DNA, run=self.run,
                    index_i7="BC N701", index_i5="BC S502",
                    conc_quantus=Decimal("12.30"), conc_tapestation=Decimal("11.80"),
                    fragment_length_bp=320)
            return s

        self.a = _due("NGS-SQB-A")
        self.b = _due("NGS-SQB-B")
        # Nur bis Isolierung -> nicht fällig (Bibliothek fehlt).
        self.needs_lp = _due("NGS-SQB-NOLP", with_library_prep=False)

    def _row(self, sample, **fields):
        return {"%s_%s" % (key, sample.pk): value for key, value in fields.items()}

    def _valid_row(self, sample, reads="4000000"):
        return self._row(
            sample, measured_conc_qubit="10.00", dilution_factor="2.00",
            estimated_library_size_bp="340", molarity_nm="4.00", final_4nm="4.00",
            library_ul="10.00", reads=reads)

    def test_station_loads_all_due_samples(self):
        response = self.client.get(reverse("frontend:station_sequencing"))
        self.assertContains(response, reverse("frontend:sequencing_batch"))
        self.assertContains(response, 'name="samples"')
        self.assertContains(response, "NGS-SQB-A")
        self.assertContains(response, "RUNS")               # Lauf aus Library-Prep
        self.assertNotContains(response, "NGS-SQB-NOLP")    # nicht fällig

    def test_batch_display_lists_samples(self):
        response = self.client.post(
            reverse("frontend:sequencing_batch"), {"samples": [self.a.pk, self.b.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NGS-SQB-A")
        self.assertContains(response, 'name="measured_conc_qubit_%s"' % self.a.pk)
        self.assertContains(response, 'name="reads_%s"' % self.b.pk)

    def test_empty_selection_redirects(self):
        response = self.client.post(reverse("frontend:sequencing_batch"), {"samples": []})
        self.assertRedirects(response, reverse("frontend:station_sequencing"))

    def test_calculator_computes_sample_conc_and_reads_sum(self):
        data = {"action": "calc", "samples": [self.a.pk, self.b.pk]}
        data.update(self._valid_row(self.a, reads="4000000"))
        data.update(self._valid_row(self.b, reads="6000000"))
        response = self.client.post(reverse("frontend:sequencing_batch"), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "20.00")       # sample conc. = 10 × 2
        self.assertContains(response, "10000000")    # Summe aller Reads
        self.assertFalse(
            ProcessStep.objects.filter(
                step_type=ProcessStep.StepType.SEQUENCING_LOADING).exists())

    def test_save_creates_one_step_per_sample(self):
        data = {"action": "save", "samples": [self.a.pk, self.b.pk],
                "step_date": "2026-06-12", "initials": self.emp.pk,
                "ffpe_bp": "200", "ccfna_bp": "150"}
        data.update(self._valid_row(self.a))
        data.update(self._valid_row(self.b))
        response = self.client.post(reverse("frontend:sequencing_batch"), data)
        self.assertRedirects(
            response, "%s?ids=%s,%s" % (
                reverse("frontend:sequencing_batch_done"), self.a.pk, self.b.pk))
        step = self.a.process_steps.get(step_type=ProcessStep.StepType.SEQUENCING_LOADING)
        self.assertEqual(step.nucleic_acid_type, ProcessStep.NucleicAcid.NONE)
        sl = step.sequencingloading
        self.assertEqual(sl.sample_conc, Decimal("20.00"))    # berechnet
        self.assertEqual(sl.ffpe_bp, 200)
        self.assertEqual(sl.ccfna_bp, 150)
        self.assertEqual(sl.reads, 4000000)

    def test_saved_sample_is_completed(self):
        data = {"action": "save", "samples": [self.a.pk],
                "step_date": "2026-06-12", "initials": self.emp.pk}
        data.update(self._valid_row(self.a))
        self.client.post(reverse("frontend:sequencing_batch"), data)
        detail = self.client.get(reverse("frontend:sample_detail", args=[self.a.pk]))
        self.assertContains(detail, "Abgeschlossen")

    def test_batch_save_is_atomic_on_error(self):
        # Probe b ohne Reads -> gesamte Sammelerfassung schlägt fehl.
        data = {"action": "save", "samples": [self.a.pk, self.b.pk],
                "step_date": "2026-06-12", "initials": self.emp.pk}
        data.update(self._valid_row(self.a))
        data.update(self._valid_row(self.b, reads=""))
        response = self.client.post(reverse("frontend:sequencing_batch"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            ProcessStep.objects.filter(
                step_type=ProcessStep.StepType.SEQUENCING_LOADING).exists())

    def test_missing_initials_is_rejected(self):
        data = {"action": "save", "samples": [self.a.pk],
                "step_date": "2026-06-12", "initials": ""}
        data.update(self._valid_row(self.a))
        response = self.client.post(reverse("frontend:sequencing_batch"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            ProcessStep.objects.filter(
                step_type=ProcessStep.StepType.SEQUENCING_LOADING).exists())

    def test_batch_ignores_non_due_samples(self):
        response = self.client.post(
            reverse("frontend:sequencing_batch"), {"samples": [self.a.pk, self.needs_lp.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NGS-SQB-A")
        self.assertNotContains(response, "NGS-SQB-NOLP")

    def test_overview_lists_recorded_samples(self):
        SequencingLoading.objects.create(
            sample=self.a, step_date=date(2026, 6, 12), initials=self.emp,
            nucleic_acid_type=ProcessStep.NucleicAcid.NONE,
            measured_conc_qubit=Decimal("10.00"), dilution_factor=Decimal("2.00"),
            sample_conc=Decimal("20.00"), estimated_library_size_bp=340,
            molarity_nm=Decimal("4.00"), final_4nm=Decimal("4.00"),
            library_ul=Decimal("10.00"), reads=4000000)
        response = self.client.get(
            reverse("frontend:sequencing_batch_done") + "?ids=%s" % self.a.pk)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NGS-SQB-A")
        self.assertContains(response, "20,00")       # sample conc. (deutsch lokalisiert)
        self.assertContains(response, "4000000")     # Reads

    # --- Stationsweiter Materialverbrauch ---

    def _make_lot(self, lot_id="LOT-SQB", unit="µl"):
        reagent = Reagent.objects.create(
            article_number="ART-" + lot_id, reagent_name="Sequencing Kit",
            unit=unit, current_stock=10, minimum_stock=1)
        return ReagentLot.objects.create(
            lot_id=lot_id, article=reagent,
            received_date=date(2026, 5, 1), expiry_date=date(2027, 5, 1))

    def test_station_usage_recorded_and_shown_in_overview(self):
        lot = self._make_lot(unit="µl")
        data = {"action": "save", "samples": [self.a.pk],
                "step_date": "2026-06-12", "initials": self.emp.pk,
                "usage_lot_0": lot.pk, "usage_qty_0": "3.00"}
        data.update(self._valid_row(self.a))
        response = self.client.post(reverse("frontend:sequencing_batch"), data)
        run = StationRun.objects.get()
        self.assertEqual(run.step_type, ProcessStep.StepType.SEQUENCING_LOADING)
        usage = StationReagentUsage.objects.get()
        self.assertEqual(usage.lot_id, lot.pk)
        self.assertEqual(usage.quantity_used, Decimal("3.00"))
        done = self.client.get(response.url)
        self.assertContains(done, "Sequencing Kit")
        self.assertContains(done, "3,00")

    def test_usage_without_quantity_blocks_save_atomically(self):
        lot = self._make_lot()
        data = {"action": "save", "samples": [self.a.pk],
                "step_date": "2026-06-12", "initials": self.emp.pk,
                "usage_lot_0": lot.pk, "usage_qty_0": ""}
        data.update(self._valid_row(self.a))
        response = self.client.post(reverse("frontend:sequencing_batch"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            ProcessStep.objects.filter(
                step_type=ProcessStep.StepType.SEQUENCING_LOADING).exists())
        self.assertFalse(StationRun.objects.exists())


class InventoryTests(TestCase):
    def setUp(self):
        Reagent.objects.create(
            article_number="R-LOW", reagent_name="DNA Isolation Kit", unit="Stk",
            current_stock=1, minimum_stock=5)
        Reagent.objects.create(
            article_number="R-OK", reagent_name="Waschpuffer", unit="ml",
            current_stock=500, minimum_stock=100)
        Device.objects.create(
            inventory_number="DEV-NS", device_name="NextSeq 550",
            manufacturer="Illumina", location="Labor 1")

    def test_overview_links_and_low_warning(self):
        response = self.client.get(reverse("frontend:inventory"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("frontend:reagent_list"))
        self.assertContains(response, reverse("frontend:device_list"))
        self.assertContains(response, "unter Mindestbestand")   # eine Charge unter Minimum

    def test_reagent_list_shows_status(self):
        response = self.client.get(reverse("frontend:reagent_list"))
        self.assertContains(response, "DNA Isolation Kit")
        self.assertContains(response, "Waschpuffer")
        self.assertContains(response, "Unter Mindestbestand")   # Status-Badge der Low-Charge

    def test_reagent_low_filter(self):
        response = self.client.get(reverse("frontend:reagent_list"), {"low": "1"})
        self.assertContains(response, "DNA Isolation Kit")
        self.assertNotContains(response, "Waschpuffer")

    def test_reagent_search(self):
        response = self.client.get(reverse("frontend:reagent_list"), {"q": "Wasch"})
        self.assertContains(response, "Waschpuffer")
        self.assertNotContains(response, "DNA Isolation Kit")

    def test_reagent_empty_state(self):
        response = self.client.get(reverse("frontend:reagent_list"), {"q": "GIBTESNICHT"})
        self.assertContains(response, "Keine Reagenzien gefunden")

    def test_device_list_and_search(self):
        response = self.client.get(reverse("frontend:device_list"))
        self.assertContains(response, "NextSeq 550")
        self.assertContains(response, "Labor 1")
        empty = self.client.get(reverse("frontend:device_list"), {"q": "GIBTESNICHT"})
        self.assertContains(empty, "Keine Geräte gefunden")


class ReagentWriteTests(TestCase):
    def setUp(self):
        self.reagent = Reagent.objects.create(
            article_number="R1", reagent_name="DNA Kit", unit="Stk",
            current_stock=2, minimum_stock=5)

    def test_create_reagent(self):
        response = self.client.post(reverse("frontend:reagent_create"), {
            "article_number": "R2", "reagent_name": "Puffer", "manufacturer": "Acme",
            "unit": "ml", "current_stock": "100", "minimum_stock": "20"})
        self.assertRedirects(response, reverse("frontend:reagent_list"))
        self.assertTrue(Reagent.objects.filter(pk="R2", reagent_name="Puffer").exists())

    def test_create_rejects_duplicate_article_number(self):
        response = self.client.post(reverse("frontend:reagent_create"), {
            "article_number": "R1", "reagent_name": "Überschrieben", "unit": "Stk",
            "current_stock": "9", "minimum_stock": "9"})
        self.assertEqual(response.status_code, 200)               # Formular mit Fehler
        self.reagent.refresh_from_db()
        self.assertEqual(self.reagent.reagent_name, "DNA Kit")    # nicht überschrieben
        self.assertEqual(Reagent.objects.count(), 1)

    def test_edit_keeps_primary_key(self):
        response = self.client.post(reverse("frontend:reagent_edit", args=["R1"]), {
            "article_number": "HACKED", "reagent_name": "DNA Kit v2", "unit": "Stk",
            "current_stock": "2", "minimum_stock": "5"})
        self.assertRedirects(response, reverse("frontend:reagent_list"))
        self.assertFalse(Reagent.objects.filter(pk="HACKED").exists())
        self.assertEqual(Reagent.objects.get(pk="R1").reagent_name, "DNA Kit v2")

    def test_adjust_stock_incoming(self):
        response = self.client.post(
            reverse("frontend:reagent_adjust_stock", args=["R1"]),
            {"direction": "in", "quantity": "10"})
        self.assertRedirects(response, reverse("frontend:reagent_list"))
        self.reagent.refresh_from_db()
        self.assertEqual(self.reagent.current_stock, 12)

    def test_adjust_stock_outgoing_within_stock(self):
        response = self.client.post(
            reverse("frontend:reagent_adjust_stock", args=["R1"]),
            {"direction": "out", "quantity": "1"})
        self.assertRedirects(response, reverse("frontend:reagent_list"))
        self.reagent.refresh_from_db()
        self.assertEqual(self.reagent.current_stock, 1)

    def test_adjust_stock_outgoing_exceeding_is_rejected(self):
        response = self.client.post(
            reverse("frontend:reagent_adjust_stock", args=["R1"]),
            {"direction": "out", "quantity": "100"})
        self.assertEqual(response.status_code, 200)
        self.reagent.refresh_from_db()
        self.assertEqual(self.reagent.current_stock, 2)           # unverändert

    def test_list_has_write_actions(self):
        response = self.client.get(reverse("frontend:reagent_list"))
        self.assertContains(response, reverse("frontend:reagent_create"))
        self.assertContains(response, reverse("frontend:reagent_edit", args=["R1"]))
        self.assertContains(response, reverse("frontend:reagent_adjust_stock", args=["R1"]))
        self.assertContains(response, reverse("frontend:reagent_movements", args=["R1"]))

    def test_adjust_stock_records_incoming_movement(self):
        self.client.post(
            reverse("frontend:reagent_adjust_stock", args=["R1"]),
            {"direction": "in", "quantity": "10"})
        mv = StockMovement.objects.get(reagent=self.reagent)
        self.assertEqual(mv.movement_type, StockMovement.MovementType.IN)
        self.assertEqual(mv.quantity, 10)
        self.assertEqual(mv.signed_quantity, 10)

    def test_adjust_stock_records_outgoing_movement_with_note_and_actor(self):
        emp = Employee.objects.create(initials="AB", last_name="Beispiel", first_name="Anna")
        self.client.post(
            reverse("frontend:reagent_adjust_stock", args=["R1"]),
            {"direction": "out", "quantity": "1", "note": "Verbrauch", "performed_by": "AB"})
        mv = StockMovement.objects.get(reagent=self.reagent)
        self.assertEqual(mv.movement_type, StockMovement.MovementType.OUT)
        self.assertEqual(mv.signed_quantity, -1)
        self.assertEqual(mv.note, "Verbrauch")
        self.assertEqual(mv.performed_by, emp)

    def test_rejected_adjustment_records_no_movement(self):
        self.client.post(
            reverse("frontend:reagent_adjust_stock", args=["R1"]),
            {"direction": "out", "quantity": "100"})
        self.assertFalse(StockMovement.objects.exists())
        self.reagent.refresh_from_db()
        self.assertEqual(self.reagent.current_stock, 2)           # unverändert


class ReagentMovementHistoryTests(TestCase):
    def setUp(self):
        self.reagent = Reagent.objects.create(
            article_number="R1", reagent_name="DNA Kit", unit="Stk",
            current_stock=5, minimum_stock=1)

    def test_history_empty_state(self):
        response = self.client.get(reverse("frontend:reagent_movements", args=["R1"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Noch keine Bestandsbewegungen")

    def test_history_lists_movements_newest_first(self):
        StockMovement.objects.create(
            reagent=self.reagent, movement_type=StockMovement.MovementType.IN, quantity=3)
        StockMovement.objects.create(
            reagent=self.reagent, movement_type=StockMovement.MovementType.OUT,
            quantity=1, note="Probe X")
        response = self.client.get(reverse("frontend:reagent_movements", args=["R1"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Probe X")
        objs = list(response.context["page_obj"].object_list)
        self.assertEqual(len(objs), 2)
        self.assertEqual(objs[0].note, "Probe X")                 # neueste zuerst


class DeviceWriteTests(TestCase):
    def setUp(self):
        self.device = Device.objects.create(
            inventory_number="D1", device_name="NextSeq 550",
            manufacturer="Illumina", location="Labor 1")

    def test_create_device(self):
        response = self.client.post(reverse("frontend:device_create"), {
            "inventory_number": "D2", "device_name": "Qubit 4",
            "manufacturer": "Thermo", "location": "Labor 2"})
        self.assertRedirects(response, reverse("frontend:device_list"))
        self.assertTrue(Device.objects.filter(pk="D2", device_name="Qubit 4").exists())

    def test_create_rejects_duplicate_inventory_number(self):
        response = self.client.post(reverse("frontend:device_create"), {
            "inventory_number": "D1", "device_name": "Überschrieben"})
        self.assertEqual(response.status_code, 200)
        self.device.refresh_from_db()
        self.assertEqual(self.device.device_name, "NextSeq 550")
        self.assertEqual(Device.objects.count(), 1)

    def test_edit_keeps_primary_key(self):
        response = self.client.post(reverse("frontend:device_edit", args=["D1"]), {
            "inventory_number": "HACKED", "device_name": "NextSeq 2000",
            "manufacturer": "Illumina", "location": "Labor 1"})
        self.assertRedirects(response, reverse("frontend:device_list"))
        self.assertFalse(Device.objects.filter(pk="HACKED").exists())
        self.assertEqual(Device.objects.get(pk="D1").device_name, "NextSeq 2000")

    def test_list_has_write_actions(self):
        response = self.client.get(reverse("frontend:device_list"))
        self.assertContains(response, reverse("frontend:device_create"))
        self.assertContains(response, reverse("frontend:device_edit", args=["D1"]))


class UserAreaTests(TestCase):
    def setUp(self):
        self.e1 = Employee.objects.create(
            initials="AB", last_name="Beispiel", first_name="Anna", email="ab@x.de", active=True)
        self.e2 = Employee.objects.create(
            initials="CD", last_name="Demo", first_name="Carl", active=False)
        self.diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        self.pat = Patient.objects.create(
            patient_id="P1", last_name="Mustermann", first_name="Erika", birth_date=date(1980, 1, 1))
        sample = Sample.objects.create(
            hist_sample_id="H-1", internal_id="NGS-7", entry_date=date(2026, 6, 1),
            material_type="FFPE", tumor_content=Decimal("30"), patient=self.pat, diagnosis=self.diag)
        Sectioning.objects.create(
            sample=sample, step_date=date(2026, 6, 2), initials=self.e1, section_count=4)

    def test_user_area_anonymous(self):
        response = self.client.get(reverse("frontend:user_area"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nicht angemeldet")
        self.assertContains(response, reverse("frontend:employee_list"))

    def test_user_area_authenticated_shows_profile_and_role(self):
        User = get_user_model()
        User.objects.create_superuser("chef", "chef@x.de", "pw12345!")
        self.client.force_login(User.objects.get(username="chef"))
        response = self.client.get(reverse("frontend:user_area"))
        self.assertContains(response, "chef")            # Benutzername
        self.assertContains(response, "Administrator")    # abgeleitete Rolle

    def test_employee_list_and_status_filter(self):
        response = self.client.get(reverse("frontend:employee_list"))
        self.assertContains(response, "Beispiel")
        self.assertContains(response, "Demo")
        inactive = self.client.get(reverse("frontend:employee_list"), {"status": "inactive"})
        self.assertContains(inactive, "Demo")
        self.assertNotContains(inactive, "Beispiel")

    def test_employee_search(self):
        response = self.client.get(reverse("frontend:employee_list"), {"q": "Beispiel"})
        self.assertContains(response, "Beispiel")
        self.assertNotContains(response, "Demo")

    def test_employee_detail_shows_activity(self):
        response = self.client.get(reverse("frontend:employee_detail", args=["AB"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Beispiel")
        self.assertContains(response, "NGS-7")            # erfasster Arbeitsschritt
        self.assertContains(response, reverse("frontend:sample_detail", args=[Sample.objects.get(internal_id="NGS-7").pk]))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class DocumentTests(TestCase):
    def setUp(self):
        self.emp = Employee.objects.create(
            initials="AB", last_name="Beispiel", first_name="Anna", active=True)

    def _make_doc(self, title="SOP Isolierung", category=Document.Category.SOP,
                  description="Standardarbeitsanweisung"):
        return Document.objects.create(
            title=title, category=category, description=description,
            file=SimpleUploadedFile(f"{title}.txt", b"inhalt", content_type="text/plain"),
            uploaded_by=self.emp,
        )

    def test_empty_state(self):
        response = self.client.get(reverse("frontend:document_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Keine Dokumente vorhanden.")

    def test_list_shows_document_with_download_link(self):
        doc = self._make_doc()
        response = self.client.get(reverse("frontend:document_list"))
        self.assertContains(response, "SOP Isolierung")
        self.assertContains(response, doc.file.url)        # Download-Link auf die Datei

    def test_search_by_title(self):
        self._make_doc(title="Wartungsplan", category=Document.Category.MANUAL, description="")
        self._make_doc(title="Probenannahme")
        response = self.client.get(reverse("frontend:document_list"), {"q": "Wartung"})
        self.assertContains(response, "Wartungsplan")
        self.assertNotContains(response, "Probenannahme")

    def test_category_filter(self):
        self._make_doc(title="Handbuch GeraetX", category=Document.Category.MANUAL, description="")
        self._make_doc(title="SOP Y", category=Document.Category.SOP, description="")
        response = self.client.get(
            reverse("frontend:document_list"), {"category": Document.Category.MANUAL})
        self.assertContains(response, "Handbuch GeraetX")
        self.assertNotContains(response, "SOP Y")

    def test_user_area_links_documents(self):
        self._make_doc()
        response = self.client.get(reverse("frontend:user_area"))
        self.assertContains(response, reverse("frontend:document_list"))

    def test_list_has_upload_action(self):
        response = self.client.get(reverse("frontend:document_list"))
        self.assertContains(response, reverse("frontend:document_create"))

    def test_upload_form_renders(self):
        response = self.client.get(reverse("frontend:document_create"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'enctype="multipart/form-data"')
        self.assertContains(response, 'type="file"')

    def test_upload_document(self):
        file = SimpleUploadedFile("neu.txt", b"inhalt", content_type="text/plain")
        response = self.client.post(reverse("frontend:document_create"), {
            "title": "Neue SOP", "category": Document.Category.SOP,
            "description": "", "uploaded_by": self.emp.pk, "file": file})
        self.assertRedirects(response, reverse("frontend:document_list"))
        self.assertTrue(Document.objects.filter(title="Neue SOP").exists())

    def test_upload_requires_file(self):
        response = self.client.post(reverse("frontend:document_create"), {
            "title": "Ohne Datei", "category": Document.Category.SOP})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Document.objects.filter(title="Ohne Datei").exists())


class CalendarTests(TestCase):
    def setUp(self):
        self.emp = Employee.objects.create(
            initials="AB", last_name="Beispiel", first_name="Anna", active=True)
        now = timezone.now()
        self.future = CalendarEvent.objects.create(
            title="Wartung Sequenzierer", category=CalendarEvent.Category.MAINTENANCE,
            description="Jahreswartung", location="Labor 1",
            start=now + timedelta(days=3), responsible=self.emp)
        self.past = CalendarEvent.objects.create(
            title="Schulung NGS", category=CalendarEvent.Category.TRAINING,
            start=now - timedelta(days=3))

    def test_empty_state(self):
        CalendarEvent.objects.all().delete()
        response = self.client.get(reverse("frontend:calendar_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Keine Termine vorhanden.")

    def test_upcoming_is_default(self):
        response = self.client.get(reverse("frontend:calendar_list"))
        self.assertContains(response, "Wartung Sequenzierer")
        self.assertNotContains(response, "Schulung NGS")

    def test_past_scope(self):
        response = self.client.get(reverse("frontend:calendar_list"), {"scope": "past"})
        self.assertContains(response, "Schulung NGS")
        self.assertNotContains(response, "Wartung Sequenzierer")

    def test_all_scope_shows_both(self):
        response = self.client.get(reverse("frontend:calendar_list"), {"scope": "all"})
        self.assertContains(response, "Wartung Sequenzierer")
        self.assertContains(response, "Schulung NGS")

    def test_category_filter(self):
        response = self.client.get(
            reverse("frontend:calendar_list"),
            {"scope": "all", "category": CalendarEvent.Category.TRAINING})
        self.assertContains(response, "Schulung NGS")
        self.assertNotContains(response, "Wartung Sequenzierer")

    def test_search_by_location(self):
        response = self.client.get(
            reverse("frontend:calendar_list"), {"scope": "all", "q": "Labor 1"})
        self.assertContains(response, "Wartung Sequenzierer")
        self.assertNotContains(response, "Schulung NGS")

    def test_user_area_links_calendar(self):
        response = self.client.get(reverse("frontend:user_area"))
        self.assertContains(response, reverse("frontend:calendar_list"))


class CalendarMonthTests(TestCase):
    def setUp(self):
        self.march = CalendarEvent.objects.create(
            title="Maerz-Wartung", category=CalendarEvent.Category.MAINTENANCE,
            start=timezone.make_aware(datetime(2026, 3, 15, 10, 0)))
        self.july = CalendarEvent.objects.create(
            title="Juli-Schulung", category=CalendarEvent.Category.TRAINING,
            start=timezone.make_aware(datetime(2026, 7, 20, 9, 0)))

    def test_renders_and_shows_only_events_of_month(self):
        response = self.client.get(
            reverse("frontend:calendar_month"), {"year": 2026, "month": 3})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Maerz-Wartung")
        self.assertNotContains(response, "Juli-Schulung")

    def test_month_navigation_params(self):
        response = self.client.get(
            reverse("frontend:calendar_month"), {"year": 2026, "month": 3})
        self.assertContains(response, "year=2026&amp;month=2")   # Voriger
        self.assertContains(response, "year=2026&amp;month=4")   # Nächster

    def test_year_boundary_navigation(self):
        response = self.client.get(
            reverse("frontend:calendar_month"), {"year": 2026, "month": 12})
        self.assertContains(response, "year=2027&amp;month=1")   # rollt ins neue Jahr
        self.assertContains(response, "year=2026&amp;month=11")

    def test_invalid_month_falls_back(self):
        response = self.client.get(reverse("frontend:calendar_month"), {"month": "13"})
        self.assertEqual(response.status_code, 200)

    def test_toggle_links_to_list(self):
        response = self.client.get(reverse("frontend:calendar_month"))
        self.assertContains(response, reverse("frontend:calendar_list"))


class ReagentLotTests(TestCase):
    def setUp(self):
        self.reagent = Reagent.objects.create(
            article_number="ART-1", reagent_name="Puffer X", unit="ml",
            current_stock=10, minimum_stock=2)
        self.other = Reagent.objects.create(
            article_number="ART-2", reagent_name="Enzym Y", unit="µl",
            current_stock=5, minimum_stock=1)
        today = timezone.localdate()
        self.expired = ReagentLot.objects.create(
            lot_id="LOT-EXP", article=self.reagent, expiry_date=today - timedelta(days=5))
        self.soon = ReagentLot.objects.create(
            lot_id="LOT-SOON", article=self.reagent, expiry_date=today + timedelta(days=10))
        self.valid = ReagentLot.objects.create(
            lot_id="LOT-OK", article=self.reagent, expiry_date=today + timedelta(days=200))
        self.nodate = ReagentLot.objects.create(lot_id="LOT-ND", article=self.other)

    def test_empty_state(self):
        ReagentLot.objects.all().delete()
        response = self.client.get(reverse("frontend:reagent_lot_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Keine Chargen gefunden.")

    def test_list_shows_lots_and_expiry_status(self):
        response = self.client.get(reverse("frontend:reagent_lot_list"))
        self.assertContains(response, "LOT-EXP")
        self.assertContains(response, "LOT-OK")
        self.assertContains(response, "Abgelaufen")
        self.assertContains(response, "Läuft bald ab")
        self.assertContains(response, "Gültig")

    def test_filter_expired(self):
        response = self.client.get(reverse("frontend:reagent_lot_list"), {"status": "expired"})
        self.assertContains(response, "LOT-EXP")
        self.assertNotContains(response, "LOT-SOON")
        self.assertNotContains(response, "LOT-OK")

    def test_filter_expiring(self):
        response = self.client.get(reverse("frontend:reagent_lot_list"), {"status": "expiring"})
        self.assertContains(response, "LOT-SOON")
        self.assertNotContains(response, "LOT-EXP")
        self.assertNotContains(response, "LOT-OK")

    def test_article_filter_scopes_to_reagent(self):
        response = self.client.get(reverse("frontend:reagent_lot_list"), {"article": "ART-2"})
        self.assertContains(response, "LOT-ND")
        self.assertNotContains(response, "LOT-EXP")
        self.assertContains(response, "Enzym Y")          # Kopf „Chargen für …"

    def test_search_by_lot_id(self):
        response = self.client.get(reverse("frontend:reagent_lot_list"), {"q": "LOT-OK"})
        self.assertContains(response, "LOT-OK")
        self.assertNotContains(response, "LOT-EXP")

    def test_hub_shows_lot_count_and_warning(self):
        response = self.client.get(reverse("frontend:inventory"))
        self.assertContains(response, reverse("frontend:reagent_lot_list"))
        self.assertContains(response, "ablaufend/abgelaufen")   # abgelaufen + bald ablaufend

    def test_reagent_list_links_to_lots(self):
        response = self.client.get(reverse("frontend:reagent_list"))
        self.assertContains(response, reverse("frontend:reagent_lot_list") + "?article=ART-1")


class ReagentLotWriteTests(TestCase):
    def setUp(self):
        self.reagent = Reagent.objects.create(
            article_number="ART-1", reagent_name="Puffer X", unit="ml",
            current_stock=10, minimum_stock=2)
        self.other = Reagent.objects.create(
            article_number="ART-2", reagent_name="Enzym Y", unit="µl",
            current_stock=5, minimum_stock=1)
        self.lot = ReagentLot.objects.create(
            lot_id="LOT-1", article=self.reagent,
            received_date=date(2026, 1, 1), expiry_date=date(2027, 1, 1))

    def test_create_lot(self):
        response = self.client.post(reverse("frontend:reagent_lot_create"), {
            "lot_id": "LOT-NEW", "article": "ART-1",
            "received_date": "2026-06-01", "expiry_date": "2027-06-01"})
        self.assertRedirects(response, reverse("frontend:reagent_lot_list"))
        self.assertTrue(ReagentLot.objects.filter(pk="LOT-NEW", article="ART-1").exists())

    def test_create_rejects_duplicate_lot_id(self):
        response = self.client.post(reverse("frontend:reagent_lot_create"), {
            "lot_id": "LOT-1", "article": "ART-2",
            "received_date": "", "expiry_date": ""})
        self.assertEqual(response.status_code, 200)               # Formular mit Fehler
        self.lot.refresh_from_db()
        self.assertEqual(self.lot.article_id, "ART-1")            # nicht überschrieben
        self.assertEqual(ReagentLot.objects.count(), 1)

    def test_create_rejects_expiry_before_received(self):
        response = self.client.post(reverse("frontend:reagent_lot_create"), {
            "lot_id": "LOT-BAD", "article": "ART-1",
            "received_date": "2026-06-10", "expiry_date": "2026-06-01"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ReagentLot.objects.filter(pk="LOT-BAD").exists())

    def test_edit_keeps_primary_key(self):
        response = self.client.post(reverse("frontend:reagent_lot_edit", args=["LOT-1"]), {
            "lot_id": "HACKED", "article": "ART-2",
            "received_date": "2026-01-01", "expiry_date": "2027-01-01"})
        self.assertRedirects(response, reverse("frontend:reagent_lot_list"))
        self.assertFalse(ReagentLot.objects.filter(pk="HACKED").exists())
        self.assertEqual(ReagentLot.objects.get(pk="LOT-1").article_id, "ART-2")

    def test_create_prefills_article(self):
        response = self.client.get(reverse("frontend:reagent_lot_create"), {"article": "ART-1"})
        self.assertContains(response, 'value="ART-1" selected')

    def test_list_has_write_actions(self):
        response = self.client.get(reverse("frontend:reagent_lot_list"))
        self.assertContains(response, reverse("frontend:reagent_lot_create"))
        self.assertContains(response, reverse("frontend:reagent_lot_edit", args=["LOT-1"]))


class InventoryDeleteTests(TestCase):
    def setUp(self):
        self.reagent = Reagent.objects.create(
            article_number="ART-1", reagent_name="Puffer X", unit="ml",
            current_stock=10, minimum_stock=2)
        self.device = Device.objects.create(
            inventory_number="DEV-1", device_name="NextSeq 550")
        self.lot = ReagentLot.objects.create(lot_id="LOT-1", article=self.reagent)

    # --- Reagenz ---
    def test_reagent_delete_blocked_page_hides_button(self):
        # Reagenz hat eine Charge -> geschützt
        response = self.client.get(reverse("frontend:reagent_delete", args=["ART-1"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "kann nicht gelöscht werden")
        self.assertNotContains(response, "Endgültig löschen")

    def test_reagent_delete_blocked_post_keeps_object(self):
        response = self.client.post(reverse("frontend:reagent_delete", args=["ART-1"]))
        self.assertRedirects(response, reverse("frontend:reagent_list"))
        self.assertTrue(Reagent.objects.filter(pk="ART-1").exists())

    def test_reagent_delete_success(self):
        Reagent.objects.create(
            article_number="ART-FREE", reagent_name="Frei", unit="ml",
            current_stock=1, minimum_stock=0)
        confirm = self.client.get(reverse("frontend:reagent_delete", args=["ART-FREE"]))
        self.assertContains(confirm, "Endgültig löschen")
        response = self.client.post(reverse("frontend:reagent_delete", args=["ART-FREE"]))
        self.assertRedirects(response, reverse("frontend:reagent_list"))
        self.assertFalse(Reagent.objects.filter(pk="ART-FREE").exists())

    # --- Gerät ---
    def test_device_delete_success(self):
        confirm = self.client.get(reverse("frontend:device_delete", args=["DEV-1"]))
        self.assertContains(confirm, "Endgültig löschen")
        response = self.client.post(reverse("frontend:device_delete", args=["DEV-1"]))
        self.assertRedirects(response, reverse("frontend:device_list"))
        self.assertFalse(Device.objects.filter(pk="DEV-1").exists())

    def test_device_delete_blocked_by_run(self):
        SequencingRun.objects.create(
            run_id="RUN-1", run_date=date(2026, 1, 1), device=self.device)
        response = self.client.post(reverse("frontend:device_delete", args=["DEV-1"]))
        self.assertRedirects(response, reverse("frontend:device_list"))
        self.assertTrue(Device.objects.filter(pk="DEV-1").exists())

    # --- Charge ---
    def test_lot_delete_success(self):
        response = self.client.post(reverse("frontend:reagent_lot_delete", args=["LOT-1"]))
        self.assertRedirects(response, reverse("frontend:reagent_lot_list"))
        self.assertFalse(ReagentLot.objects.filter(pk="LOT-1").exists())

    def test_lot_delete_blocked_by_usage(self):
        emp = Employee.objects.create(initials="AB", last_name="Beispiel", first_name="Anna")
        diag = Diagnosis.objects.create(diagnosis_name="TestDiag")
        pat = Patient.objects.create(
            patient_id="P1", last_name="Mustermann", first_name="Erika", birth_date=date(1980, 1, 1))
        sample = Sample.objects.create(
            hist_sample_id="H1", internal_id="NGS-1", entry_date=date(2026, 1, 1),
            material_type="FFPE", tumor_content=Decimal("30"), patient=pat, diagnosis=diag)
        step = Sectioning.objects.create(
            sample=sample, step_date=date(2026, 1, 2), initials=emp, section_count=3)
        UsesReagent.objects.create(
            process_step=step, lot=self.lot, quantity_used=Decimal("1.0"), unit="ml")
        response = self.client.post(reverse("frontend:reagent_lot_delete", args=["LOT-1"]))
        self.assertRedirects(response, reverse("frontend:reagent_lot_list"))
        self.assertTrue(ReagentLot.objects.filter(pk="LOT-1").exists())
        self.assertEqual(UsesReagent.objects.count(), 1)

    def test_lists_have_delete_actions(self):
        self.assertContains(
            self.client.get(reverse("frontend:reagent_list")),
            reverse("frontend:reagent_delete", args=["ART-1"]))
        self.assertContains(
            self.client.get(reverse("frontend:device_list")),
            reverse("frontend:device_delete", args=["DEV-1"]))
        self.assertContains(
            self.client.get(reverse("frontend:reagent_lot_list")),
            reverse("frontend:reagent_lot_delete", args=["LOT-1"]))


class EmployeeWriteTests(TestCase):
    def setUp(self):
        self.emp = Employee.objects.create(
            initials="AB", last_name="Beispiel", first_name="Anna",
            email="ab@x.de", active=True)

    def test_create_employee(self):
        response = self.client.post(reverse("frontend:employee_create"), {
            "initials": "XY", "last_name": "Ypsilon", "first_name": "Xenia",
            "email": "xy@x.de", "active": "1"})
        self.assertRedirects(response, reverse("frontend:employee_detail", args=["XY"]))
        self.assertTrue(Employee.objects.filter(pk="XY", active=True).exists())

    def test_create_rejects_duplicate_initials(self):
        response = self.client.post(reverse("frontend:employee_create"), {
            "initials": "AB", "last_name": "Überschrieben", "first_name": "Z", "active": "1"})
        self.assertEqual(response.status_code, 200)
        self.emp.refresh_from_db()
        self.assertEqual(self.emp.last_name, "Beispiel")             # nicht überschrieben
        self.assertEqual(Employee.objects.count(), 1)

    def test_edit_keeps_primary_key(self):
        response = self.client.post(reverse("frontend:employee_edit", args=["AB"]), {
            "initials": "HACK", "last_name": "Beispiel-Neu", "first_name": "Anna",
            "email": "ab@x.de", "active": "1"})
        self.assertRedirects(response, reverse("frontend:employee_detail", args=["AB"]))
        self.assertFalse(Employee.objects.filter(pk="HACK").exists())
        self.assertEqual(Employee.objects.get(pk="AB").last_name, "Beispiel-Neu")

    def test_deactivate_via_edit(self):
        # „active" nicht übermittelt -> Mitarbeiter wird deaktiviert.
        response = self.client.post(reverse("frontend:employee_edit", args=["AB"]), {
            "initials": "AB", "last_name": "Beispiel", "first_name": "Anna", "email": "ab@x.de"})
        self.assertRedirects(response, reverse("frontend:employee_detail", args=["AB"]))
        self.emp.refresh_from_db()
        self.assertFalse(self.emp.active)

    def test_list_has_write_actions(self):
        response = self.client.get(reverse("frontend:employee_list"))
        self.assertContains(response, reverse("frontend:employee_create"))
        self.assertContains(response, reverse("frontend:employee_edit", args=["AB"]))

    def test_detail_has_edit_link(self):
        response = self.client.get(reverse("frontend:employee_detail", args=["AB"]))
        self.assertContains(response, reverse("frontend:employee_edit", args=["AB"]))


class EnglishInterfaceTests(TestCase):
    """Auswahl-Bezeichnungen der Modelle und Labels mit % erscheinen in der englischen Oberfläche übersetzt."""

    def setUp(self):
        diag = Diagnosis.objects.get(diagnosis_name="NSCLC")
        pat = Patient.objects.create(
            patient_id="P1", last_name="Mustermann", first_name="Erika", birth_date=date(1980, 1, 1))
        self.sample = Sample.objects.create(
            hist_sample_id="H-1", internal_id="NGS-1", entry_date=date(2026, 6, 1),
            material_type="FFPE", tumor_content=Decimal("30"), patient=pat, diagnosis=diag)

    def _detail(self, lang):
        return self.client.get(
            reverse("frontend:sample_detail", args=[self.sample.pk]), HTTP_ACCEPT_LANGUAGE=lang)

    def test_material_label_is_translated(self):
        response = self._detail("en")
        self.assertContains(response, "FFPE tissue")
        self.assertNotContains(response, "FFPE-Gewebe")

    def test_material_label_stays_german_by_default(self):
        response = self._detail("de")
        self.assertContains(response, "FFPE-Gewebe")

    def test_label_with_percent_sign_is_translated(self):
        response = self._detail("en")
        self.assertContains(response, "Tumor content (%)")
        self.assertNotContains(response, "Tumoranteil")

    def test_calendar_category_is_translated(self):
        CalendarEvent.objects.create(
            title="Demo", category=CalendarEvent.Category.MAINTENANCE,
            start=timezone.now() + timedelta(days=1))
        response = self.client.get(reverse("frontend:calendar_list"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(response, "Maintenance")
        self.assertNotContains(response, "Wartung")
