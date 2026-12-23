import time

from django.core.cache import cache

from .errors import ApiError


def _identity(request):
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return f"user:{user.id}"
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    ip = forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR", "unknown")
    return f"ip:{ip}"


def check_rate_limit(request, scope, limit, window_seconds=60):
    """Fixed-window limiter keyed by authenticated user (or IP for anonymous calls)."""
    bucket = int(time.time() // window_seconds)
    key = f"rl:{scope}:{_identity(request)}:{bucket}"
    if cache.add(key, 1, timeout=window_seconds):
        count = 1
    else:
        try:
            count = cache.incr(key)
        except ValueError:
            cache.set(key, 1, timeout=window_seconds)
            count = 1
    if count > limit:
        raise ApiError(
            "Rate limit exceeded. Try again later.",
            code="rate_limited",
            http_status=429,
            details={"scope": scope, "limit": limit, "window_seconds": window_seconds},
        )
    return count
