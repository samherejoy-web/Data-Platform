"""Makes one clean record from the raw values of one row. See mvp1.txt section 6.3.

clean_record accepts all text and never raises. A flag has a fixed code and a field key,
and never a raw value, because raw values are personal data.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import quote, unquote

import phonenumbers
from phonenumbers import COUNTRY_CODE_TO_REGION_CODE, PhoneNumberType

from prooflead.fields.coerce import coerce_value
from prooflead.fields.models import FieldType, clean_text
from prooflead.imports.countries import country_code
from prooflead.imports.titles import classify

FLAG_CODES = frozenset(
    {
        "junk",  # the value is a filler, for example N/A
        "invalid",  # the value does not have the type or the form of the field
        "truncated",
        "extra_value",  # the cell has two or more values, and only the first one stays
        "role_account",
        "free_domain",
        "disposable_domain",
        "plus_address",
        "unknown_country",  # a phone number without a country
        "shared_domain",  # a website such as facebook.com, which is not the domain of a company
        "not_a_company",  # for example "Self-employed"
        "no_identity",  # the values of this entity were removed, because nothing identifies it
        "unknown_field",
        "address_in_text",  # an email address was removed from a free text
    }
)

# The fields that clean_record fills although the file does not have them.
DERIVED_FIELDS = {
    "full_name": "person",
    "honorific": "person",
    "normalised_title": "person",
    "job_specialty": "person",
    "sub_department": "person",
    "department": "person",
    "job_function": "person",
    "seniority": "person",
    "seniority_rank": "person",
    "management_level": "person",
    "board_member": "person",
    "domain": "company",
}
_EMAILS = ("primary_email", "secondary_email", "third_email")
_PHONES = ("mobile_phone", "work_phone", "home_phone", "other_phone")
DERIVED_FIELDS |= {
    f"{key}{end}": "person" for key in _EMAILS for end in ("_role_account", "_free_domain")
}
DERIVED_FIELDS |= {
    f"{key}{end}": "person"
    for key in _PHONES
    for end in ("_extension", "_line_type", "_format_status", "_shared")
}


@dataclass(frozen=True, slots=True)
class MatchKey:
    kind: str
    value: str = field(repr=False)
    entity: str


@dataclass(slots=True)
class Clean:
    """A person or a company without an identity is empty. The text form shows no values."""

    person: dict[str, object] = field(default_factory=dict, repr=False)
    company: dict[str, object] = field(default_factory=dict, repr=False)
    # Values of the person that the key `same_row` must not contain. A file from before these
    # values existed must find its people again.
    derived: dict[str, object] = field(default_factory=dict, repr=False)
    keys: list[MatchKey] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    reject: str | None = None  # no_identity or junk


@dataclass(frozen=True, slots=True)
class Phone:
    """The status is valid or unknown. An unknown number has no country, so it has no E.164 form."""

    e164: str | None = field(repr=False)
    extension: str | None = field(repr=False)
    line_type: str | None
    status: str


# Text

# The longest text of each type. An index of PostgreSQL accepts 500 characters of any script.
_MAX_LENGTH = {FieldType.text: 5000, FieldType.keyword: 500, FieldType.keyword_list: 5000}
_MAX_URL = 2000
_JUNK = re.compile(r"n/a|n\.a\.?|#n/a|#null!|#ref!|#value!|\(null\)|<null>|x{2,}", re.IGNORECASE)
# These words can be a real name, so they are junk only in the other fields.
_JUNK_WORDS = frozenset({"na", "nil", "null", "none", "nan", "unknown", "not available", "tbd"})
_NAMES = frozenset({"first_name", "middle_name", "last_name", "full_name"})


def _plain(value: str) -> str:
    """The text without control characters, in NFC, with single spaces."""
    if not value.isascii():
        value = unicodedata.normalize("NFC", clean_text(value))
    elif not value.isprintable():
        value = clean_text(value)
    return " ".join(value.split())


def _is_junk(text: str, key: str) -> bool:
    if _JUNK.fullmatch(text):
        return True
    if key in _NAMES:
        return not any(char.isalpha() for char in text)
    return text.lower() in _JUNK_WORDS or not any(char.isalnum() for char in text)


def _match_words(text: str) -> list[str]:
    """Lower-case words without accents and marks, to compare names."""
    text = text.lower()
    if not text.isascii():
        # The marks of Indian scripts are part of the word. Only Latin accents go.
        folded = unicodedata.normalize("NFKD", text)
        folded = "".join(char for char in folded if not "\u0300" <= char <= "\u036f")
        text = "".join(
            char if unicodedata.category(char)[0] in "LMN" else " "
            for char in unicodedata.normalize("NFC", folded.replace(".", " "))
        )
        return text.split()
    return _NOT_WORD.sub(" ", text).split()


_NOT_WORD = re.compile(r"[^a-z0-9]+")

# Names

_HONORIFICS = {
    "dr": "Dr",
    "mr": "Mr",
    "mrs": "Mrs",
    "ms": "Ms",
    "miss": "Miss",
    "mx": "Mx",
    "prof": "Prof",
    "professor": "Prof",
    "shri": "Shri",
    "smt": "Smt",
    "shrimati": "Smt",
    "capt": "Capt",
    "rev": "Rev",
}
_HONORIFIC = re.compile(rf"({'|'.join(_HONORIFICS)})(?:\.\s*|\s+|$)", re.IGNORECASE)
_DEGREES = frozenset({"phd", "mba", "cpa", "cfa", "pmp"})


def _split_honorific(name: str) -> tuple[list[str], str]:
    found: list[str] = []
    while match := _HONORIFIC.match(name):
        if match[0].rstrip() == "MS" and match.end() < len(name):
            break  # "MS Dhoni": these are initials
        found.append(_HONORIFICS[match[1].lower()])
        name = name[match.end() :]
    return found, name


def _names(person: dict[str, object]) -> str:
    """Moves the honorific to its field, fills the full name and returns the name to compare."""
    honorifics: list[str] = []
    for key in ("first_name", "full_name"):
        if key in person:
            found, rest = _split_honorific(str(person[key]))
            honorifics = honorifics or found
            if rest:
                person[key] = rest
            else:
                del person[key]
    if honorifics:
        person.setdefault("honorific", " ".join(dict.fromkeys(honorifics)))
    parts = [str(person[k]) for k in ("first_name", "middle_name", "last_name") if k in person]
    if parts and "full_name" not in person:
        person["full_name"] = " ".join(parts)
    if "first_name" in person and "last_name" in person:
        name = f"{person['first_name']} {person['last_name']}"
    else:
        name = str(person.get("full_name", ""))
    # Files write "Asha Rao" and "Rao, Asha", so the order does not count.
    return " ".join(sorted(word for word in _match_words(name) if word not in _DEGREES))


# Emails

_EMAIL_SEPARATOR = re.compile(r"[;,|]|\s+(?=[^@\s]+@)")
_LOCAL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*")
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN = re.compile(rf"(?:{_LABEL}\.)+(?:[a-z]{{2,63}}|xn--[a-z0-9-]{{1,59}})")
_ROLE = re.compile(
    r"(?:info|sales|hr|support|admin|administrator|contact|contactus|enquiry|enquiries|inquiry|"
    r"help|helpdesk|careers?|jobs|recruitment|marketing|accounts?|billing|finance|office|mail|"
    r"hello|team|service|customercare|customerservice|webmaster|postmaster|hostmaster|abuse|"
    r"noreply|no-reply|donotreply|feedback|media|press|legal|purchase|reception|orders|query)"
    r"(?:[._-].*|[0-9]*)"
)
_FREE_DOMAINS = frozenset(
    "gmail.com googlemail.com yahoo.com yahoo.co.in yahoo.in yahoo.co.uk ymail.com rocketmail.com "
    "outlook.com outlook.in hotmail.com hotmail.co.uk live.com live.in msn.com rediffmail.com "
    "rediff.com proton.me protonmail.com pm.me icloud.com me.com mac.com aol.com gmx.com gmx.de "
    "gmx.net zoho.com zohomail.in mail.com yandex.com yandex.ru mail.ru qq.com 163.com "
    "comcast.net verizon.net att.net sbcglobal.net bellsouth.net cox.net sify.com "
    "in.com indiatimes.com fastmail.com hey.com tutanota.com web.de".split()
)
_DISPOSABLE_DOMAINS = frozenset(
    "mailinator.com guerrillamail.com 10minutemail.com tempmail.com temp-mail.org yopmail.com "
    "trashmail.com throwawaymail.com sharklasers.com getnada.com maildrop.cc dispostable.com "
    "fakeinbox.com mintemail.com".split()
)
_JUNK_LOCALS = frozenset(
    "test none null noemail nomail notavailable dummy sample example asdf fake".split()
)
_JUNK_DOMAINS = frozenset("test.com example.com example.org example.net".split())
_JUNK_PAIRS = frozenset("abc xyz na asd".split())  # for example abc@abc.com
_X_ONLY = re.compile(r"x{2,}")
# The product words of spec section 8. The words of a source can say more than a check can know.
_EMAIL_STATUS = {
    **dict.fromkeys(("deliverable", "valid", "verified", "ok", "good", "active"), "Deliverable"),
    **dict.fromkeys(
        ("risky", "catch all", "accept all", "guessed", "extrapolated", "questionable"), "Risky"
    ),
    **dict.fromkeys(
        ("undeliverable", "invalid", "bounced", "bounce", "hard bounce", "bad"), "Undeliverable"
    ),
}


def host_name(text: str) -> str | None:
    """A host name in lower-case ASCII letters, or None."""
    text = text.lower().rstrip(".")
    if len(text) > 253:
        return None
    if not text.isascii():
        try:
            text = text.encode("idna").decode("ascii")
        except UnicodeError:
            return None
    return text if _DOMAIN.fullmatch(text) else None


def _email(text: str) -> tuple[str | None, bool]:
    """The first address of a cell, and if the cell has more than one."""
    if not text.isascii():
        text = "".join(char for char in text if unicodedata.category(char) != "Cf")
        text = unicodedata.normalize("NFKC", text)
    if "<" in text:
        text = text.partition("<")[2].partition(">")[0]
    text = text.strip(" ;,'\"").rstrip(" .;,").replace(" @", "@").replace("@ ", "@")
    if text[:7].lower() == "mailto:":
        text = text[7:]
    first, *rest = _EMAIL_SEPARATOR.split(text)
    if not text or (rest and "@" not in first):  # "asha rao@acme.example" has a space inside
        return None, False
    local, _, host = first.rpartition("@")
    domain = host_name(host)
    if domain is None or len(local) > 64 or not _LOCAL.fullmatch(local):
        return None, False
    if len(local) + len(domain) > 253:
        return None, False
    return f"{local}@{domain}", any("@" in part for part in rest)


def single_email(text: str) -> str | None:
    """One address in lower-case letters, or None. This is the form of the match key."""
    email, more = _email(text.strip()[:500])
    return None if email is None or more else email.lower()


def email_address(text: str) -> str | None:
    """The first address of a cell, in the form that a record has. None if there is none."""
    return _email(text)[0]


def _is_junk_email(email: str) -> bool:
    local, _, domain = email.lower().partition("@")
    label = domain.partition(".")[0]
    return (
        local in _JUNK_LOCALS
        or (local == label and local in _JUNK_PAIRS)
        or domain in _JUNK_DOMAINS
        or bool(_X_ONLY.fullmatch(local) or _X_ONLY.fullmatch(label))
    )


# Phones

_EXTENSION = re.compile(r"[\s,;]*(?:\bextension|\bextn|\bext|x|#)[\s.:=-]*([0-9]{1,7})\s*$", re.I)
_PHONE_LABEL = re.compile(r"['=\s]*(?:[a-z]{1,9}\s*[.:]+\s*)?", re.IGNORECASE)
_PHONE_SEPARATOR = re.compile(r"[/;,|]")
_PHONE_FORM = re.compile(r"\+?[0-9 ().\-\u2010-\u2015]+")
_NOT_DIGIT = re.compile(r"[^0-9]+")
_LINE_TYPES = {
    PhoneNumberType.MOBILE: "mobile",
    PhoneNumberType.FIXED_LINE: "fixed line",
    PhoneNumberType.FIXED_LINE_OR_MOBILE: "fixed line or mobile",
    PhoneNumberType.TOLL_FREE: "toll free",
    PhoneNumberType.PREMIUM_RATE: "premium rate",
    PhoneNumberType.SHARED_COST: "shared cost",
    PhoneNumberType.VOIP: "voip",
    PhoneNumberType.PERSONAL_NUMBER: "personal number",
    PhoneNumberType.PAGER: "pager",
    PhoneNumberType.UAN: "company number",
    PhoneNumberType.VOICEMAIL: "voicemail",
}


def _phone(raw: str, region: str | None) -> tuple[Phone | None, str]:
    """The phone number, and its digits for a number without a country."""
    text = raw[:100]
    if not text.isascii():
        text = "".join(
            str(unicodedata.decimal(char)) if char.isdecimal() else char
            for char in unicodedata.normalize("NFKC", clean_text(text))
            if unicodedata.category(char) != "Cf"
        )
    text = text[_PHONE_LABEL.match(text).end() :]  # type: ignore[union-attr]
    extension = None
    if match := _EXTENSION.search(text):
        extension = match[1]
        text = text[: match.start()]
    text = _PHONE_SEPARATOR.split(text, maxsplit=1)[0].strip().removesuffix(".0")
    digits = _NOT_DIGIT.sub("", text)
    if not _PHONE_FORM.fullmatch(text) or not 7 <= len(digits) <= 17:
        return None, ""
    if digits.startswith("00") and not text.startswith("+"):
        # The international prefix. No country has a national number that starts with 00.
        digits = digits[2:]
        text = "+" + digits
    if len(set(digits)) == 1 or digits.startswith("00"):
        return None, ""
    if not text.startswith("+") and region is None:
        return Phone(None, extension, None, "unknown"), digits
    try:
        number = phonenumbers.parse(text, region)
    except phonenumbers.NumberParseException:
        return None, ""
    # number_type does the same check as is_valid_number. Two calls take twice the time.
    line_type = _LINE_TYPES.get(phonenumbers.number_type(number))
    national = phonenumbers.national_significant_number(number)
    if line_type is None or len(set(national)) == 1 or national in "01234567890":
        return None, ""
    return Phone(f"+{number.country_code}{national}", extension, line_type, "valid"), digits


def parse_phone(raw: str, country: str | None) -> Phone | None:
    """None means that the text is not a possible phone number. The country is a name or a code."""
    return _phone(raw, country_code(country))[0]


def phone_parts(e164: str) -> tuple[str, str]:
    """The country code and the national number."""
    # No country code is the start of a different one, so this is faster than a second parse.
    size = next(n for n in (1, 2, 3) if int(e164[1 : 1 + n]) in COUNTRY_CODE_TO_REGION_CODE)
    return e164[1 : 1 + size], e164[1 + size :]


# Web addresses

_LINKEDIN = re.compile(
    r"(?:https?:)?/*(?:[a-z0-9-]+\.)*linkedin\.com/+(in|company|school|showcase)/+([^/?#\s]+)",
    re.IGNORECASE,
)
# LinkedIn gives some people a code, and upper-case letters are part of it.
_LINKEDIN_CODE = re.compile(r"AC[a-zA-Z]AA[\w-]{20,}", re.ASCII)
_SLUG = re.compile(r"[\w\u0900-\u0dff.'\u2019&-]*[^\W_][\w\u0900-\u0dff.'\u2019&-]*")
_HOST = re.compile(r"(?:https?://+)?([^/?#:\s@]+)(?::[0-9]+)?(?:[/?#]\S*)?", re.IGNORECASE)
_ADDRESS = re.compile(r"[\w.+'-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+")
HIDDEN_ADDRESS = "[address removed]"
_HAS_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:", re.IGNORECASE)
# Many companies have a page on these sites.
_SHARED_SITES = _FREE_DOMAINS | frozenset(
    "facebook.com fb.com linkedin.com twitter.com x.com instagram.com youtube.com google.com "
    "goo.gl bit.ly linktr.ee wixsite.com wordpress.com blogspot.com weebly.com github.io "
    "business.site indiamart.com justdial.com tradeindia.com exportersindia.com amazon.com "
    "etsy.com yelp.com crunchbase.com medium.com myshopify.com squarespace.com wa.me".split()
)


def canonical_linkedin(url: str) -> tuple[str, str] | None:
    """The kind (person or company) and one standard URL for each LinkedIn page."""
    match = _LINKEDIN.match(url.strip()[:_MAX_URL])
    if not match:
        return None
    path = match[1].lower()
    slug = match[2]
    if not _LINKEDIN_CODE.fullmatch(slug):
        slug = unicodedata.normalize("NFC", unquote(slug)).lower()
        if len(slug) > 200 or not _SLUG.fullmatch(slug):
            return None
        slug = quote(slug, safe="-", errors="replace")
    kind = "person" if path == "in" else "company"
    return kind, f"https://www.linkedin.com/{path}/{slug}"


def _site_domain(url: str) -> str | None:
    match = _HOST.fullmatch(url)
    domain = host_name(match[1]) if match else None
    return domain.removeprefix("www.") if domain else None


def _is_shared_site(domain: str) -> bool:
    parts = domain.split(".")
    return any(".".join(parts[start:]) in _SHARED_SITES for start in range(len(parts) - 1))


def own_domain(text: str) -> str | None:
    """The domain of a company. None for a site or a mail service that many people share."""
    domain = _site_domain(text.strip().removeprefix("@"))
    return None if domain is None or _is_shared_site(domain) else domain


# Companies

_LEGAL_WORDS = frozenset(
    "pvt private ltd limited llp llc inc incorporated corp corporation co company plc lp gmbh "
    "pte pty".split()
)
_INITIALS = re.compile(r"\b(?:\w\.){2,}(?:\w\b)?")
_MESSRS = re.compile(r"m/s\.?\s+", re.IGNORECASE)
_NOT_COMPANIES = frozenset(
    {
        "self employed",
        "selfemployed",
        "self",
        "freelance",
        "freelancer",
        "independent consultant",
        "unemployed",
        "retired",
        "student",
        "confidential",
        "stealth",
        "stealth startup",
        "not applicable",
        "not employed",
        "individual",
        "various",
    }
)
_CIN = re.compile(r"[LU][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6}")


def company_match_name(name: str) -> str:
    """The name without its legal form, to compare companies. It is never for display."""
    name = _MESSRS.sub("", name.strip(), count=1) if name[:8].strip()[:3].lower() == "m/s" else name
    name = _INITIALS.sub(lambda match: match[0].replace(".", ""), name).replace("&", " and ")
    words = _match_words(name)
    end = len(words)
    while end and (
        words[end - 1] in _LEGAL_WORDS
        # "Acme (P) Ltd" and "Tiffin & Co"
        or (end < len(words) and words[end - 1] in ("p", "and"))
    ):
        end -= 1
    if words[:end] in ([], ["the"]):
        return " ".join(words)  # "The Limited": the legal words are the name
    return " ".join(words[words[0] == "the" : end])


# Records


_LINKEDIN_KINDS = {"person_linkedin_url": "person", "company_linkedin_url": "company"}


class _Cleaner:
    """The work on one row."""

    def __init__(self) -> None:
        self.record = Clean()
        self.saw_junk = False

    def flag(self, code: str, key: str = "") -> None:
        self.record.flags.append(f"{code}:{key}" if key else code)

    def value(self, key: str, field_type: str, raw: str) -> object:
        """The clean value of one cell. None means that no value stays."""
        text = _plain(raw)
        if not text:
            return None
        if _is_junk(text, key):
            self.saw_junk = True
            self.flag("junk", key)
            return None
        if field_type in (FieldType.keyword, FieldType.text, FieldType.keyword_list):
            text = self._without_addresses(key, text)
        if field_type in (FieldType.keyword, FieldType.text):
            return self._cut(key, text, _MAX_LENGTH[FieldType(field_type)])
        if field_type == FieldType.email:
            return self._email(key, text)
        if field_type == FieldType.phone:
            return text  # The country is necessary, so phones() reads it later.
        if field_type == FieldType.url:
            return self._url(key, text)
        if field_type == FieldType.keyword_list:
            text = self._cut(key, text, _MAX_LENGTH[FieldType.keyword_list])
        elif field_type == FieldType.integer and text.endswith(".0"):
            text = text[:-2]
        try:
            result = coerce_value(FieldType(field_type), text)
        except ValueError:  # a type that does not exist
            self.flag("invalid", key)
            return None
        if result.error:
            self.flag("invalid", key)
        return result.value

    def _without_addresses(self, key: str, text: str) -> str:
        """An email in a free text is a contact value that nobody paid for."""
        if "@" not in text:
            return text
        found = _ADDRESS.sub(HIDDEN_ADDRESS, text)
        if found != text:
            self.flag("address_in_text", key)
        return found

    def _cut(self, key: str, text: str, limit: int) -> str:
        if len(text) <= limit:
            return text
        self.flag("truncated", key)
        return text[:limit].rstrip()

    def _email(self, key: str, text: str) -> str | None:
        email, more = _email(text)
        if email is None:
            self.flag("invalid", key)
            return None
        if _is_junk_email(email):
            self.saw_junk = True
            self.flag("junk", key)
            return None
        if more:
            self.flag("extra_value", key)
        return email

    def _url(self, key: str, text: str) -> str | None:
        if kind := _LINKEDIN_KINDS.get(key):
            found = canonical_linkedin(text)
            if found and found[0] == kind:
                return found[1]
        elif len(text) <= _MAX_URL:
            if not _HAS_SCHEME.match(text) and _site_domain(text):
                text = "https://" + text.lstrip("/")
            url = coerce_value(FieldType.url, text).value
            if url:
                return str(url)
        self.flag("invalid", key)
        return None

    def emails(self, person: dict[str, object]) -> Iterable[str]:
        """Sets the email fields, and gives each address that identifies one person."""
        for key in _EMAILS:
            status = person.get(f"{key}_status")
            if status is not None:
                words = " ".join(_match_words(str(status)))
                person[f"{key}_status"] = _EMAIL_STATUS.get(words, "Unknown")
                if words in ("catch all", "accept all"):
                    # Risky does not say this, and a customer must select such an email.
                    self.record.derived[f"{key}_catch_all"] = True
            if key not in person:
                continue
            email = str(person[key]).lower()
            local, _, domain = email.partition("@")
            role = bool(_ROLE.fullmatch(local))
            person[f"{key}_role_account"] = role
            person[f"{key}_free_domain"] = domain in _FREE_DOMAINS
            if role:
                self.flag("role_account", key)
            if domain in _FREE_DOMAINS:
                self.flag("free_domain", key)
            if domain in _DISPOSABLE_DOMAINS:
                self.flag("disposable_domain", key)
            if "+" in local:
                self.flag("plus_address", key)
            if not role:
                yield email

    def phones(self, values: dict[str, object], keys: Iterable[str], region: str | None) -> None:
        for key in keys:
            if key not in values:
                continue
            phone, digits = _phone(str(values[key]), region)
            if phone is None:
                self.flag("invalid", key)
                del values[key]
                continue
            rest = _PHONE_SEPARATOR.split(str(values[key]))[1:]
            if any(len(_NOT_DIGIT.sub("", part)) >= 7 for part in rest):
                self.flag("extra_value", key)
            values[key] = phone.e164 or digits
            if phone.status == "unknown":
                self.flag("unknown_country", key)
            if key in _PHONES:
                values[f"{key}_format_status"] = phone.status
                if phone.extension:
                    values[f"{key}_extension"] = phone.extension
                if phone.line_type:
                    values[f"{key}_line_type"] = phone.line_type

    def company(self, company: dict[str, object]) -> Iterable[MatchKey]:
        """Sets the company fields, and gives the match keys from strong to weak."""
        for key in ("company_name", "legal_name"):
            if key in company and " ".join(_match_words(str(company[key]))) in _NOT_COMPANIES:
                del company[key]
                self.flag("not_a_company", key)
        if "cin" in company:
            cin = str(company["cin"]).upper().replace(" ", "")
            if _CIN.fullmatch(cin):
                company["cin"] = cin
                yield MatchKey("cin", cin, "company")
            else:
                del company["cin"]
                self.flag("invalid", "cin")
        for key in ("domain", "website"):
            if key not in company or (key == "website" and "domain" in company):
                continue
            domain = _site_domain(str(company[key]))
            if domain and not _is_shared_site(domain):
                company["domain"] = domain
            else:
                self.flag("shared_domain" if domain else "invalid", key)
                if key == "domain":
                    del company["domain"]
        if "parent_domain" in company:
            above = own_domain(str(company["parent_domain"]))
            if above:
                company["parent_domain"] = above
            else:
                del company["parent_domain"]
                self.flag("invalid", "parent_domain")
        if "domain" in company:
            yield MatchKey("domain", str(company["domain"]), "company")
        if "company_linkedin_url" in company:
            yield MatchKey("company_linkedin", str(company["company_linkedin_url"]), "company")
        name = company_match_name(str(company.get("company_name") or company.get("legal_name", "")))
        country = company.get("company_country")
        if name and country:
            code = country_code(str(country)) or " ".join(_match_words(str(country)))
            yield MatchKey("company_name_country", f"{name}|{code}", "company")


_COMPANY_IDENTITY = ("company_name", "legal_name", "domain", "company_linkedin_url", "cin")
_TITLE_LEVELS = ("department", "sub_department", "job_specialty", "job_function")


def _title(person: dict[str, object], company: dict[str, object]) -> None:
    """Fills the title hierarchy. Without a title it adds nothing."""
    if "title" not in person:
        return
    country = person.get("country") or company.get("company_country")
    employees = company.get("employee_count")
    result = classify(
        str(person["title"]),
        str(country) if country else None,
        employees if isinstance(employees, int) else None,
    )
    if result.normalised_title:
        person["normalised_title"] = result.normalised_title
    if result.seniority_rank < 10 or "seniority" not in person:
        person["seniority"] = result.seniority
        person["seniority_rank"] = result.seniority_rank
        person["management_level"] = result.management_level
    # The levels must agree, so a different department of the source stops all of them.
    source = person.get("department")
    if source is None or str(source).lower() == str(result.department).lower():
        for key in _TITLE_LEVELS:
            value = getattr(result, key)
            if value is not None:
                person.setdefault(key, value)
    if result.board_member:
        person["board_member"] = True


def clean_record(
    values: dict[str, str], types: dict[str, tuple[str, str]], *, keep: bool = False
) -> Clean:
    """Cleans one row. The types give the entity and the field type for each key.

    With `keep`, a person or a company without an identity keeps its values. A list audit needs
    the title and the country of a row with a bad address. An import must not use it.
    """
    cleaner = _Cleaner()
    record = cleaner.record
    phones: dict[str, list[str]] = {"person": [], "company": []}
    for key, raw in values.items():
        if key not in types:
            cleaner.flag("unknown_field")
            continue
        entity, field_type = types[key]
        value = cleaner.value(key, field_type, raw)
        if value is None:
            continue
        (record.company if entity == "company" else record.person)[key] = value
        if field_type == FieldType.phone:
            phones["company" if entity == "company" else "person"].append(key)

    person, company = record.person, record.company
    name = _names(person)
    cleaner.phones(person, phones["person"], country_code(str(person.get("country", ""))))
    cleaner.phones(
        company, phones["company"], country_code(str(company.get("company_country", "")))
    )
    emails = list(cleaner.emails(person))
    company_keys = list(cleaner.company(company))

    if not (name or emails or "person_linkedin_url" in person) and person:
        if not keep:
            person.clear()
        cleaner.flag("no_identity", "person")
    if company and not any(key in company for key in _COMPANY_IDENTITY):
        if not keep:
            company.clear()
        cleaner.flag("no_identity", "company")
    if not person and not company:
        record.reject = "junk" if cleaner.saw_junk else "no_identity"
        return record

    if person:
        _title(person, company)
        record.keys.extend(_person_keys(person, company, name, emails))
    record.keys.extend(company_keys)
    return record


def _person_keys(
    person: dict[str, object], company: dict[str, object], name: str, emails: list[str]
) -> Iterable[MatchKey]:
    for email in dict.fromkeys(emails):
        yield MatchKey("email", email, "person")
    if "person_linkedin_url" in person:
        yield MatchKey("linkedin", str(person["person_linkedin_url"]), "person")
    numbers = []
    for key in _PHONES:
        if person.get(f"{key}_format_status") != "valid" or key not in person:
            continue
        if person[key] == company.get("company_phone"):
            person[f"{key}_shared"] = True
        elif not person.get(f"{key}_shared") and person.get(f"{key}_line_type") != "toll free":
            numbers.append(str(person[key]))
    if not name:
        return
    for number in dict.fromkeys(numbers):
        yield MatchKey("phone_name", f"{number}|{name}", "person")
    city = " ".join(_match_words(str(person.get("city", ""))))
    # Many people in one city can have the same single name.
    if "domain" in company and city and " " in name:
        yield MatchKey("name_company_city", f"{name}|{company['domain']}|{city}", "person")
