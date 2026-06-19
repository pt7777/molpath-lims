from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST


def home(request):
    """Dashboard-Platzhalter im neuen UI-Shell (noch ohne echte Daten)."""
    context = {
        "page_title": _("Dashboard"),
        "active_section": "dashboard",
        "placeholder_cards": [
            _("Laufende NGS-Läufe"),
            _("Proben im Workflow"),
            _("Reagenzien unter Mindestbestand"),
            _("Offene Aufgaben"),
            _("Anstehende Wartungen"),
            _("Aktuelles"),
        ],
    }
    return render(request, "frontend/home.html", context)


@require_POST
def set_theme(request):
    """Schaltet ohne JavaScript serverseitig zwischen Hell- und Dark-Mode um.

    Speicherung im Cookie (1 Jahr), damit die Wahl ohne Login/DB bestehen bleibt.
    """
    theme = request.POST.get("theme")
    if theme not in ("light", "dark"):
        theme = "dark" if request.COOKIES.get("theme") == "light" else "light"
    next_url = request.POST.get("next") or reverse("frontend:home")
    response = HttpResponseRedirect(next_url)
    response.set_cookie("theme", theme, max_age=60 * 60 * 24 * 365, samesite="Lax")
    return response
