from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView, TemplateView
from api.views import temporal_borders
from config.auth_views import WestphaliaLoginView, WestphaliaLogoutView

urlpatterns = [
    path("", TemplateView.as_view(template_name="home.html"), name="home"),
    path("explore/", TemplateView.as_view(template_name="explore.html"), name="explore"),
    path("dashboard/", TemplateView.as_view(template_name="explore.html"), name="dashboard"),
    path("conflict-corridor/", TemplateView.as_view(template_name="conflict_corridor_investigate.html"), name="conflict-corridor"),
    path("conflict-corridor/investigate/", RedirectView.as_view(url="/conflict-corridor/", permanent=False), name="conflict-corridor-investigate"),
    path("accounts/login/", WestphaliaLoginView.as_view(), name="login"),
    path("accounts/logout/", WestphaliaLogoutView.as_view(), name="logout"),
    path("globe/borders/", temporal_borders, name="globe-borders"),
    path("admin/", admin.site.urls),
    path("api/conflict-corridor/", include("conflict_corridor.urls")),
    path("api/", include("api.urls")),
]
