from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from tomato import views_frontend

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("api/", include("tomato.urls")),
    path("docs/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    path("", views_frontend.index, name="index"),
    path("<path:path>", views_frontend.index, name="spa-fallback"),
]
