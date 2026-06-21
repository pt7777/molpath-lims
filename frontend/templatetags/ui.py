"""Wiederverwendbare, serverseitige UI-Komponenten (kein JavaScript).

Block-Tags mit Slot:
    {% card title="…" %} … {% endcard %}
    {% table %} <thead>…</thead> <tbody>…</tbody> {% endtable %}

Inclusion-Tags:
    {% status_badge "in_progress" %}
    {% stat_card label="…" value="…" icon="home" %}
    {% form_field label="…" name="…" type="text" %}
"""
from django import template
from django.template.base import token_kwargs
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _

register = template.Library()


# ---------------------------------------------------------------------------
#  Block-Tags mit Slot (card, table)
# ---------------------------------------------------------------------------

class SlotNode(template.Node):
    def __init__(self, nodelist, kwargs, template_name):
        self.nodelist = nodelist
        self.kwargs = kwargs
        self.template_name = template_name

    def render(self, context):
        resolved = {key: value.resolve(context) for key, value in self.kwargs.items()}
        resolved["body"] = mark_safe(self.nodelist.render(context))
        return render_to_string(self.template_name, resolved)


def _block_tag(end_tag, template_name):
    def compile_func(parser, token):
        kwargs = token_kwargs(token.split_contents()[1:], parser)
        nodelist = parser.parse((end_tag,))
        parser.delete_first_token()
        return SlotNode(nodelist, kwargs, template_name)
    return compile_func


register.tag("card", _block_tag("endcard", "frontend/components/_card.html"))
register.tag("table", _block_tag("endtable", "frontend/components/_table.html"))


# ---------------------------------------------------------------------------
#  Status-Badge
# ---------------------------------------------------------------------------

STATUS_STYLES = {
    "received":    {"label": _("Eingegangen"),    "classes": "bg-sky-50 text-sky-700 dark:bg-sky-950 dark:text-sky-300",       "dot": "bg-sky-500"},
    "in_progress": {"label": _("In Bearbeitung"), "classes": "bg-amber-50 text-amber-700 dark:bg-amber-950 dark:text-amber-300", "dot": "bg-amber-500"},
    "completed":   {"label": _("Abgeschlossen"),  "classes": "bg-teal-50 text-teal-700 dark:bg-teal-950 dark:text-teal-300",    "dot": "bg-teal-500"},
    "failed":      {"label": _("Fehlgeschlagen"), "classes": "bg-red-50 text-red-700 dark:bg-red-950 dark:text-red-300",        "dot": "bg-red-500"},
    "on_hold":     {"label": _("Pausiert"),       "classes": "bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300", "dot": "bg-slate-400"},
}
_BADGE_DEFAULT = {"classes": "bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300", "dot": "bg-slate-400"}


@register.inclusion_tag("frontend/components/_status_badge.html")
def status_badge(status, label=None):
    meta = STATUS_STYLES.get(status, {**_BADGE_DEFAULT, "label": status})
    return {
        "label": label or meta["label"],
        "classes": meta["classes"],
        "dot": meta["dot"],
    }


# ---------------------------------------------------------------------------
#  KPI-/Statistik-Kachel
# ---------------------------------------------------------------------------

@register.inclusion_tag("frontend/components/_stat_card.html")
def stat_card(label, value, hint="", icon=""):
    return {"label": label, "value": value, "hint": hint, "icon": icon}


# ---------------------------------------------------------------------------
#  Formularfeld (präsentationsorientiert, noch nicht an Django-Forms gebunden)
# ---------------------------------------------------------------------------

_INPUT_BASE = (
    "block w-full rounded-lg border px-3 py-2 text-sm shadow-sm "
    "focus:outline-none focus:ring-2 focus:ring-brand/40 "
    "dark:bg-slate-700 dark:text-slate-100 dark:placeholder:text-slate-400"
)


@register.inclusion_tag("frontend/components/_form_field.html")
def form_field(label="", name="", type="text", value="", placeholder="",
               help="", error="", required=False, options=None, id=None, step=""):
    border = ("border-red-300 dark:border-red-700" if error
              else "border-slate-300 dark:border-slate-600")
    normalized = []
    for opt in options or []:
        if isinstance(opt, dict):
            normalized.append(opt)
        elif isinstance(opt, (list, tuple)):
            normalized.append({"value": opt[0], "label": opt[1]})
        else:
            normalized.append({"value": opt, "label": opt})
    return {
        "label": label, "name": name, "type": type, "value": value,
        "placeholder": placeholder, "help": help, "error": error,
        "required": required, "options": normalized, "step": step,
        "id": id or (f"id_{name}" if name else ""),
        "input_class": f"{_INPUT_BASE} {border}",
    }
