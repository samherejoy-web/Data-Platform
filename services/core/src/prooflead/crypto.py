"""Encryption and keyed hashes for contact values.

The key ring comes from the settings. `keyring.py` opens it, if a key service sealed it.
"""

import hashlib
import hmac
import os
import re

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE_BYTES = 12
_HEADER_BYTES = 3  # The version of this format, and two bytes for the number of the key.
_VERSION = 1
_KEY = re.compile(r"([1-9]\d{0,3}):([0-9a-fA-F]{64})", re.ASCII)


def read_keys(line: str) -> dict[int, bytes]:
    """Reads "1:HEX,2:HEX". An error never repeats the text, because it can hold a key."""
    keys: dict[int, bytes] = {}
    for item in line.split(","):
        found = _KEY.fullmatch(item.strip())
        if found is None or int(found[1]) in keys:
            raise ValueError("each key must have the form number:64 hexadecimal digits")
        keys[int(found[1])] = bytes.fromhex(found[2])
    return keys


class ContactCipher:
    def __init__(self, keys: dict[int, bytes], hash_key: bytes) -> None:
        self._ciphers = {number: AESGCM(key) for number, key in keys.items()}
        self._current = max(keys)
        self._hash_key = hash_key

    def seal(self, value: str) -> bytes:
        header = bytes([_VERSION]) + self._current.to_bytes(2)
        nonce = os.urandom(_NONCE_BYTES)
        return header + nonce + self._ciphers[self._current].encrypt(nonce, value.encode(), header)

    @property
    def key_number(self) -> bytes:
        """The number of the key for new values, in the form of the header."""
        return self._current.to_bytes(2)

    @property
    def has_old_keys(self) -> bool:
        return len(self._ciphers) > 1

    def is_current(self, data: bytes) -> bool:
        """False if an older key made this value."""
        return data[1:_HEADER_BYTES] == self._current.to_bytes(2)

    def open(self, data: bytes) -> str:
        header, rest = data[:_HEADER_BYTES], data[_HEADER_BYTES:]
        if len(header) != _HEADER_BYTES or header[0] != _VERSION:
            raise ValueError("this is not an encrypted value")
        number = int.from_bytes(header[1:])
        if number not in self._ciphers:
            raise ValueError(f"key {number} is not in the key ring")
        nonce, sealed = rest[:_NONCE_BYTES], rest[_NONCE_BYTES:]
        return self._ciphers[number].decrypt(nonce, sealed, header).decode()

    def digest(self, kind: str, value: str) -> bytes:
        """The same value of the same kind always gives the same 32 bytes."""
        # The zero byte cannot be in a kind, so it shows where the value starts.
        return hmac.digest(self._hash_key, f"{kind}\0{value}".encode(), hashlib.sha256)
