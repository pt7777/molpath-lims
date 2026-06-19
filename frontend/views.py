from django.shortcuts import render


def home(request):
    """Platzhalter-Startseite – dient zunächst nur der Verifikation des Setups."""
    return render(request, "frontend/home.html")
