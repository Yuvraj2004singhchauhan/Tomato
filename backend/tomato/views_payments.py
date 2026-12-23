import hashlib
import hmac
import json
import time

from django.conf import settings
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from .errors import ApiError
from .services import process_payment_event


def _parse_signature_header(header):
    timestamp = None
    signatures = []
    for part in (header or "").split(","):
        part = part.strip()
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        if key.strip() == "t":
            timestamp = value.strip()
        elif key.strip() == "v1":
            signatures.append(value.strip())
    return timestamp, signatures


class PaymentWebhookView(APIView):
    """Verify X-Signature: t=<unix>,v1=hex HMAC-SHA256(secret, "<t>.<raw body>").

    Invalid or stale signatures get 401. A correctly signed event that was
    already processed returns 200 with duplicate=true and changes nothing.
    """

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        raw_body = request.body or b""
        header = request.headers.get("X-Signature", "")
        timestamp, signatures = _parse_signature_header(header)
        if not timestamp or not signatures:
            raise ApiError(
                "Missing or malformed X-Signature header.",
                code="invalid_signature",
                http_status=401,
            )
        try:
            ts_int = int(timestamp)
        except ValueError:
            raise ApiError("Invalid signature timestamp.", code="invalid_signature", http_status=401)
        if abs(int(time.time()) - ts_int) > settings.PAYMENT_WEBHOOK_TOLERANCE_SECONDS:
            raise ApiError(
                "Webhook timestamp is outside the allowed tolerance.",
                code="webhook_timestamp_expired",
                http_status=401,
            )
        signed_payload = timestamp.encode("ascii") + b"." + raw_body
        expected = hmac.new(
            settings.PAYMENT_WEBHOOK_SECRET.encode("utf-8"), signed_payload, hashlib.sha256
        ).hexdigest()
        if not any(hmac.compare_digest(expected, sig) for sig in signatures):
            raise ApiError("Webhook signature verification failed.", code="invalid_signature", http_status=401)

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError("Webhook body must be valid JSON.", code="validation_error")
        if not isinstance(payload, dict):
            raise ApiError("Webhook body must be a JSON object.", code="validation_error")
        event_id = payload.get("id")
        event_type = payload.get("type")
        data = payload.get("data")
        if not event_id or not isinstance(event_id, str):
            raise ApiError("Webhook event id is required.", code="validation_error")
        if not isinstance(data, dict):
            data = {}
        result = process_payment_event(event_id, event_type, data, payload)
        order = result.get("order")
        body = {
            "received": True,
            "duplicate": result["duplicate"],
            "event_id": event_id,
            "type": event_type,
            "order_id": str(order.id) if order else data.get("order_id"),
            "payment_status": order.payment_status if order else None,
        }
        return Response(body)
