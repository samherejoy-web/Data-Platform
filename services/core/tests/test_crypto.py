import secrets

import pytest
from cryptography.exceptions import InvalidTag

from prooflead.crypto import ContactCipher, read_keys

HASH_KEY = secrets.token_bytes(32)
OLD, NEW = secrets.token_bytes(32), secrets.token_bytes(32)


@pytest.fixture
def cipher() -> ContactCipher:
    return ContactCipher({1: OLD}, HASH_KEY)


def test_a_sealed_value_opens_again(cipher: ContactCipher) -> None:
    first, second = cipher.seal("asha@company.example"), cipher.seal("asha@company.example")

    assert first != second
    assert b"asha" not in first
    assert cipher.open(first) == cipher.open(second) == "asha@company.example"


def test_a_changed_byte_is_an_error(cipher: ContactCipher) -> None:
    sealed = bytearray(cipher.seal("asha@company.example"))
    sealed[-1] ^= 1

    with pytest.raises(InvalidTag):
        cipher.open(bytes(sealed))


def test_an_old_key_still_opens_after_a_new_key(cipher: ContactCipher) -> None:
    old = cipher.seal("a")
    both = ContactCipher({1: OLD, 2: NEW}, HASH_KEY)

    assert both.open(old) == "a"
    # The highest number is the key for new values.
    assert ContactCipher({2: NEW}, HASH_KEY).open(both.seal("b")) == "b"


def test_an_unknown_key_is_an_error(cipher: ContactCipher) -> None:
    with pytest.raises(ValueError, match="key 2"):
        cipher.open(ContactCipher({2: NEW}, HASH_KEY).seal("a"))


def test_a_digest_depends_on_the_kind_and_the_key(cipher: ContactCipher) -> None:
    digest = cipher.digest("email", "x")

    assert len(digest) == 32
    assert digest == cipher.digest("email", "x")
    assert digest != cipher.digest("phone", "x")
    # The border between the kind and the value counts.
    assert cipher.digest("ab", "c") != cipher.digest("a", "bc")
    assert digest != ContactCipher({1: OLD}, NEW).digest("email", "x")


def test_the_keys_come_from_one_line() -> None:
    assert read_keys(f"1:{OLD.hex()}, 2:{NEW.hex()}") == {1: OLD, 2: NEW}


@pytest.mark.parametrize("line", ["", "1", "1:zz", "1:abcd", f"0:{'a' * 64}", f"1:{'a' * 64}," * 2])
def test_a_bad_key_line_is_an_error_without_the_value(line: str) -> None:
    with pytest.raises(ValueError, match="number:64 hexadecimal digits") as raised:
        read_keys(line)
    assert "zz" not in str(raised.value)


def test_a_value_of_an_old_key_is_not_current() -> None:
    old = ContactCipher({1: bytes(32)}, bytes(32))
    new = ContactCipher({1: bytes(32), 2: bytes(range(32))}, bytes(32))
    sealed = old.seal("x")
    assert old.is_current(sealed)
    assert not new.is_current(sealed)
    assert new.is_current(new.seal("x"))
