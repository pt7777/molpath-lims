from django.shortcuts import render


def home(request):
    """Dashboard-Platzhalter im neuen UI-Shell (noch ohne echte Daten)."""
    context = {
        "page_title": "Dashboard",
        "active_section": "dashboard",
        "placeholder_cards": [
            "Laufende NGS-Läufe",
            "Proben im Workflow",
            "Reagenzien unter Mindestbestand",
            "Offene Aufgaben",
            "Anstehende Wartungen",
            "Aktuelles",
        ],
    }
    return render(request, "frontend/home.html", context)
