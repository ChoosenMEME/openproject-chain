"""Authentication, token hashing, signed cookies, and rate limiting for the workshop server."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

INSTRUCTOR_SESSION_COOKIE = "opc_instructor_session"


def hash_password(password: str, *, iterations: int = 200_000) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256."""
    if not password:
        raise ValueError("Password must not be empty.")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    ).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a PBKDF2-HMAC-SHA256 stored hash."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.strip().split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
    except ValueError:
        return False
    salt, expected_digest = parts[2], parts[3]
    if iterations < 1 or not salt or not expected_digest:
        return False
    computed = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    ).hex()
    return hmac.compare_digest(computed, expected_digest)


def generate_session_token() -> str:
    """Generate a high-entropy bearer session token for a registered client."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Compute a deterministic SHA-256 hex digest for bearer session tokens."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_instructor_session_token(username: str, secret_key: str) -> str:
    """Sign an instructor session cookie payload."""
    if not secret_key.strip():
        raise ValueError("SESSION_SECRET_KEY must not be empty.")
    serializer = URLSafeTimedSerializer(secret_key, salt="instructor-session")
    return str(serializer.dumps({"u": username}))


def verify_instructor_session_token(
    token: str,
    secret_key: str,
    *,
    max_age_seconds: int = 43_200,
) -> str | None:
    """Verify a signed instructor session cookie and return the username if valid."""
    if not token or not secret_key.strip():
        return None
    serializer = URLSafeTimedSerializer(secret_key, salt="instructor-session")
    try:
        data = serializer.loads(token, max_age=max_age_seconds)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict):
        return None
    username = data.get("u")
    return str(username) if isinstance(username, str) and username else None


def resolve_client_ip(
    x_forwarded_for: str | None,
    x_real_ip: str | None,
    direct_host: str | None,
) -> str:
    """Determine the client IP behind an optional reverse proxy."""
    if x_forwarded_for:
        first = x_forwarded_for.split(",", 1)[0].strip()
        if first:
            return first
    if x_real_ip and x_real_ip.strip():
        return x_real_ip.strip()
    if direct_host and direct_host.strip():
        return direct_host.strip()
    return "unknown"


def is_https_request(scheme: str, x_forwarded_proto: str | None) -> bool:
    """Return True if the request arrived over HTTPS (directly or via proxy)."""
    if scheme.strip().lower() == "https":
        return True
    if x_forwarded_proto:
        first = x_forwarded_proto.split(",", 1)[0].strip().lower()
        return first == "https"
    return False


class RateLimiter:
    """Simple in-memory sliding-window rate limiter keyed by IP + endpoint bucket."""

    def __init__(self, max_requests: int = 20, window_seconds: float = 60.0) -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be >= 1.")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be > 0.")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check_and_record(self, key: str, *, now: float | None = None) -> bool:
        """Return True and record hit if within limit; False if rate-limited."""
        current = time.monotonic() if now is None else now
        bucket = self._hits[key]
        cutoff = current - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(current)
        if len(self._hits) > 1000:
            stale_keys = [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]
            for stale_key in stale_keys:
                del self._hits[stale_key]
        return True
