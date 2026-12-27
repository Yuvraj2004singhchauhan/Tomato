from rest_framework.exceptions import NotAuthenticated, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import require_role
from .errors import ApiError
from .models import Order
from .ratelimit import check_rate_limit
from .support import ask_support, classify_delay


class SupportAskView(APIView):
    """Grounded support answers through tool calls over real order data."""

    def post(self, request):
        check_rate_limit(request, "support", 180)
        if request.user is None:
            raise NotAuthenticated("Authentication is required.")
        data = request.data if isinstance(request.data, dict) else {}
        question = data.get("message") or data.get("question") or data.get("query") or data.get("text") or ""
        question = str(question).strip()
        if not question:
            raise ApiError(
                "message/question is required.",
                code="validation_error",
                details=[{"field": "message", "message": "Ask a question about your order."}],
            )
        order_id = data.get("order_id")
        result = ask_support(request.user, question, order_id=order_id)
        return Response(result)


def _ops_delays(request, order_id=None):
    user = require_role(request, "admin")
    qs = Order.objects.select_related("restaurant", "customer", "rider").order_by("-created_at")
    if order_id:
        qs = qs.filter(pk=order_id)
    status_filter = request.query_params.get("status")
    if status_filter:
        qs = qs.filter(status=status_filter.upper())
    limit = request.query_params.get("limit", "100")
    try:
        limit = max(1, min(500, int(limit)))
    except (TypeError, ValueError):
        limit = 100
    rows = []
    for order in qs[:limit]:
        rows.append(classify_delay(order))
    late_rows = [r for r in rows if r["is_late"]]
    if request.query_params.get("late_only", "").lower() in ("1", "true", "yes"):
        rows = late_rows
    summary = {}
    for row in rows:
        summary[row["primary_reason"]] = summary.get(row["primary_reason"], 0) + 1
    return {
        "delays": rows,
        "count": len(rows),
        "late_count": len(late_rows),
        "summary": summary,
    }


class OpsDelayReasonsView(APIView):
    def get(self, request):
        return Response(_ops_delays(request))

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        return Response(_ops_delays(request, order_id=data.get("order_id")))


class OpsDelayOrderView(APIView):
    def get(self, request, order_id):
        return Response(_ops_delays(request, order_id=order_id))


class HealthView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        payload = {"status": "ok", "service": "tomato-live"}
        # GET /api/health?db=1 also measures one trivial DB round trip. If db_ms is
        # large (for example 100 ms or more), the app and database are far apart
        # (different regions) and each query pays that network delay.
        if request.query_params.get("db") in ("1", "true", "yes"):
            import time

            from django.db import connection

            started = time.monotonic()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1")
                    cursor.fetchone()
                payload["db_ms"] = round((time.monotonic() - started) * 1000, 1)
            except Exception as exc:
                payload["db_error"] = str(exc)
        return Response(payload)
