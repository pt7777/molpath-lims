from django.db import migrations

# Vorgegebene Diagnose-Auswahl für den Probeneingang (Tippfehler der Vorgabe
# korrigiert: Pankreas-, Gallenblasen-Karzinom). Idempotent über get_or_create;
# beim Zurückrollen wird bewusst nichts gelöscht (Nutzer kann die Liste pflegen).
DIAGNOSES = [
    "NSCLC",
    "Kolon-Karzinom",
    "Bronchial-Karzinom",
    "Pankreas-Karzinom",
    "Magenkrebs",
    "Gallenblasen-Karzinom",
    "Sarkom",
    "Prostata-Karzinom",
    "Adeno-Karzinom",
]


def seed(apps, schema_editor):
    Diagnosis = apps.get_model("labor", "Diagnosis")
    for name in DIAGNOSES:
        Diagnosis.objects.get_or_create(diagnosis_name=name)


class Migration(migrations.Migration):

    dependencies = [
        ("labor", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
