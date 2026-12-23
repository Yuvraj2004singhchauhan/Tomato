from pathlib import Path

from django.conf import settings
from django.http import HttpResponse, JsonResponse


def index(request, path=None):
    if request.path.startswith(("api/", "docs", "static/", "django-admin/")):
        return JsonResponse(
            {"error": {"code": "not_found", "message": "Resource not found."}}, status=404
        )
    dist_index = Path(settings.BASE_DIR) / "frontend_dist" / "index.html"
    if dist_index.exists():
        return HttpResponse(dist_index.read_text(encoding="utf-8"))
    return HttpResponse(
        "<h1>Tomato Live API</h1><p>The frontend build is not present. See <a href='/docs/'>/docs/</a>.</p>",
        content_type="text/html",
    )
