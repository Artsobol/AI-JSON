"""Хеширование паролей и случайные непрозрачные токены сеансов."""

import hashlib
import hmac
import secrets

SESSION_SECONDS = 12 * 60 * 60


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Использовать отдельную соль и scrypt для каждого пароля."""
    salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode('utf-8'), salt=salt, n=2**16, r=8, p=2, maxmem=128 * 1024**2
    )
    return f'{salt.hex()}:{digest.hex()}'


def verify_password(password: str, encoded: str | None) -> bool:
    # Неизвестный логин также выполняет scrypt, чтобы сократить разницу во времени ответа.
    dummy = '00' * 16 + ':' + '00' * 64
    expected = encoded if encoded is not None else dummy
    salt, _ = expected.split(':', 1)
    return hmac.compare_digest(hash_password(password, bytes.fromhex(salt)), expected) and encoded is not None


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()
