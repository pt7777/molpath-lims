"""Optionale Demo-Daten für das Dashboard (nur lokale Entwicklung).

Schreibt Beispiel-Stammdaten und Proben mit unterschiedlichen Workflow-Ständen
in die lokale DB, damit das Dashboard mit Inhalt sichtbar wird. Idempotent
(mehrfaches Ausführen erzeugt keine Duplikate). Läuft nur bei DEBUG=True.

Aufruf:    ./venv/Scripts/python.exe tools/seed_demo.py
Entfernen: alle Demo-Proben beginnen mit "DEMO-"; im Admin oder per Shell löschbar.
"""
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pymysql

pymysql.install_as_MySQLdb()
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mein_config.settings")
import django

django.setup()

from django.conf import settings

if not settings.DEBUG:
    sys.exit("Abbruch: Seed nur bei DEBUG=True erlaubt (keine Produktivdaten anlegen).")

from labor.models import (  # noqa: E402
    Device, Diagnosis, Employee, Isolation, LibraryPrep, Patient, ProcessStep,
    Reagent, Sample, Sectioning, SequencingLoading, SequencingRun,
)


def run():
    emp, _ = Employee.objects.get_or_create(
        initials="MM", defaults=dict(last_name="Muster", first_name="Maria"))
    diag, _ = Diagnosis.objects.get_or_create(
        diagnosis_name="Adenokarzinom der Lunge", defaults=dict(icd_10_code="C34.9"))
    pat, _ = Patient.objects.get_or_create(
        patient_id="DEMO-PAT-1",
        defaults=dict(last_name="Beispiel", first_name="Petra", birth_date=date(1960, 1, 1)))

    Reagent.objects.get_or_create(
        article_number="DEMO-R1",
        defaults=dict(reagent_name="DNA Isolation Kit", unit="Stk", current_stock=2, minimum_stock=6))
    Reagent.objects.get_or_create(
        article_number="DEMO-R2",
        defaults=dict(reagent_name="Library Prep Mix", unit="Stk", current_stock=1, minimum_stock=4))
    Reagent.objects.get_or_create(
        article_number="DEMO-R3",
        defaults=dict(reagent_name="Waschpuffer", unit="ml", current_stock=500, minimum_stock=100))

    device, _ = Device.objects.get_or_create(
        inventory_number="DEMO-DEV-1", defaults=dict(device_name="NextSeq 550"))
    run, _ = SequencingRun.objects.get_or_create(
        run_id="DEMO-RUN-1", defaults=dict(run_date=date(2026, 6, 18), device=device))

    samples = [
        ("DEMO-NGS-1", "FFPE", date(2026, 6, 17), Decimal("35"), "received"),
        ("DEMO-NGS-2", "FFPE", date(2026, 6, 18), Decimal("50"), "sectioning"),
        ("DEMO-NGS-3", "FFPE", date(2026, 6, 18), Decimal("60"), "isolation"),
        ("DEMO-LB-1", "LB", date(2026, 6, 19), None, "completed"),
    ]
    for i, (internal_id, material, entry, tumor, stage) in enumerate(samples, start=1):
        sample, _ = Sample.objects.get_or_create(
            internal_id=internal_id,
            defaults=dict(
                hist_sample_id=f"H-DEMO-{500 + i}", entry_date=entry, material_type=material,
                tumor_content=tumor, patient=pat, diagnosis=diag),
        )
        if sample.process_steps.exists():
            continue
        # Stufen werden als zusammenhängende Kette angelegt: eine abgeschlossene
        # Probe durchläuft alle vier Schritte (kein Überspringen von Stufen).
        if stage in ("sectioning", "isolation", "completed"):
            Sectioning.objects.create(sample=sample, step_date=entry, initials=emp, section_count=4)
        if stage in ("isolation", "completed"):
            Isolation.objects.create(
                sample=sample, step_date=entry, initials=emp,
                nucleic_acid_type=ProcessStep.NucleicAcid.DNA,
                concentration=Decimal("18.50"), negative_control_ltb=True)
        if stage == "completed":
            LibraryPrep.objects.create(
                sample=sample, step_date=entry, initials=emp,
                nucleic_acid_type=ProcessStep.NucleicAcid.DNA, run=run,
                index_i7="BC N701", index_i5="BC S502",
                conc_quantus=Decimal("12.30"), conc_tapestation=Decimal("11.80"),
                fragment_length_bp=320, dna_volume_ul=Decimal("8.00"),
                h2o_volume_ul=Decimal("12.00"), input_ng=Decimal("100.00"))
            SequencingLoading.objects.create(
                sample=sample, step_date=entry, initials=emp,
                nucleic_acid_type=ProcessStep.NucleicAcid.DNA,
                measured_conc_qubit=Decimal("10.50"), dilution_factor=Decimal("2.00"),
                sample_conc=Decimal("5.25"), estimated_library_size_bp=350,
                molarity_nm=Decimal("4.00"), final_4nm=Decimal("4.00"),
                library_ul=Decimal("10.00"), reads=5000000)

    print("Demo-Daten angelegt/aktualisiert:")
    print(f"  Proben:        {Sample.objects.count()}")
    print(f"  Prozessschritte:{ProcessStep.objects.count()}")
    print(f"  Reagenzien:    {Reagent.objects.count()}")


if __name__ == "__main__":
    run()
