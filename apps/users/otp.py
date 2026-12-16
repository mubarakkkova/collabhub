"""One-Time codes in Redis for verify and password reset"""

import secrets

from django.core.cache import cache

OTP_LENGTH = 6
OTP_TIMEOUT = 60 * 10  # 60 sec*10 = 10min
OTP_MAX_ATTEMPTS = 5
VERIFY = "verify"
RESET = "reset"


def get_otp_key(purpose: str, email: str) -> str:
    """Key of the code:otp:verify:<email>."""
    return f"otp:{purpose}:{email}"


def get_attempts_key(purpose: str, email: str) -> str:
    """counter of wrong codes"""
    return f"otp:{purpose}:attempts:{email}"


def create_otp(purpose: str, email: str) -> str:
    """Making the new 6-digit code and saving it in redis"""
    code: str = str(secrets.randbelow(10 * OTP_LENGTH)).zfill(OTP_LENGTH)
    cache.set(get_otp_key(purpose, email), code, OTP_TIMEOUT)
    cache.delete(get_attempts_key(purpose, email))
    return code


def get_otp(purpose: str, email: str) -> str | None:
    """Return the saved code, or None if it is over"""
    return cache.get(get_otp_key(purpose, email))


def check_otp(purpose: str, email: str, code: str) -> bool:
    """Check the code. After 5 wrong tries the code is deleted."""
    otp_key: str = get_otp_key(purpose, email)
    attempts_key: str = get_attempts_key(purpose, email)

    saved_code: str | None = cache.get(otp_key)
    if saved_code is None:
        return False

    if saved_code == code:
        cache.delete_many([otp_key, attempts_key])
        return True

    cache.add(attempts_key, 0, OTP_TIMEOUT)
    attempts: int = cache.incr(attempts_key)
    if attempts >= OTP_MAX_ATTEMPTS:
        cache.delete_many([otp_key, attempts_key])
    return False
