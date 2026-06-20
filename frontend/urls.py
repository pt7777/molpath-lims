from django.urls import path

from . import views

app_name = "frontend"

urlpatterns = [
    path("", views.home, name="home"),
    path("proben/", views.sample_list, name="sample_list"),
    path("proben/neu/", views.sample_create, name="sample_create"),
    path("proben/<int:pk>/", views.sample_detail, name="sample_detail"),
    path("diagnosen/neu/", views.diagnosis_create, name="diagnosis_create"),
    path("diagnosen/<int:pk>/loeschen/", views.diagnosis_delete, name="diagnosis_delete"),
    path("components/", views.components, name="components"),
    path("ui/theme/", views.set_theme, name="set_theme"),
]
