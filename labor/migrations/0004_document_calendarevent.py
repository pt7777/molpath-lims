# Nutzerbereich-Module: Dokumente (Document) und Kalender (CalendarEvent).
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('labor', '0003_sync_meta_options'),
    ]

    operations = [
        migrations.CreateModel(
            name='Document',
            fields=[
                ('document_id', models.AutoField(primary_key=True, serialize=False)),
                ('title', models.CharField(max_length=200)),
                ('category', models.CharField(choices=[('SOP', 'SOP / Arbeitsanweisung'), ('PROTOCOL', 'Protokoll'), ('FORM', 'Formular'), ('MANUAL', 'Handbuch'), ('OTHER', 'Sonstiges')], default='OTHER', max_length=20)),
                ('description', models.CharField(blank=True, max_length=255)),
                ('file', models.FileField(upload_to='documents/')),
                ('uploaded_at', models.DateTimeField(auto_now_add=True)),
                ('uploaded_by', models.ForeignKey(blank=True, db_column='uploaded_by', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='documents', to='labor.employee')),
            ],
            options={
                'verbose_name': 'Dokument',
                'verbose_name_plural': 'Dokumente',
                'db_table': 'DOCUMENT',
            },
        ),
        migrations.CreateModel(
            name='CalendarEvent',
            fields=[
                ('event_id', models.AutoField(primary_key=True, serialize=False)),
                ('title', models.CharField(max_length=200)),
                ('category', models.CharField(choices=[('MAINTENANCE', 'Wartung'), ('TRAINING', 'Schulung'), ('DEADLINE', 'Frist'), ('MEETING', 'Besprechung'), ('OTHER', 'Sonstiges')], default='OTHER', max_length=20)),
                ('description', models.CharField(blank=True, max_length=255)),
                ('location', models.CharField(blank=True, max_length=100)),
                ('start', models.DateTimeField()),
                ('end', models.DateTimeField(blank=True, null=True)),
                ('all_day', models.BooleanField(default=False)),
                ('responsible', models.ForeignKey(blank=True, db_column='responsible', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='calendar_events', to='labor.employee')),
            ],
            options={
                'verbose_name': 'Termin',
                'verbose_name_plural': 'Termine',
                'db_table': 'CALENDAR_EVENT',
                'constraints': [models.CheckConstraint(condition=models.Q(('end__isnull', True), ('end__gte', models.F('start')), _connector='OR'), name='chk_calendarevent_end_after_start')],
            },
        ),
    ]
