from django.urls import path

from . import views

app_name = "frontend"

urlpatterns = [
    path("", views.home, name="home"),
    path("proben/", views.sample_list, name="sample_list"),
    path("proben/neu/", views.sample_create, name="sample_create"),
    path("proben/<int:pk>/", views.sample_detail, name="sample_detail"),
    path("workflow/", views.workflow_overview, name="workflow"),
    path("workflow/schnitte/", views.station_sectioning, name="station_sectioning"),
    path("workflow/schnitte/<int:pk>/erfassen/", views.sectioning_create, name="sectioning_create"),
    path("workflow/isolierung/", views.station_isolation, name="station_isolation"),
    path("workflow/isolierung/<int:pk>/erfassen/", views.isolation_create, name="isolation_create"),
    path("workflow/bibliothek/", views.station_library_prep, name="station_library_prep"),
    path("workflow/bibliothek/<int:pk>/erfassen/", views.library_prep_create, name="library_prep_create"),
    path("workflow/sequenzierung/", views.station_sequencing, name="station_sequencing"),
    path("workflow/sequenzierung/<int:pk>/erfassen/", views.sequencing_create, name="sequencing_create"),
    path("bestand/", views.inventory_overview, name="inventory"),
    path("bestand/reagenzien/", views.reagent_list, name="reagent_list"),
    path("bestand/reagenzien/neu/", views.reagent_create, name="reagent_create"),
    path("bestand/reagenzien/<str:pk>/bearbeiten/", views.reagent_edit, name="reagent_edit"),
    path("bestand/reagenzien/<str:pk>/bestand/", views.reagent_adjust_stock, name="reagent_adjust_stock"),
    path("bestand/chargen/", views.reagent_lot_list, name="reagent_lot_list"),
    path("bestand/chargen/neu/", views.reagent_lot_create, name="reagent_lot_create"),
    path("bestand/chargen/<str:pk>/bearbeiten/", views.reagent_lot_edit, name="reagent_lot_edit"),
    path("bestand/geraete/", views.device_list, name="device_list"),
    path("bestand/geraete/neu/", views.device_create, name="device_create"),
    path("bestand/geraete/<str:pk>/bearbeiten/", views.device_edit, name="device_edit"),
    path("nutzer/", views.user_area, name="user_area"),
    path("nutzer/mitarbeiter/", views.employee_list, name="employee_list"),
    path("nutzer/mitarbeiter/<str:pk>/", views.employee_detail, name="employee_detail"),
    path("nutzer/dokumente/", views.document_list, name="document_list"),
    path("nutzer/kalender/", views.calendar_list, name="calendar_list"),
    path("nutzer/kalender/monat/", views.calendar_month, name="calendar_month"),
    path("diagnosen/neu/", views.diagnosis_create, name="diagnosis_create"),
    path("diagnosen/<int:pk>/loeschen/", views.diagnosis_delete, name="diagnosis_delete"),
    path("components/", views.components, name="components"),
    path("ui/theme/", views.set_theme, name="set_theme"),
]
