# Vorbestehende Metadaten-Drift festhalten: verbose_name(_plural) der Modelle
# und die choices an ProcessStep waren in den Modellen gepflegt, aber nie als
# Migration aufgezeichnet. Reine Django-Metadaten -- kein DB-Schema-Eingriff.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('labor', '0002_seed_diagnoses'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='device',
            options={'verbose_name': 'Gerät', 'verbose_name_plural': 'Geräte'},
        ),
        migrations.AlterModelOptions(
            name='diagnosis',
            options={'verbose_name': 'Diagnose', 'verbose_name_plural': 'Diagnosen'},
        ),
        migrations.AlterModelOptions(
            name='employee',
            options={'verbose_name': 'Mitarbeiter', 'verbose_name_plural': 'Mitarbeiter'},
        ),
        migrations.AlterModelOptions(
            name='isolation',
            options={'verbose_name': 'Isolierung', 'verbose_name_plural': 'Isolierungen'},
        ),
        migrations.AlterModelOptions(
            name='libraryprep',
            options={'verbose_name': 'Bibliotheksvorbereitung', 'verbose_name_plural': 'Bibliotheksvorbereitungen'},
        ),
        migrations.AlterModelOptions(
            name='method',
            options={'verbose_name': 'Methode', 'verbose_name_plural': 'Methoden'},
        ),
        migrations.AlterModelOptions(
            name='panel',
            options={'verbose_name': 'Panel', 'verbose_name_plural': 'Panels'},
        ),
        migrations.AlterModelOptions(
            name='patient',
            options={'verbose_name': 'Patient', 'verbose_name_plural': 'Patienten'},
        ),
        migrations.AlterModelOptions(
            name='processstep',
            options={'verbose_name': 'Prozessschritt', 'verbose_name_plural': 'Prozessschritte'},
        ),
        migrations.AlterModelOptions(
            name='reagent',
            options={'verbose_name': 'Reagenz', 'verbose_name_plural': 'Reagenzien'},
        ),
        migrations.AlterModelOptions(
            name='reagentlot',
            options={'verbose_name': 'Reagenzcharge', 'verbose_name_plural': 'Reagenzchargen'},
        ),
        migrations.AlterModelOptions(
            name='sample',
            options={'verbose_name': 'Probe', 'verbose_name_plural': 'Proben'},
        ),
        migrations.AlterModelOptions(
            name='samplemethod',
            options={'verbose_name': 'Probe-Methode', 'verbose_name_plural': 'Probe-Methoden'},
        ),
        migrations.AlterModelOptions(
            name='samplepanel',
            options={'verbose_name': 'Probe-Panel', 'verbose_name_plural': 'Probe-Panels'},
        ),
        migrations.AlterModelOptions(
            name='sectioning',
            options={'verbose_name': 'Schnitt', 'verbose_name_plural': 'Schnitte'},
        ),
        migrations.AlterModelOptions(
            name='sequencingloading',
            options={'verbose_name': 'Sequenzierbeladung', 'verbose_name_plural': 'Sequenzierbeladungen'},
        ),
        migrations.AlterModelOptions(
            name='sequencingrun',
            options={'verbose_name': 'Sequenzierlauf', 'verbose_name_plural': 'Sequenzierläufe'},
        ),
        migrations.AlterModelOptions(
            name='usesreagent',
            options={'verbose_name': 'Reagenzienverbrauch', 'verbose_name_plural': 'Reagenzienverbräuche'},
        ),
        migrations.AlterField(
            model_name='processstep',
            name='nucleic_acid_type',
            field=models.CharField(choices=[('DNA', 'DNA'), ('RNA', 'RNA'), ('NONE', 'keine (probenweit)')], max_length=10),
        ),
        migrations.AlterField(
            model_name='processstep',
            name='step_type',
            field=models.CharField(choices=[('SECTIONING', 'Schnitte'), ('ISOLATION', 'Isolierung'), ('LIBRARY_PREP', 'Bibliotheksvorbereitung'), ('SEQUENCING_LOADING', 'Sequenzierbeladung')], max_length=30),
        ),
    ]
