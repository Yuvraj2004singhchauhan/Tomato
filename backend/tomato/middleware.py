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
        response["X-Request-ID"] = request.request_id
        return response
