import re

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


ENCRYPTED_PREFIX = "enc:v1:"


def _get_fernet():
    key = settings.PII_ENCRYPTION_KEY

    if not key:
        raise RuntimeError(
            "PII_ENCRYPTION_KEY is not configured."
        )

    try:
        return Fernet(key.encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            "PII_ENCRYPTION_KEY is invalid."
        ) from exc


def encrypt_address(address: dict) -> str:
    """Encrypt an address dictionary before database storage."""

    import json

    if not isinstance(address, dict):
        raise TypeError("Address must be a dictionary.")

    plaintext = json.dumps(
        address,
        ensure_ascii=False,
        separators=(",", ":")
    ).encode("utf-8")

    encrypted = _get_fernet().encrypt(plaintext)

    return ENCRYPTED_PREFIX + encrypted.decode("ascii")


def decrypt_address(stored_value: str | None) -> dict:
    """
    Decrypt an encrypted address.

    Existing plaintext JSON records remain readable during migration.
    """

    import json

    if not stored_value:
        return {
            "line1": None,
            "landmark": None,
            "city": None,
            "pincode": None
        }

    if stored_value.startswith(ENCRYPTED_PREFIX):
        token = stored_value[len(ENCRYPTED_PREFIX):]

        try:
            plaintext = _get_fernet().decrypt(
                token.encode("ascii")
            )
        except (InvalidToken, ValueError) as exc:
            raise RuntimeError(
                "Unable to decrypt stored customer address. "
                "Check the PII encryption key."
            ) from exc

        return json.loads(plaintext.decode("utf-8"))

    # Backward compatibility for existing plaintext records.
    return json.loads(stored_value)


def encrypt_secret(value: str) -> str:
    """Encrypt a sensitive API key/secret with Fernet before DB storage."""
    if not isinstance(value, str) or not value:
        raise ValueError("Secret value must be a non-empty string.")
    encrypted = _get_fernet().encrypt(value.encode("utf-8"))
    return ENCRYPTED_PREFIX + encrypted.decode("ascii")


def decrypt_secret(stored_value: str | None) -> str | None:
    """Decrypt a Fernet-encrypted secret; never accepts unencrypted plaintext."""
    if not stored_value:
        return None
    if not stored_value.startswith(ENCRYPTED_PREFIX):
        return None
    token = stored_value[len(ENCRYPTED_PREFIX):]
    try:
        return _get_fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


def redact_message(message: str) -> str:
    """Redact common personal identifiers before message storage."""

    if not isinstance(message, str):
        raise TypeError("Message must be a string.")

    redacted = message

    # Email addresses
    redacted = re.sub(
        r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
        "[EMAIL_REDACTED]",
        redacted
    )

    # Indian mobile numbers, including common +91 and spacing formats.
    redacted = re.sub(
        r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)",
        "[PHONE_REDACTED]",
        redacted
    )

    # Aadhaar-like 12-digit numbers.
    redacted = re.sub(
        r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)",
        "[AADHAAR_REDACTED]",
        redacted
    )

    # Indian six-digit PIN codes.
    redacted = re.sub(
        r"(?<!\d)[1-9]\d{5}(?!\d)",
        "[PINCODE_REDACTED]",
        redacted
    )

    return redacted