import logging
import time

from django.http import JsonResponse

logger = logging.getLogger("tomato")


class RequestContextMiddleware:
    """Adds a request id and keeps API errors in the consistent JSON envelope."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.request_id = request.headers.get("X-Request-ID") or f"req-{int(time.time() * 1000)}"
        started = time.monotonic()
        try:
            response = self.get_response(request)
        except Exception:
            logger.exception("Unhandled error on %s %s", request.method, request.path)
            response = JsonResponse(
                {"error": {"code": "internal_error", "message": "Internal server error."}}, status=500
            )
        if (
            response.status_code >= 500
            and request.path.startswith("/api/")
            and "text/html" in response.get("Content-Type", "")
        ):
            logger.error("Replacing HTML error response with JSON on %s %s", request.method, request.path)
            response = JsonResponse(
                {"error": {"code": "internal_error", "message": "Internal server error."}}, status=500
            )
        duration_ms = (time.monotonic() - started) * 1000
        if not getattr(response, "streaming", False):
            response["X-Response-Time-ms"] = f"{duration_ms:.0f}"
        if duration_ms >= 1000:
            logger.warning(
                "SLOW %s %s -> %s %.0fms", request.method, request.path, response.status_code, duration_ms
            )
        else:
            logger.info("%s %s -> %s %.0fms", request.method, request.path, response.status_code, duration_ms)
        response["X-Request-ID"] = request.request_id
        return response
