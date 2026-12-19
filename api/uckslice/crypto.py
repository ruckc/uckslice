import os
from pathlib import Path

from cryptography.fernet import Fernet


class SecretBox:
    """Fernet encryption. Key from env value, else secret file (generated 0600 if absent)."""

    def __init__(self, key: str | None, key_file: Path):
        if not key:
            if key_file.exists():
                key = key_file.read_text().strip()
            else:
                key = Fernet.generate_key().decode()
                key_file.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(key)
        self._f = Fernet(key.encode())

    def encrypt(self, s: str) -> str:
        return self._f.encrypt(s.encode()).decode()

    def decrypt(self, s: str) -> str:
        return self._f.decrypt(s.encode()).decode()
