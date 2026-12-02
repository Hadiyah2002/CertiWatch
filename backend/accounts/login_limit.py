"""
Per-email login limit, stored in Django's cache (no database tables).

LOGIN_MAX_ATTEMPTS wrong passwords for the same email (case-insensitive)
within LOGIN_LOCKOUT_MINUTES locks that email for LOGIN_LOCKOUT_MINUTES.
While locked, the password isn't even checked. A successful login resets
the counter.
"""
import hashlib
import math
import time

from django.conf import settings
from django.core.cache import cache


def _key(prefix, email):
    digest = hashlib.sha256((email or '').strip().lower().encode('utf-8')).hexdigest()
    return f'certiwatch:login:{prefix}:{digest}'


def _window_seconds():
    return settings.LOGIN_LOCKOUT_MINUTES * 60


def minutes_locked(email):
    """Minutes left on the lock for this email (rounded up), or 0 if not locked."""
    locked_until = cache.get(_key('lock', email))
    if not locked_until:
        return 0
    remaining = locked_until - time.time()
    return math.ceil(remaining / 60) if remaining > 0 else 0


def register_failure(email):
    """Record a wrong password. Returns minutes locked if this attempt
    triggered the lock, otherwise 0."""
    now = time.time()
    window = _window_seconds()
    failures = [t for t in cache.get(_key('fail', email), []) if now - t < window]
    failures.append(now)
    if len(failures) >= settings.LOGIN_MAX_ATTEMPTS:
        cache.set(_key('lock', email), now + window, timeout=window)
        cache.delete(_key('fail', email))
        return settings.LOGIN_LOCKOUT_MINUTES
    cache.set(_key('fail', email), failures, timeout=window)
    return 0


def reset(email):
    cache.delete_many([_key('fail', email), _key('lock', email)])


def lockout_message(minutes):
    unit = 'minute' if minutes == 1 else 'minutes'
    return f'Too many failed login attempts. Try again in {minutes} {unit}.'
