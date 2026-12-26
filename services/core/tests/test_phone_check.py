import pytest

from prooflead.checks.phone import LineType, line_type


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("+919812345678", LineType.mobile),
        ("+442079460958", LineType.fixed_line),
        ("+12125550123", LineType.fixed_line_or_mobile),
        ("+18005550123", LineType.toll_free),
        # Without a country, nobody can know the type.
        ("9812345678", LineType.unknown),
        ("+999123", LineType.unknown),
        ("not a number", LineType.unknown),
        ("", LineType.unknown),
    ],
)
def test_the_line_type(number: str, expected: LineType) -> None:
    assert line_type(number) == expected


def test_the_words_are_the_words_of_the_import() -> None:
    from prooflead.imports.normalise import _LINE_TYPES

    assert {*_LINE_TYPES.values(), "unknown"} == {str(kind) for kind in LineType}
