import time
from collections import OrderedDict
from threading import RLock

from flask import current_app

from app.services.db_service import get_contact_card_by_user, get_me_profile_by_line_user_id


_profile_cache = OrderedDict()
_profile_cache_lock = RLock()


def _cache_ttl_seconds():
    return max(0, int(current_app.config.get("USER_INFO_CACHE_SECONDS", 600)))


def _cache_max_entries():
    return max(1, int(current_app.config.get("USER_INFO_CACHE_MAX_ENTRIES", 1000)))


def get_user_profile_snapshot(line_user_id, force_refresh=False, include_contact=True):
    """Cache basic profiles and read contact cards live across workers."""
    if not line_user_id:
        return None, None, False

    now = time.monotonic()
    cached_user = None
    with _profile_cache_lock:
        cached = _profile_cache.get(line_user_id)
        if cached and not force_refresh:
            expires_at, user = cached
            if expires_at > now:
                _profile_cache.move_to_end(line_user_id)
                cached_user = dict(user)
            else:
                _profile_cache.pop(line_user_id, None)

    if cached_user is not None:
        contact_card = get_contact_card_by_user(line_user_id) if include_contact else None
        return cached_user, contact_card, True

    user, contact_card = get_me_profile_by_line_user_id(line_user_id)
    if user:
        store_user_profile_snapshot(line_user_id, user)
    else:
        invalidate_user_profile_cache(line_user_id)
    return user, contact_card if include_contact else None, False


def store_user_profile_snapshot(line_user_id, user):
    if not line_user_id or not user:
        invalidate_user_profile_cache(line_user_id)
        return

    ttl_seconds = _cache_ttl_seconds()
    if ttl_seconds <= 0:
        invalidate_user_profile_cache(line_user_id)
        return

    with _profile_cache_lock:
        _profile_cache[line_user_id] = (time.monotonic() + ttl_seconds, dict(user))
        _profile_cache.move_to_end(line_user_id)
        while len(_profile_cache) > _cache_max_entries():
            _profile_cache.popitem(last=False)


def refresh_user_profile_cache(line_user_id):
    return get_user_profile_snapshot(line_user_id, force_refresh=True)


def invalidate_user_profile_cache(line_user_id):
    if not line_user_id:
        return
    with _profile_cache_lock:
        _profile_cache.pop(line_user_id, None)


def clear_user_profile_cache():
    """Clear process-local cache. Primarily used during tests and maintenance."""
    with _profile_cache_lock:
        _profile_cache.clear()
