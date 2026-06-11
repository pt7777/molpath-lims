from django.db import models

# Create your models here.

class Patient(models.Model):
    pat_id_extern = models.CharField(max_length=50, unique=True)
    pseudonym = models.CharField(max_length=50, blank=True, null=True)
    # ... weitere Felder

class Fall(models.Model):
    fallnummer = models.CharField(max_length=50, unique=True)
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE)
    eingangsdatum = models.DateField()
    # ...