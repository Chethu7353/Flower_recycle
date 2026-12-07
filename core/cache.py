import hashlib
import logging
from typing import Any, Optional, Tuple

from django.conf import settings
from django.core.cache import cache
from redis.exceptions import RedisError

logger = logging.getLogger("core.cache")

# Runtime network/transport exceptions when Redis is temporarily unreachable.
# Configuration errors (e.g., ImproperlyConfigured) are intentionally NOT caught here.
REDIS_RUNTIME_ERRORS = (RedisError, ConnectionError, TimeoutError, OSError)

TEMPLE_VERSION_KEY = "temples:version"
WELCOME_METRICS_CACHE_KEY = "welcome:public_metrics"


def safe_cache_get(key: str) -> Tuple[Any, bool]:
    """
    Fetch a value from the configured cache backend.

    Returns a tuple: (value_or_none, cache_available).
    If Redis is unreachable at runtime, logs a warning and returns (None, False)
    so the caller can fall back to querying the database directly.
    """
    try:
        value = cache.get(key)
        return value, True
    except REDIS_RUNTIME_ERRORS as exc:
        logger.warning(
            "Redis unavailable on GET for key '%s'; falling back to database: %s",
            key,
            exc,
        )
        return None, False


def safe_cache_set(key: str, value: Any, timeout: Optional[int] = None) -> bool:
    """
    Store a value in the configured cache backend.
    Returns True if stored, False if Redis was unavailable at runtime.
    """
    ttl = getattr(settings, "CACHE_TTL", 300) if timeout is None else timeout
    try:
        cache.set(key, value, timeout=ttl)
        return True
    except REDIS_RUNTIME_ERRORS as exc:
        logger.warning(
            "Redis unavailable on SET for key '%s'; skipping cache write: %s",
            key,
            exc,
        )
        return False


def safe_cache_delete(*keys: str) -> None:
    """Delete one or more keys from cache, logging runtime Redis errors safely."""
    for key in keys:
        try:
            cache.delete(key)
        except REDIS_RUNTIME_ERRORS as exc:
            logger.warning(
                "Redis unavailable on DELETE for key '%s': %s",
                key,
                exc,
            )


def get_temple_cache_version() -> int:
    """Return the active cache version integer for temple list/detail keys."""
    version, available = safe_cache_get(TEMPLE_VERSION_KEY)
    if not available:
        return 1
    if version is None:
        safe_cache_set(TEMPLE_VERSION_KEY, 1, timeout=None)
        return 1
    return int(version)


def build_temple_list_cache_key(query_params) -> str:
    """Build a deterministic cache key for GET /api/temples/ based on query params."""
    version = get_temple_cache_version()
    if not query_params:
        return f"temples:list:v{version}:default"

    sorted_items = sorted(
        (str(k), str(v))
        for k, v in query_params.items()
        if str(v).strip() != ""
    )
    if not sorted_items:
        return f"temples:list:v{version}:default"

    query_str = "&".join(f"{k}={v}" for k, v in sorted_items)
    query_hash = hashlib.md5(query_str.encode("utf-8")).hexdigest()[:12]
    return f"temples:list:v{version}:{query_hash}"


def build_temple_detail_cache_key(pk: Any) -> str:
    """Build a deterministic cache key for GET /api/temples/<pk>/."""
    version = get_temple_cache_version()
    return f"temples:detail:v{version}:{pk}"


def invalidate_temple_caches(temple_id: Optional[int] = None) -> None:
    """
    Invalidate all cached temple read views and public welcome metrics.
    Uses version bumping (compatible with all backends) plus pattern deletion
    when supported by django-redis so stale keys are purged from Redis.
    """
    try:
        try:
            cache.incr(TEMPLE_VERSION_KEY)
        except ValueError:
            cache.set(TEMPLE_VERSION_KEY, 2, timeout=None)

        if hasattr(cache, "delete_pattern"):
            cache.delete_pattern("temples:list:*")
            cache.delete_pattern("temples:detail:*")

        cache.delete(WELCOME_METRICS_CACHE_KEY)
        logger.info(
            "Invalidated temple caches (temple_id=%s).",
            temple_id,
        )
    except REDIS_RUNTIME_ERRORS as exc:
        logger.warning(
            "Redis unavailable while invalidating temple caches (temple_id=%s): %s",
            temple_id,
            exc,
        )


def invalidate_welcome_metrics_cache() -> None:
    """Invalidate cached public aggregate metrics on the welcome page."""
    safe_cache_delete(WELCOME_METRICS_CACHE_KEY)
    logger.info("Invalidated welcome public metrics cache.")
