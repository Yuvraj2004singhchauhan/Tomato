import datetime as dt
import threading
import time
import uuid

import jwt
from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework import authentication, exceptions


def create_token(user, actor_id=None):
    now = dt.datetime.now(dt.timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "username": user.username,
        "iat": int(now.timestamp()),
        "exp": int((now + dt.timedelta(seconds=settings.JWT_TTL_SECONDS)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    if actor_id is None:
        if user.role == "customer" and hasattr(user, "customer"):
            actor_id = str(user.customer.id)
        elif user.role == "rider" and hasattr(user, "rider"):
            actor_id = str(user.rider.id)
        elif user.role == "restaurant":
            restaurant = user.restaurants.order_by("created_at").first()
            actor_id = str(restaurant.id) if restaurant else None
    payload["actor_id"] = str(actor_id) if actor_id else None
    return jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256")


def decode_token(token):
    return jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"], options={"verify_aud": False})


# Small in-process cache so a polling client does not run a User query on every
# request. Keyed by token id (jti), so a new login never reuses an old entry.
_user_cache = {}
_user_cache_lock = threading.Lock()
USER_CACHE_SECONDS = 20.0


def _load_user(user_id, cache_key):
    now = time.monotonic()
    with _user_cache_lock:
        hit = _user_cache.get(cache_key)
        if hit and hit[0] > now:
            return hit[1]
    # select_related loads rider/customer in the same query, so views that use
    # request.user.rider or request.user.customer do not run extra queries.
    user = get_user_model().objects.select_related("rider", "customer").get(pk=user_id)
    with _user_cache_lock:
        if len(_user_cache) > 1000:
            _user_cache.clear()
        _user_cache[cache_key] = (now + USER_CACHE_SECONDS, user)
    return user


def get_bearer_token(request):
    header = request.META.get("HTTP_AUTHORIZATION", "")
    if header.lower().startswith("bearer "):
        return header.split(" ", 1)[1].strip()
    # SSE clients (EventSource) cannot set headers; allow ?token= as a fallback.
    return request.query_params.get("token") or request.GET.get("token")


class JWTAuthentication(authentication.BaseAuthentication):
    def authenticate(self, request):
        token = get_bearer_token(request)
        if not token:
            return None
        try:
            payload = decode_token(token)
        except jwt.ExpiredSignatureError:
            raise exceptions.AuthenticationFailed("Token has expired.")
        except jwt.InvalidTokenError:
            raise exceptions.AuthenticationFailed("Invalid token.")
        user_id = payload.get("sub")
        cache_key = payload.get("jti") or token
        try:
            user = _load_user(user_id, cache_key)
        except Exception:
            raise exceptions.AuthenticationFailed("User for token does not exist.")
        if not user.is_active:
            raise exceptions.AuthenticationFailed("User is inactive.")
        return (user, payload)

    def authenticate_header(self, request):
        return "Bearer"


def require_role(request, *roles):
    user = request.user
    if user is None or not getattr(user, "is_authenticated", False):
        raise exceptions.NotAuthenticated("Authentication is required.")
    if user.role not in roles and not user.is_superuser:
        raise exceptions.PermissionDenied(f"This action requires one of these roles: {', '.join(roles)}.")
    return user


def actor_id_for(user):
    if user.role == "customer":
        return getattr(getattr(user, "customer", None), "id", None)
    if user.role == "rider":
        return getattr(getattr(user, "rider", None), "id", None)
    return None
