# Vorlage für mein_config/local_settings.py
#
# Diese Datei dient als Schablone und darf in git.
# Zum Einrichten auf einem neuen PC:
#   1. Diese Datei nach "local_settings.py" kopieren
#        (z. B.  cp mein_config/local_settings.example.py mein_config/local_settings.py)
#   2. SECRET_KEY durch einen eigenen, geheimen Wert ersetzen
#   3. DATABASES an die lokale MySQL-Installation anpassen (NAME, USER, PASSWORD, PORT)
#
# "local_settings.py" selbst ist in .gitignore und wird NIE committet,
# damit Secrets nicht auf GitHub landen.

# SECURITY WARNING: keep the secret key used in production secret!
# Neuen Key erzeugen z. B. mit:
#   python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
SECRET_KEY = "bitte-durch-einen-eigenen-langen-zufallswert-ersetzen"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": "lims_db",   # Name der in MySQL angelegten Datenbank
        "USER": "root",
        "PASSWORD": "",                # lokales MySQL-Passwort (pro PC ggf. anders)
        "HOST": "127.0.0.1",
        "PORT": "3306",
    }
}
