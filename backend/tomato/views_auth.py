from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import create_token, require_role
from .errors import ApiError
from .ratelimit import check_rate_limit
from .serializers import user_to_dict
from .models import Customer, Restaurant, Rider

User = get_user_model()


def _body(request):
    if not isinstance(request.data, dict):
        raise ApiError("Request body must be a JSON object.", code="validation_error")
    return request.data


def _parse_coord(value, name, low, high, required=False, default=None):
    if value is None:
        if required:
            raise ApiError(f"{name} is required.", code="validation_error",
                           details=[{"field": name, "message": "This field is required."}])
        return default
    try:
        val = float(value)
    except (TypeError, ValueError):
        raise ApiError(f"{name} must be a number.", code="validation_error",
                       details=[{"field": name, "message": "Must be a number."}])
    if not (low <= val <= high):
        raise ApiError(f"{name} must be between {low} and {high}.", code="validation_error",
                       details=[{"field": name, "message": f"Must be between {low} and {high}."}])
    return val


class RegisterView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        check_rate_limit(request, "auth", 60)
        data = _body(request)
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        name = str(data.get("name", "") or "").strip()
        role = str(data.get("role", "customer")).strip().lower()
        if not email or "@" not in email:
            raise ApiError("A valid email is required.", code="validation_error",
                           details=[{"field": "email", "message": "Valid email required."}])
        if len(password) < 6:
            raise ApiError("Password must have at least 6 characters.", code="validation_error",
                           details=[{"field": "password", "message": "Minimum length is 6."}])
        if role not in ("customer", "restaurant", "rider"):
            raise ApiError("role must be customer, restaurant or rider.", code="validation_error",
                           details=[{"field": "role", "message": "Invalid role."}])
        if User.objects.filter(username__iexact=email).exists():
            raise ApiError("An account with this email already exists.", code="email_exists", http_status=409)

        lat = _parse_coord(data.get("lat", data.get("latitude")), "lat", -90, 90, default=0.0)
        lng = _parse_coord(data.get("lng", data.get("longitude")), "lng", -180, 180, default=0.0)
        capacity = data.get("capacity", data.get("rider_capacity", 2))
        try:
            capacity = int(capacity)
        except (TypeError, ValueError):
            raise ApiError("capacity must be an integer.", code="validation_error")
        if not (1 <= capacity <= 10):
            raise ApiError("capacity must be between 1 and 10.", code="validation_error")

        with transaction.atomic():
            user = User(username=email, email=email, role=role, name=name or email.split("@")[0])
            user.set_password(password)
            user.save()
            if role == "customer":
                actor = Customer.objects.create(user=user, name=user.name, lat=lat, lng=lng)
            elif role == "rider":
                actor = Rider.objects.create(user=user, name=user.name, capacity=capacity, lat=None, lng=None)
            else:
                rest_name = str(data.get("restaurant_name", "") or "").strip() or f"{user.name}'s restaurant"
                actor = Restaurant.objects.create(user=user, name=rest_name, lat=lat, lng=lng)
        token = create_token(user, actor_id=actor.id)
        return Response(
            {"token": token, "token_type": "Bearer", "user": user_to_dict(user),
             "actor_id": str(actor.id), "expires_in": None},
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        check_rate_limit(request, "auth", 60)
        data = _body(request)
        email = str(data.get("email", data.get("username", ""))).strip().lower()
        password = str(data.get("password", ""))
        user = User.objects.filter(username__iexact=email).first()
        if not user or not user.check_password(password):
            raise ApiError("Invalid email or password.", code="invalid_credentials", http_status=401)
        if not user.is_active:
            raise ApiError("Account is inactive.", code="forbidden", http_status=403)
        return Response({"token": create_token(user), "token_type": "Bearer", "user": user_to_dict(user)})


class MeView(APIView):
    def get(self, request):
        user = require_role(request, "customer", "restaurant", "rider", "admin")
        data = {"user": user_to_dict(user)}
        if user.role == "rider" and hasattr(user, "rider"):
            r = user.rider
            data["rider"] = {
                "id": str(r.id),
                "capacity": r.capacity,
                "lat": r.lat,
                "lng": r.lng,
                "is_online": r.is_online,
            }
        elif user.role == "customer" and hasattr(user, "customer"):
            c = user.customer
            data["customer"] = {"id": str(c.id), "lat": c.lat, "lng": c.lng, "name": c.name}
        elif user.role == "restaurant":
            data["restaurants"] = [
                {"id": str(r.id), "name": r.name, "lat": r.lat, "lng": r.lng}
                for r in user.restaurants.all()
            ]
        return Response(data)
