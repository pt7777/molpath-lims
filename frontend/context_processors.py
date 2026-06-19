def ui_prefs(request):
    """Stellt die UI-Einstellungen (Theme) jedem Template bereit.

    Das Theme wird in einem Cookie gehalten – das ist für eine reine
    Anzeige-Einstellung leichtgewichtig (kein DB-/Session-Schreibzugriff)
    und funktioniert auch ohne Login.
    """
    theme = request.COOKIES.get("theme", "light")
    if theme not in ("light", "dark"):
        theme = "light"
    return {"theme": theme}
