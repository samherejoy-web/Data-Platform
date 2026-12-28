"""The key service: where the keys for the contact values come from.

`local`: the settings hold the keys as hexadecimal text. `aws` and `azure`: the settings hold keys
that the key service of the cloud sealed. The service opens them one time, at the start of a
process, and then they stay in memory. So a running process does not need the key service, and a
process that cannot open its keys does not start.

Commands:
  python -m prooflead.keyring new      Prints a new sealed key for PL_DATA_KEYS or PL_HASH_KEY.
  python -m prooflead.keyring status   Prints the number of values for each key.
"""

import asyncio
import base64
import os
import sys
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from prooflead.config import Settings

KEY_BYTES = 32


class KeyService(Protocol):
    def seal(self, key: bytes) -> bytes: ...

    def open(self, sealed: bytes) -> bytes: ...


class LocalKeys:
    """No key service. The text of a key is the key itself."""

    def seal(self, key: bytes) -> bytes:
        return key

    def open(self, sealed: bytes) -> bytes:
        return sealed


class AwsKeys:
    """AWS KMS. The rights come from the role of the machine."""

    # KMS refuses a sealed key that was made for a different use.
    _CONTEXT = {"use": "prooflead-data-key"}  # noqa: RUF012 - never changes

    def __init__(self, key_id: str, client: object | None = None) -> None:
        if client is None:
            import boto3
            from botocore.config import Config

            wait = Config(connect_timeout=5, read_timeout=5, retries={"total_max_attempts": 3})
            client = boto3.client("kms", config=wait)
        self._client, self._key_id = client, key_id

    def seal(self, key: bytes) -> bytes:
        answer = self._client.encrypt(  # type: ignore[attr-defined]
            KeyId=self._key_id, Plaintext=key, EncryptionContext=self._CONTEXT
        )
        return bytes(answer["CiphertextBlob"])

    def open(self, sealed: bytes) -> bytes:
        answer = self._client.decrypt(  # type: ignore[attr-defined]
            KeyId=self._key_id, CiphertextBlob=sealed, EncryptionContext=self._CONTEXT
        )
        return bytes(answer["Plaintext"])


class AzureKeys:
    """Azure Key Vault with an RSA key. `key_id` is the address of the key with its version."""

    def __init__(self, key_id: str, client: object | None = None) -> None:
        if client is None:
            from azure.identity import DefaultAzureCredential
            from azure.keyvault.keys.crypto import CryptographyClient

            client = CryptographyClient(key_id, DefaultAzureCredential())
        self._client = client

    def seal(self, key: bytes) -> bytes:
        from azure.keyvault.keys.crypto import KeyWrapAlgorithm

        answer = self._client.wrap_key(KeyWrapAlgorithm.rsa_oaep_256, key)  # type: ignore[attr-defined]
        return bytes(answer.encrypted_key)

    def open(self, sealed: bytes) -> bytes:
        from azure.keyvault.keys.crypto import KeyWrapAlgorithm

        answer = self._client.unwrap_key(KeyWrapAlgorithm.rsa_oaep_256, sealed)  # type: ignore[attr-defined]
        return bytes(answer.key)


def key_service(name: str, key_id: str) -> KeyService:
    if name == "aws":
        return AwsKeys(key_id)
    if name == "azure":
        return AzureKeys(key_id)
    return LocalKeys()


def split_sealed(line: str) -> dict[int, bytes]:
    """Reads "1:BASE64,2:BASE64". An error never repeats the text."""
    keys: dict[int, bytes] = {}
    for item in line.split(","):
        number, _, sealed = item.strip().partition(":")
        if not (number.isascii() and number.isdecimal() and 0 < int(number) < 10_000):
            raise ValueError("each key must have the form number:base64 text")
        if int(number) in keys:
            raise ValueError("two keys have the same number")
        keys[int(number)] = decode(sealed)
    return keys


def decode(sealed: str) -> bytes:
    try:
        found = base64.b64decode(sealed, validate=True)
    except ValueError:
        found = b""
    if not found:
        raise ValueError("a sealed key must be base64 text")
    return found


def open_keys(service: KeyService, sealed: dict[int, bytes]) -> dict[int, bytes]:
    """All keys, also the old ones, because old values need them."""
    keys = {number: service.open(value) for number, value in sealed.items()}
    if any(len(key) != KEY_BYTES for key in keys.values()):
        raise ValueError("a data key must have 32 bytes")
    return keys


def _new(settings: "Settings") -> str:
    service = key_service(settings.key_service, settings.key_id)
    sealed = service.seal(os.urandom(KEY_BYTES))
    return sealed.hex() if settings.key_service == "local" else base64.b64encode(sealed).decode()


def main(command: str) -> None:
    from prooflead.config import Settings
    from prooflead.reseal import status

    settings = Settings()
    if command == "new":
        print(_new(settings))
    elif command == "status":
        for number, count in sorted(asyncio.run(status(settings)).items()):
            print(f"key {number}: {count} values")
    else:
        raise SystemExit("Use: python -m prooflead.keyring new|status")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) == 2 else "")
