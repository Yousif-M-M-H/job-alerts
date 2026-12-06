"""Encrypt text kept in the public state.json (the scorer's reason comes from the CV).

The key is derived from a secret the run already has (the Telegram bot token). Without a secret,
text is not stored at all. Text that can't be opened (secret rotated, file edited) reads as "",
so the digest still goes out, only without that line.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

_KEY_CONTEXT = b"job-alerts digest v1:"


class Sealer:
    def __init__(self, secret: str) -> None:
        self._fernet = Fernet(self._key(secret)) if secret else None

    @staticmethod
    def _key(secret: str) -> bytes:
        return base64.urlsafe_b64encode(hashlib.sha256(_KEY_CONTEXT + secret.encode("utf-8")).digest())

    def seal(self, text: str) -> str:
        if not self._fernet or not text:
            return ""
        return self._fernet.encrypt(text.encode("utf-8")).decode("ascii")

    def open(self, token: str) -> str:
        if not self._fernet or not token:
            return ""
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError):
            return ""
