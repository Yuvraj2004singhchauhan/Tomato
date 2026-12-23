from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


class ApiError(APIException):
    """Domain error with the single consistent error envelope."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "Request failed."
    default_code = "error"

    def __init__(self, message, code="error", http_status=400, details=None):
        self.status_code = http_status
        self.code = code
        self.message = message
        self.details = details
        super().__init__(detail=message)


def error_body(code, message, details=None):
    body = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


def _flatten_details(data):
    if isinstance(data, dict):
        out = []
        for key, value in data.items():
            if isinstance(value, (list, tuple)):
                out.append({"field": key, "message": " ".join(str(v) for v in value)})
            else:
                out.append({"field": key, "message": str(value)})
        return out
    if isinstance(data, (list, tuple)):
        return [{"field": None, "message": str(v)} for v in data]
    return [{"field": None, "message": str(data)}]


def api_exception_handler(exc, context):
    response = drf_exception_handler(exc, context)
    if isinstance(exc, ApiError):
        return Response(error_body(exc.code, exc.message, exc.details), status=exc.status_code)
    if response is None:
        return None

    status_code = response.status_code
    if isinstance(exc, APIException):
        code = getattr(exc, "default_code", "error")
        detail = exc.detail
        if isinstance(detail, dict):
            details = _flatten_details(detail)
            message = "Validation failed."
        elif isinstance(detail, list):
            details = _flatten_details(detail)
            message = "Validation failed."
        else:
            message = str(detail)
            details = None
        if status_code == 401:
            code = "unauthorized"
        elif status_code == 403:
            code = "forbidden"
        elif status_code == 404:
            code = "not_found"
        elif status_code == 405:
            code = "method_not_allowed"
        elif status_code == 429:
            code = "rate_limited"
        elif status_code == 400 and code in ("invalid", "error"):
            code = "validation_error"
        response.data = error_body(code, message, details)
        return response

    # Translate Django errors (Http404, PermissionDenied) that DRF did not wrap.
    if response.status_code == 404:
        response.data = error_body("not_found", "Resource not found.")
    elif response.status_code == 403:
        response.data = error_body("forbidden", "You do not have permission for this action.")
    else:
        response.data = error_body("error", str(exc))
    return response


def api_error_response(code, message, http_status=400, details=None):
    return Response(error_body(code, message, details), status=http_status)
