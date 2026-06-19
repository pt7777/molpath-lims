from django.urls import path

from . import views

app_name = "frontend"

urlpatterns = [
    path("", views.home, name="home"),
    path("components/", views.components, name="components"),
    path("ui/theme/", views.set_theme, name="set_theme"),
]
