
import hashlib
import hmac
import secrets
import time

from cryptography.fernet import Fernet


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def generate_api_key(mode: str):
    prefix = secrets.token_hex(4)
    full = f"sv_{mode}_{prefix}_{secrets.token_hex(24)}"
    return full, prefix, sha256(full)


def parse_api_key(raw: str):
    parts = raw.split("_")

    if (
        len(parts) == 4
        and parts[0] == "sv"
        and parts[1] in ("test", "live")
    ):
        return parts[1], parts[2]

    return None


def sign_webhook(secret: str, body: bytes, ts=None):
    ts = int(time.time()) if ts is None else ts

    signature = hmac.new(
        secret.encode(),
        f"{ts}.".encode() + body,
        hashlib.sha256,
    ).hexdigest()

    return f"t={ts},v1={signature}"


def verify_webhook(secret: str, body: bytes, header: str, tolerance=300, now=None):
    try:
        parts = dict(
            item.split("=", 1) for item in header.split(",")
        )
        ts = int(parts["t"])
        signature = parts["v1"]
    except (ValueError, KeyError, TypeError):
        return False

    current_time = time.time() if now is None else now

    if abs(current_time - ts) > tolerance:
        return False

    expected = hmac.new(
        secret.encode(),
        f"{ts}.".encode() + body,
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(expected, signature)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode(),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
    )
    return f"{salt.hex()}${derived.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, hash_hex = stored.split("$")
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)

        actual = hashlib.scrypt(
            password.encode(),
            salt=salt,
            n=2**14,
            r=8,
            p=1,
        )

        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def encrypt_secret(secret: str, key: str) -> str:
    return Fernet(key.encode()).encrypt(secret.encode()).decode()


def decrypt_secret(encrypted: str, key: str) -> str:
    return Fernet(key.encode()).decrypt(encrypted.encode()).decode()
