"""Hashing, tokens, QR secrets. No secret is ever logged or returned."""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from jose import jwt

from .config import settings

_ph = PasswordHasher()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_aware(dt: datetime | None):
    """SQLite drops tzinfo on read; Postgres keeps it. Normalize for compare."""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def hash_pin(pin: str) -> str:
    return _ph.hash(pin)


def verify_pin(pin_hash: str, pin: str) -> bool:
    try:
        return _ph.verify(pin_hash, pin)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def new_session_token() -> str:
    """Opaque revocable session token (stored hashed server-side)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def make_jwt(sub: str, role: str, ttl_seconds: int) -> str:
    now = utcnow()
    return jwt.encode(
        {"sub": sub, "role": role, "iat": now, "exp": now + timedelta(seconds=ttl_seconds)},
        settings.JWT_SECRET,
        algorithm=settings.JWT_ALG,
    )


def gen_qr_token() -> str:
    """Fresh unpredictable QR credential. Plaintext shown ONCE at generation."""
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    return "P27" + "".join(secrets.choice(alphabet) for _ in range(20))


def hash_qr_token(token: str) -> str:
    return hashlib.sha256((settings.QR_PEPPER + token).encode()).hexdigest()


def qr_matches(token: str, token_hash: str) -> bool:
    return hmac.compare_digest(hash_qr_token(token), token_hash)


def _qr_fernet():
    from cryptography.fernet import Fernet
    import base64
    raw = hashlib.sha256((settings.QR_PEPPER + "|print").encode()).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def encrypt_qr_token(token: str) -> str:
    """Reversible copy for commander-only reprint. Never logged/audited."""
    return _qr_fernet().encrypt(token.encode()).decode()


def decrypt_qr_token(cipher: str) -> str:
    return _qr_fernet().decrypt(cipher.encode()).decode()


def gen_pin(length: int = 6) -> str:
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    return "".join(secrets.choice(alphabet) for _ in range(length))
