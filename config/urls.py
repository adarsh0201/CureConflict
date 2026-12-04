from django.contrib import admin
from django.urls import path, include
from django.views.generic import TemplateView
from api.views import temporal_borders

urlpatterns = [
    path("", TemplateView.as_view(template_name="home.html"), name="home"),
    path("explore/", TemplateView.as_view(template_name="explore.html"), name="explore"),
    path("dashboard/", TemplateView.as_view(template_name="explore.html"), name="dashboard"),
    path("globe/borders/", temporal_borders, name="globe-borders"),
    path("admin/", admin.site.urls),
    path("api/", include("api.urls")),
]
