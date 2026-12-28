import re
import unicodedata

import phonenumbers
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from prooflead.fields.models import FieldType
from prooflead.fields.seed import starting_fields
from prooflead.imports import normalise
from prooflead.imports.normalise import (
    FLAG_CODES,
    Clean,
    MatchKey,
    Phone,
    canonical_linkedin,
    clean_record,
    company_match_name,
    parse_phone,
)

TYPES = {field.key: (str(field.entity), str(field.type)) for field in starting_fields()}


def clean(**values: str) -> Clean:
    return clean_record(values, TYPES)


def keys(record: Clean, kind: str) -> list[str]:
    return [key.value for key in record.keys if key.kind == kind]


# Names: S-E01 and S-E02


def test_a_name_is_nfc_and_keeps_its_script() -> None:
    record = clean(first_name="Jose\u0301", last_name="\u0936\u0930\u094d\u092e\u093e")
    assert record.person["first_name"] == "Jos\u00e9"
    assert record.person["last_name"] == "\u0936\u0930\u094d\u092e\u093e"
    assert unicodedata.is_normalized("NFC", str(record.person["full_name"]))


def test_a_mononym_is_good() -> None:
    record = clean(first_name="Rekha")
    assert record.reject is None
    assert record.person == {"first_name": "Rekha", "full_name": "Rekha"}


@pytest.mark.parametrize(
    ("raw", "honorific", "name"),
    [
        ("Dr. Asha Rao", "Dr", "Asha Rao"),
        ("Dr.Asha Rao", "Dr", "Asha Rao"),
        ("shri Asha Rao", "Shri", "Asha Rao"),
        ("Smt. Asha Rao", "Smt", "Asha Rao"),
        ("Prof. Dr. Asha Rao", "Prof Dr", "Asha Rao"),
        ("MS Dhoni", None, "MS Dhoni"),  # initials
        ("Ms Asha Rao", "Ms", "Asha Rao"),
        ("Drew Rao", None, "Drew Rao"),
        ("R. K. Sharma", None, "R. K. Sharma"),
        ("Sharma, R K", None, "Sharma, R K"),
    ],
)
def test_honorific(raw: str, honorific: str | None, name: str) -> None:
    person = clean(full_name=raw).person
    assert person.get("honorific") == honorific
    assert person["full_name"] == name


def test_an_honorific_in_the_first_name() -> None:
    person = clean(first_name="Dr", last_name="Rao").person
    assert person == {"honorific": "Dr", "last_name": "Rao", "full_name": "Rao"}


def test_two_name_orders_have_the_same_key() -> None:
    phone = {"mobile_phone": "+91 98765 00001"}
    one = clean(full_name="Dr. R. K. Sharma", **phone)
    two = clean(full_name="Sharma, R K", **phone)
    assert keys(one, "phone_name") == keys(two, "phone_name") != []


# Emails: S-E03 to S-E05


@pytest.mark.parametrize(
    ("raw", "stored"),
    [
        (" Asha.Rao@Acme.EXAMPLE ", "Asha.Rao@acme.example"),
        ("asha\u200b@acme.example", "asha@acme.example"),
        ("asha\u00ad@acme.example", "asha@acme.example"),
        ("asha @ acme.example", "asha@acme.example"),
        ("mailto:asha@acme.example", "asha@acme.example"),
        ("Asha Rao <asha@acme.example>", "asha@acme.example"),
        ("asha@m\u00fcller.example", "asha@xn--mller-kva.example"),
        ("asha+news@acme.example", "asha+news@acme.example"),
        ("asha@acme.example; b@acme.example", "asha@acme.example"),
    ],
)
def test_email(raw: str, stored: str) -> None:
    record = clean(primary_email=raw)
    assert record.person["primary_email"] == stored
    assert keys(record, "email") == [stored.lower()]


@pytest.mark.parametrize(
    "raw",
    [
        "asha",
        "asha@",
        "@acme.example",
        "asha@acme",
        "asha..rao@acme.example",
        ".asha@acme.example",
        "asha rao@acme.example",
        "asha@-acme.example",
        "asha@acme.123",
        "a" * 65 + "@acme.example",
        "a@" + "b" * 260 + ".example",
        "a@b@acme.example",
    ],
)
def test_a_malformed_email_is_refused(raw: str) -> None:
    record = clean(first_name="Asha", primary_email=raw)
    assert not any(key.startswith("primary_email") for key in record.person)
    assert record.flags == ["invalid:primary_email"]
    assert keys(record, "email") == []


def test_plus_addressing_and_two_values_get_a_flag() -> None:
    assert clean(primary_email="a+b@acme.example").flags == ["plus_address:primary_email"]
    two = clean(primary_email="asha@acme.example, ravi@acme.example")
    assert two.flags == ["extra_value:primary_email"]


def test_a_role_address_makes_no_key() -> None:
    record = clean(first_name="Asha", primary_email="Info@acme.example")
    assert record.person["primary_email_role_account"] is True
    assert record.flags == ["role_account:primary_email"]
    assert keys(record, "email") == []


@pytest.mark.parametrize("local", ["sales", "hr", "support", "sales.india", "hr-team", "info2"])
def test_role_words(local: str) -> None:
    email = f"{local}@acme.example"
    assert clean(first_name="A", secondary_email=email).person["secondary_email_role_account"]


def test_a_free_domain_gets_a_flag_and_a_key() -> None:
    record = clean(primary_email="asha.rao@rediffmail.com")
    assert record.person["primary_email_free_domain"] is True
    assert record.person["primary_email_role_account"] is False
    assert record.flags == ["free_domain:primary_email"]
    assert keys(record, "email") == ["asha.rao@rediffmail.com"]


def test_a_disposable_domain_gets_a_flag() -> None:
    record = clean(primary_email="asha.rao@mailinator.com")
    assert record.flags == ["disposable_domain:primary_email"]


@pytest.mark.parametrize(
    ("raw", "status"),
    [
        ("Verified", "Deliverable"),
        ("valid", "Deliverable"),
        ("Catch-All", "Risky"),
        ("bounced", "Undeliverable"),
        ("something else", "Unknown"),
    ],
)
def test_an_email_status_uses_the_product_words(raw: str, status: str) -> None:
    record = clean(primary_email="asha@acme.example", primary_email_status=raw)
    person = record.person
    assert person["primary_email_status"] == status
    # "Risky" alone does not say that the domain accepts each address.
    assert record.derived == ({"primary_email_catch_all": True} if raw == "Catch-All" else {})


# Phones: S-E06


@pytest.mark.parametrize(
    ("raw", "country", "e164", "line_type"),
    [
        ("+91 98765 00001", None, "+919876500001", "mobile"),
        ("919876500001", "India", "+919876500001", "mobile"),
        ("09876500001", "India", "+919876500001", "mobile"),
        ("98765-00001", "IN", "+919876500001", "mobile"),
        ("9876500001.0", "IN", "+919876500001", "mobile"),
        ("'+91-9876500001", None, "+919876500001", "mobile"),
        ("0091 98765 00001", None, "+919876500001", "mobile"),
        ("\uff0b91 98765 00001", None, "+919876500001", "mobile"),
        ("022-25550123", "India", "+912225550123", "fixed line"),
        ("(415) 555-0132", "US", "+14155550132", "fixed line or mobile"),
        ("1-415-555-0132", "United States", "+14155550132", "fixed line or mobile"),
        ("+1 415 555 0132", "India", "+14155550132", "fixed line or mobile"),
        ("Mob: 98765 00001", "India", "+919876500001", "mobile"),
        ("800-555-0100", "US", "+18005550100", "toll free"),
    ],
)
def test_phone(raw: str, country: str | None, e164: str, line_type: str) -> None:
    assert parse_phone(raw, country) == Phone(e164, None, line_type, "valid")


@pytest.mark.parametrize(
    "raw",
    ["415-555-0132 x123", "4155550132 ext 123", "415 555 0132 Extn. 123", "(415)5550132#123"],
)
def test_extension(raw: str) -> None:
    assert parse_phone(raw, "US") == Phone("+14155550132", "123", "fixed line or mobile", "valid")


@pytest.mark.parametrize("raw", ["98765 00001", "919876500001", "4155550132"])
def test_a_phone_without_a_country_is_unknown(raw: str) -> None:
    assert parse_phone(raw, None) == Phone(None, None, None, "unknown")
    assert parse_phone(raw, "Atlantis") == Phone(None, None, None, "unknown")


@pytest.mark.parametrize(
    ("raw", "country"),
    [
        ("0000000000", None),
        ("0000000000", "India"),
        ("9999999999", "India"),
        ("+91 99999 99999", None),
        ("999-999-9999", "US"),
        ("911-555-0100", "US"),
        ("123-555-0100", "US"),
        ("1234567890", "India"),
        ("0123456789", "India"),
        ("25550123", "India"),  # a landline without its STD code
        ("9.87654E+09", "India"),
        ("call Asha", "India"),
        ("123", None),
        ("", "India"),
        ("9" * 400, "India"),
        ("+", None),
    ],
)
def test_a_bad_phone_is_refused(raw: str, country: str | None) -> None:
    assert parse_phone(raw, country) is None


def test_phone_fields_of_a_record() -> None:
    record = clean(first_name="Asha", country="US", work_phone="415-555-0132 x12")
    assert record.person | {"first_name": "", "full_name": ""} == {
        "first_name": "",
        "full_name": "",
        "country": "US",
        "work_phone": "+14155550132",
        "work_phone_extension": "12",
        "work_phone_line_type": "fixed line or mobile",
        "work_phone_format_status": "valid",
    }
    assert keys(record, "phone_name") == ["+14155550132|asha"]


def test_an_unknown_phone_keeps_its_digits_and_makes_no_key() -> None:
    record = clean(first_name="Asha", mobile_phone="98765 00001", company_country="India")
    assert record.person["mobile_phone"] == "9876500001"
    assert record.person["mobile_phone_format_status"] == "unknown"
    assert record.flags == ["unknown_country:mobile_phone", "no_identity:company"]
    assert keys(record, "phone_name") == []


def test_a_cell_with_two_phones_keeps_the_first() -> None:
    record = clean(first_name="Asha", mobile_phone="+919876500001 / +919876500002")
    assert record.person["mobile_phone"] == "+919876500001"
    assert record.flags == ["extra_value:mobile_phone"]


def test_the_number_of_the_company_is_shared() -> None:
    record = clean(
        first_name="Asha",
        company_name="Acme",
        work_phone="+14155550132",
        company_phone="+1 415-555-0132",
    )
    assert record.person["work_phone_shared"] is True
    assert record.company["company_phone"] == "+14155550132"
    assert keys(record, "phone_name") == []


# Companies: S-E08


@pytest.mark.parametrize(
    ("one", "two"),
    [
        ("Acme Pvt Ltd", "ACME Private Limited"),
        ("Acme Pvt. Ltd.", "Acme (P) Ltd"),
        ("Acme, Inc.", "Acme LLC"),
        ("Acme L.L.P.", "acme"),
        ("M/s Acme Traders", "Acme Traders"),
        ("Tiffin & Sons Co.", "Tiffin and Sons"),
        ("I.B.M. Corp", "IBM Corporation"),
        ("Caf\u00e9 Rouge", "Cafe Rouge"),
    ],
)
def test_the_same_match_name(one: str, two: str) -> None:
    assert company_match_name(one) == company_match_name(two) != ""


@pytest.mark.parametrize(
    ("one", "two"),
    [
        ("Acme India Pvt Ltd", "Acme Pvt Ltd"),
        ("Acme Foods", "Acme Steel"),
        ("\u0930\u093e\u092e", "\u0930\u092e"),
    ],
)
def test_a_different_match_name(one: str, two: str) -> None:
    assert company_match_name(one) != company_match_name(two)


def test_a_name_of_only_legal_words_stays() -> None:
    assert company_match_name("The Limited") == "the limited"
    assert company_match_name("???") == ""


def test_company_keys() -> None:
    record = clean(
        company_name="Acme Pvt Ltd",
        website="WWW.Acme.example/about",
        company_country="India",
        company_linkedin_url="linkedin.com/company/Acme/",
        cin="u12345mh2010ptc123456",
    )
    assert record.reject is None
    assert record.person == {}
    assert record.company["company_name"] == "Acme Pvt Ltd"
    assert record.company["website"] == "https://WWW.Acme.example/about"
    assert record.company["domain"] == "acme.example"
    assert record.keys == [
        MatchKey("cin", "U12345MH2010PTC123456", "company"),
        MatchKey("domain", "acme.example", "company"),
        MatchKey("company_linkedin", "https://www.linkedin.com/company/acme", "company"),
        MatchKey("company_name_country", "acme|IN", "company"),
    ]


@pytest.mark.parametrize("site", ["facebook.com/acme", "https://acme.blogspot.com", "gmail.com"])
def test_a_shared_site_is_not_a_company_domain(site: str) -> None:
    record = clean(company_name="Acme", website=site)
    assert "domain" not in record.company
    assert keys(record, "domain") == []
    assert record.flags == ["shared_domain:website"]


def test_a_placeholder_is_not_a_company() -> None:
    record = clean(first_name="Asha", company_name="Self-Employed", company_country="India")
    assert record.company == {}
    assert record.flags == ["not_a_company:company_name", "no_identity:company"]


def test_name_company_city_key() -> None:
    values = {"full_name": "Asha Rao", "city": "New  Delhi"}
    record = clean(**values, domain="https://acme.example/")
    assert record.company["domain"] == "acme.example"
    assert keys(record, "name_company_city") == ["asha rao|acme.example|new delhi"]
    # A name and a company name are too weak without the domain.
    assert keys(clean(**values, company_name="Acme"), "name_company_city") == []


# LinkedIn


@pytest.mark.parametrize(
    ("url", "result"),
    [
        ("https://in.linkedin.com/in/Asha-Rao/?trk=x", ("person", "in/asha-rao")),
        ("linkedin.com/in/asha-rao/details/skills", ("person", "in/asha-rao")),
        ("http://www.linkedin.com/in/jos%C3%A9", ("person", "in/jos%C3%A9")),
        ("www.linkedin.com/in/jos\u00e9", ("person", "in/jos%C3%A9")),
        ("linkedin.com/company/Acme", ("company", "company/acme")),
        ("linkedin.com/school/acme", ("company", "school/acme")),
    ],
)
def test_linkedin(url: str, result: tuple[str, str]) -> None:
    kind, path = result
    assert canonical_linkedin(url) == (kind, "https://www.linkedin.com/" + path)


def test_a_linkedin_member_code_keeps_its_case() -> None:
    code = "ACoAAB" + "xY9" * 12
    assert canonical_linkedin(f"linkedin.com/in/{code}") == (
        "person",
        f"https://www.linkedin.com/in/{code}",
    )


@pytest.mark.parametrize(
    "url",
    [
        "",
        "linkedin.com",
        "linkedin.com/in/",
        "linkedin.com/sales/lead/1",
        "notlinkedin.com/in/asha",
        "linkedin.com.evil.example/in/asha",
        "https://evil.example/linkedin.com/in/asha",
        "http://[linkedin.com/in/asha",
    ],
)
def test_not_a_linkedin_profile(url: str) -> None:
    assert canonical_linkedin(url) is None


def test_a_linkedin_url_of_the_wrong_kind_is_refused() -> None:
    record = clean(first_name="Asha", person_linkedin_url="linkedin.com/company/acme")
    assert "person_linkedin_url" not in record.person
    assert record.flags == ["invalid:person_linkedin_url"]


# Junk and limits: S-E13 and S-E15


@pytest.mark.parametrize("raw", ["N/A", "n/a", "xxx", "XXXX", "-", "#N/A", "...", "\u200b-"])
def test_junk_is_refused(raw: str) -> None:
    record = clean(first_name=raw, company_name=raw)
    assert (record.person, record.company, record.keys) == ({}, {}, [])
    assert record.reject == "junk"


@pytest.mark.parametrize(
    "raw", ["test@test.com", "xxx@xxx.com", "abc@abc.com", "noemail@a.example"]
)
def test_a_junk_email_is_refused(raw: str) -> None:
    assert clean(primary_email=raw).reject == "junk"
    record = clean(first_name="Asha", primary_email=raw)
    assert record.reject is None
    assert record.flags == ["junk:primary_email"]


@pytest.mark.parametrize("name", ["Null", "Na", "Nil", "Xi", "Test"])
def test_a_real_surname_is_not_junk(name: str) -> None:
    assert clean(first_name="Asha", last_name=name).person["last_name"] == name


def test_no_identity() -> None:
    assert clean().reject == "no_identity"
    assert clean(first_name=" ", company_name="").reject == "no_identity"
    record = clean(title="CEO", city="Pune", employee_count="12")
    assert record.reject == "no_identity"
    assert (record.person, record.company) == ({}, {})


def test_a_long_value_is_cut_with_a_flag() -> None:
    record = clean(
        company_name="A" * 600, description="b " * 20_000, website="a.example/" + "c" * 3000
    )
    assert len(str(record.company["company_name"])) == 500
    assert len(str(record.company["description"])) <= 5000
    assert "website" not in record.company  # a part of a URL is a different URL
    assert record.flags == [
        "truncated:company_name",
        "truncated:description",
        "invalid:website",
    ]


# Other values


def test_values_get_the_type_of_the_field() -> None:
    record = clean(
        company_name="Acme",
        employee_count="1,200",
        founded_year="about 1990",
        technologies="Java; Go;Java",
        latest_funding_date="2026-12-24",
    )
    assert record.company["employee_count"] == 1200
    assert record.company["technologies"] == ["Java", "Go"]
    assert str(record.company["latest_funding_date"]) == "2026-12-24"
    assert record.flags == ["invalid:founded_year"]


def test_a_title_fills_the_hierarchy() -> None:
    person = clean(first_name="Asha", title="Sr. Mgr - IT Infra", country="India").person
    assert person["title"] == "Sr. Mgr - IT Infra"
    assert person["seniority"] == "Manager"
    assert person["seniority_rank"] == 6
    assert person["management_level"] == "Management"
    assert person["department"] == "Information Technology"
    assert person["sub_department"] == "Infrastructure"
    assert person["job_function"] == "Technology"


def test_the_country_of_the_company_helps_the_title_but_not_the_phone() -> None:
    record = clean(first_name="Asha", title="Executive", company_name="A", company_country="India")
    assert record.person["seniority_rank"] == 8


def test_an_unclear_title_keeps_the_values_of_the_source() -> None:
    person = clean(first_name="A", title="Ninja", seniority="Director", department="Sales").person
    assert person["seniority"] == "Director"
    assert "seniority_rank" not in person
    assert person["department"] == "Sales"
    unclear = clean(first_name="A", title="Ninja").person
    assert (unclear["seniority"], unclear["seniority_rank"]) == ("Unknown", 10)


def test_a_record_without_a_title_has_no_seniority() -> None:
    # A new file without titles must not replace a good seniority.
    assert "seniority" not in clean(first_name="Asha").person


def test_an_unknown_field_is_ignored() -> None:
    record = clean_record({"first_name": "Asha", "secret": "x"}, TYPES)
    assert record.flags == ["unknown_field"]
    assert "secret" not in record.person


def test_all_derived_keys_are_real_fields() -> None:
    for key, entity in normalise.DERIVED_FIELDS.items():
        assert TYPES[key][0] == entity


def test_the_text_form_of_a_record_has_no_contact_value() -> None:
    record = clean(primary_email="asha@acme.example", mobile_phone="+919876500001")
    text = repr(record) + repr(record.keys) + repr(parse_phone("+919876500001", None))
    assert "asha" not in text
    assert "98765" not in text


DIRTY = st.one_of(
    st.text(max_size=80),
    st.text(alphabet="+0123456789 ()-.xX#/", max_size=40),
    st.text(alphabet="ab@.+<>;, :/%\u200b\u00ad\u00fc", max_size=40),
    st.sampled_from(["N/A", "Dr", "Dr.", "Ltd", "India", "US", "CEO", "http://[", "@", "x" * 9000]),
    st.from_regex(r"https?://([a-z]+\.)?linkedin\.com/(in|company)/.{0,20}"),
)


@settings(deadline=None, max_examples=600)
@given(st.dictionaries(st.sampled_from(sorted(TYPES)), DIRTY, max_size=12))
def test_clean_record_never_raises_or_repeats_a_value(values: dict[str, str]) -> None:
    record = clean_record(values, TYPES)
    # Each flag is a fixed code and a field key, so no flag can contain a raw value.
    for flag in record.flags:
        code, _, key = flag.partition(":")
        assert code in FLAG_CODES
        assert key in TYPES or key in ("", "person", "company")
    assert record.reject in (None, "no_identity", "junk")
    assert (record.reject is None) == bool(record.person or record.company)
    for entity, part in (("person", record.person), ("company", record.company)):
        for key, value in part.items():
            assert TYPES[key][0] == entity
            assert value is not None and value != ""
            if TYPES[key][1] == FieldType.phone:
                assert re.fullmatch(r"\+?[0-9]+", str(value))


@settings(deadline=None, max_examples=300)
@given(st.from_regex(r"\+(1|91|44|49|39)[0-9]{6,12}", fullmatch=True))
def test_a_phone_agrees_with_the_library(raw: str) -> None:
    number = phonenumbers.parse(raw)
    phone = parse_phone(raw, None)
    if phone is None:
        same_digit = len(set(str(number.national_number))) == 1
        assert (
            same_digit
            or str(number.national_number) in "01234567890"
            or not phonenumbers.is_valid_number(number)
        )
    else:
        assert phonenumbers.is_valid_number(number)
        assert phone.e164 == phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


@settings(deadline=None, max_examples=300)
@given(st.text(), st.none() | st.text(max_size=20))
def test_the_small_functions_never_raise(text: str, country: str | None) -> None:
    parse_phone(text, country)
    canonical_linkedin(text)
    company_match_name(text)


def test_a_free_text_keeps_no_email_address() -> None:
    """Else the index and the table show a contact value without a payment."""
    record = clean(
        full_name="Asha Rao",
        headline="Sales lead, write to asha.rao+x@acme.co.in or call",
        title="CTO @ Acme",
    )
    assert record.person["headline"] == "Sales lead, write to [address removed] or call"
    assert record.person["title"] == "CTO @ Acme"
    assert record.flags == ["address_in_text:headline"]
    assert "address_in_text" in FLAG_CODES
