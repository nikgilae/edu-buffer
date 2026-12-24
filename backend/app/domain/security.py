import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

PASSWORD_HASHER = PasswordHasher()
DUMMY_HASH = PASSWORD_HASHER.hash(secrets.token_urlsafe(32))


def hash_password(password: str) -> str:
    return PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return PASSWORD_HASHER.verify(password_hash or DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def session_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def reserve_login_attempt(conn, login: str) -> str | None:
    """Commit the reservation even if authentication subsequently fails."""
    key = "login:" + session_hash(login)
    conn.execute("DELETE FROM login_attempt_limits WHERE window_until <= now()")
    for bucket, seconds, limit in (("global", 60, 120), (key, 300, 8)):
        result = conn.execute(
            """INSERT INTO login_attempt_limits(key, window_until, attempts)
               VALUES (%s, now() + make_interval(secs => %s), 1)
               ON CONFLICT (key) DO UPDATE SET attempts = login_attempt_limits.attempts + 1
               WHERE login_attempt_limits.attempts < %s
               RETURNING attempts""", (bucket, seconds, limit)
        ).fetchone()
        if result is None:
            conn.commit()
            return None
    conn.commit()
    return key
