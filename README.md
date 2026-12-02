# molpath-lims

A lightweight LIMS prototype for NGS workflows in molecular pathology.

> **Status: alpha (0.1.0).** This is an unfinished prototype and a personal project. It is not a medical device and has not been validated for diagnostic use. No maintenance or support is promised. See [Known limitations](#known-limitations).

> **Security warning:** The lab interface has no login. Anyone who can reach the server can read and change all data. Run it only locally, with fictitious data, and never expose it to a network.

## What it does

- **Sample intake:** patient, diagnosis, panel, tumour content, histology and internal sample IDs.
- **Workflow tracking:** sectioning, DNA/RNA isolation, library preparation and sequencing loading. Each step can be entered for a single sample or as a batch, and the status of every sample is shown.
- **Library prep calculator:** dilution, DNA and water volumes and input amount.
- **Inventory:** reagents with lots, stock bookings, movement history and usage per sample or per station run; devices.
- **Staff and organisation:** employees, document upload and a calendar.
- **Dashboard** and an admin interface for master data.
- German user interface with English translation, light and dark mode.
- Server-rendered HTML without JavaScript in the lab interface.

## Known limitations

- No login or permission checks in the lab interface. Only the admin at `/admin/` requires a login.
- No audit trail of changes.
- No management of results or reports.
- No exports (for example sample sheets) and no barcodes or labels.
- Development settings only (`DEBUG = True`, empty `ALLOWED_HOSTS`); there is no production configuration.
- Some design decisions are still open, for example whether the panel is a required field.
- Developed on Windows; other platforms have not been tested.

## Requirements

- Python 3.12 or newer
- MySQL or MariaDB in a version supported by Django 6.0
- The Python packages in `requirements.txt`

## Setup

```bash
python -m venv venv
# Windows: venv\Scripts\activate    Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
cp mein_config/local_settings.example.py mein_config/local_settings.py
```

Edit `mein_config/local_settings.py`: set your own `SECRET_KEY` and your database settings. Create the database first, for example:

```sql
CREATE DATABASE lims_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

Then:

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open http://127.0.0.1:8000/ for the lab interface and http://127.0.0.1:8000/admin/ for the admin.

Optional demo data (fictitious; demo sample IDs start with `DEMO-`; only runs with `DEBUG = True`):

```bash
python tools/seed_demo.py
```

## Development

- **Tests:** `python manage.py test frontend` (the database user needs permission to create the test database).
- **Translations:** edit `locale/en/LC_MESSAGES/django.po`, then run `python tools/compile_messages.py` (pure Python, no gettext needed).
- **CSS:** `frontend/static/frontend/css/app.css` is built with the Tailwind CSS standalone CLI v3, which is not included:
  `tailwindcss -c tailwind.config.js -i frontend/static_src/input.css -o frontend/static/frontend/css/app.css --minify`
- **Schema graph** of the data model: http://127.0.0.1:8000/schema/
- `MolPat-*.erdplus`: ER diagrams of the data model (open with erdplus.com).
- `Workflow.txt`: a fictitious example of the lab workflow the data model is based on (in German).

Project layout: `labor/` contains the data model and admin, `frontend/` the lab interface, `mein_config/` the project settings.

## Disclaimer

This software is provided "as is", without any warranty (see [LICENSE](LICENSE)). It is not a medical device under the EU In Vitro Diagnostic Medical Devices Regulation (IVDR), it has not been validated, and it must not be used for diagnostics or patient care. Any laboratory that uses it is responsible for validation and for compliance with data protection law. Do not store real patient data in this prototype.

## License

MIT, see [LICENSE](LICENSE).
