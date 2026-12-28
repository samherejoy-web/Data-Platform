"""The key services, and the change of the data key."""

import base64
from collections.abc import Callable
from typing import Any

import pytest
import test_load
from azure.keyvault.keys import JsonWebKey
from azure.keyvault.keys.crypto import CryptographyClient
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import ValidationError
from test_load import ASHA, Kit

from prooflead import keyring
from prooflead.config import Settings
from prooflead.crypto import ContactCipher
from prooflead.keyring import AwsKeys, AzureKeys, KeyService, LocalKeys, open_keys, split_sealed
from prooflead.reseal import PLACES, count_by_key, queue_reseal, reseal

kit = test_load.kit
KEY, HASH = b"\x01" * 32, b"\x02" * 32
OLD = bytes(range(32))  # The key of the kit in test_load.py.


class FakeKms:
    """Seals with a mark, and refuses a wrong key or a wrong context, as KMS does."""

    def __init__(self) -> None:
        self.down = False

    def encrypt(self, KeyId: str, Plaintext: bytes, EncryptionContext: Any) -> dict[str, bytes]:
        return {"CiphertextBlob": repr((KeyId, EncryptionContext)).encode() + b"|" + Plaintext}

    def decrypt(
        self,
        KeyId: str,
        CiphertextBlob: bytes,
        EncryptionContext: Any,
    ) -> dict[str, bytes]:
        if self.down:
            raise ConnectionError("no answer")
        mark = repr((KeyId, EncryptionContext)).encode() + b"|"
        if not CiphertextBlob.startswith(mark):
            raise PermissionError("InvalidCiphertext")
        return {"Plaintext": CiphertextBlob.removeprefix(mark)}


def azure() -> AzureKeys:
    """The real client of Azure with a key in memory, so it needs no network."""
    private = rsa.generate_private_key(65537, 2048).private_numbers()
    size = lambda number: number.to_bytes((number.bit_length() + 7) // 8)  # noqa: E731
    jwk = JsonWebKey(
        kid="https://vault.example/keys/data/1",
        kty="RSA",
        key_ops=["wrapKey", "unwrapKey"],
        n=size(private.public_numbers.n),
        e=size(private.public_numbers.e),
        d=size(private.d),
        p=size(private.p),
        q=size(private.q),
        dp=size(private.dmp1),
        dq=size(private.dmq1),
        qi=size(private.iqmp),
    )
    return AzureKeys("", CryptographyClient.from_jwk(jwk))


@pytest.mark.parametrize("make", [LocalKeys, lambda: AwsKeys("arn:1", FakeKms()), azure])
def test_each_service_opens_what_it_sealed(make: Callable[[], KeyService]) -> None:
    service = make()
    assert service.open(service.seal(KEY)) == KEY


def test_aws_refuses_a_key_of_a_different_use() -> None:
    kms = FakeKms()
    with pytest.raises(PermissionError):
        AwsKeys("arn:2", kms).open(AwsKeys("arn:1", kms).seal(KEY))


def cloud(make_settings: Callable[..., Settings], service: KeyService, **more: object) -> Settings:
    text = lambda key: base64.b64encode(service.seal(key)).decode()  # noqa: E731
    keys = f"1:{text(b'0' * 32)},2:{text(KEY)}"
    values = {"key_service": "aws", "key_id": "arn:1", "data_keys": keys, "hash_key": text(HASH)}
    return make_settings(**values | more)


def test_the_settings_open_the_sealed_keys(
    make_settings: Callable[..., Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    kms = FakeKms()
    service = AwsKeys("arn:1", kms)
    monkeypatch.setattr(keyring, "key_service", lambda name, key_id: service)
    cipher = cloud(make_settings, service).cipher()
    assert cipher is not None
    # The keys stay in memory, so a key service that does not answer stops no running process.
    kms.down = True
    plain = ContactCipher({2: KEY}, HASH)
    assert plain.open(cipher.seal("a@b.example")) == "a@b.example"
    assert cipher.digest("email", "x") == plain.digest("email", "x")
    # A new process must not start with wrong keys, and it changes no value.
    with pytest.raises(ConnectionError):
        cloud(make_settings, service).cipher()


@pytest.mark.parametrize(
    "wrong", [{"key_id": ""}, {"data_keys": "1:no!"}, {"data_keys": "x:YQ=="}, {"hash_key": ""}]
)
def test_wrong_cloud_keys_stop_the_start(
    make_settings: Callable[..., Settings], wrong: dict[str, str]
) -> None:
    with pytest.raises(ValidationError) as caught:
        cloud(make_settings, LocalKeys(), **wrong)
    assert "no!" not in str(caught.value)


def test_a_key_must_have_the_correct_size() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        open_keys(LocalKeys(), split_sealed("1:YQ=="))


async def test_the_list_of_places_is_complete(kit: Kit) -> None:
    """Each binary column is sealed and in the list, or it is a hash."""
    rows = await kit.all(
        "SELECT DISTINCT table_name || '.' || column_name AS name FROM information_schema.columns"
        " c JOIN pg_class p ON p.relname = c.table_name AND NOT p.relispartition"
        " WHERE table_schema = 'core' AND data_type = 'bytea'"
    )
    names = {row["name"] for row in rows}
    hashes = {name for name in names if name.endswith(("hash", "digest", ".domain"))}
    assert names - hashes == {f"{place.table}.{place.column}" for place in PLACES}


async def test_the_key_changes_without_a_stop(kit: Kit) -> None:
    await kit.load(ASHA)
    before = await kit.all("SELECT id, contacts FROM core.people")
    waiting = await kit.all("SELECT count(*) AS n FROM core.index_queue")
    old = kit.cipher
    keys = {number: b"\x07" * 32 for number in (9,)}
    # The old key stays in the ring, so each process reads all values during the change.
    ring = ContactCipher({1: OLD, **keys}, HASH)
    assert ContactCipher({1: OLD}, HASH).open(old.seal("x")) == "x"
    assert ring.has_old_keys
    assert ring.open(before[0]["contacts"]) == old.open(before[0]["contacts"])

    calls = 0

    def moved() -> None:
        nonlocal calls
        calls += 1

    count = await reseal(kit.database, ring, moved)
    assert count >= 2  # The person and its source.
    assert calls >= 2
    assert set(await count_by_key(kit.database)) == {9}
    only_new = ContactCipher(keys, HASH)
    [after] = await kit.all("SELECT id, contacts FROM core.people")
    assert only_new.open(after["contacts"]) == old.open(before[0]["contacts"])
    # The words did not change, so the index has no new work.
    assert await kit.all("SELECT count(*) AS n FROM core.index_queue") == waiting
    assert await reseal(kit.database, ring) == 0


async def test_only_a_ring_with_an_old_key_queues_the_work(kit: Kit) -> None:
    find = "SELECT count(*) AS n FROM core.jobs WHERE kind = 'keys.reseal'"
    [start] = await kit.all(find)
    await queue_reseal(kit.database, ContactCipher({1: KEY}, HASH))
    assert await kit.all(find) == [start]
    for _ in range(2):
        await queue_reseal(kit.database, ContactCipher({1: KEY, 2: HASH}, HASH))
    [row] = await kit.all(find)
    assert row["n"] == start["n"] + 1
