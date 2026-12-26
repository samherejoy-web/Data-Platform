"""Finds the seniority and the department of a job title. See spec section 5.2.

The rules use only words that are clear. A title that no rule knows has rank 10.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from prooflead.imports.countries import country_code

# rank: (seniority, management level)
LEVELS = {
    1: ("Owner, Founder", "Executive"),
    2: ("C-level", "Executive"),
    3: ("VP", "Executive"),
    4: ("Head", "Senior management"),
    5: ("Director", "Senior management"),
    6: ("Manager", "Management"),
    7: ("Senior", "Individual contributor"),
    8: ("Entry", "Individual contributor"),
    9: ("Intern", "Individual contributor"),
    10: ("Unknown", "Unknown"),
}
_UNKNOWN = 10
_UNKNOWN_LEVEL = (LEVELS[_UNKNOWN][0], _UNKNOWN, LEVELS[_UNKNOWN][1])
# In a company of this size or smaller, the president or the managing director leads the company.
_SMALL_COMPANY = 200
_MAX_TITLE = 300
_MAX_NORMALISED = 500


@dataclass(frozen=True, slots=True)
class TitleClass:
    normalised_title: str | None
    job_specialty: str | None
    sub_department: str | None
    department: str | None
    job_function: str | None
    seniority: str
    seniority_rank: int
    management_level: str
    board_member: bool


# Words

_SHORT_FORMS = {
    "&": "and",
    "+": "and",
    "snr": "senior",
    "sr": "senior",
    "jnr": "junior",
    "jr": "junior",
    "mgr": "manager",
    "mngr": "manager",
    "mgmt": "management",
    "asst": "assistant",
    "assoc": "associate",
    "dy": "deputy",
    "dir": "director",
    "exec": "executive",
    "vp": "vice president",
    "svp": "senior vice president",
    "evp": "executive vice president",
    "avp": "assistant vice president",
    "rvp": "regional vice president",
    "gm": "general manager",
    "dgm": "deputy general manager",
    "agm": "assistant general manager",
    "ceo": "chief executive officer",
    "cfo": "chief financial officer",
    "cto": "chief technology officer",
    "coo": "chief operating officer",
    "cmo": "chief marketing officer",
    "cio": "chief information officer",
    "chro": "chief human resources officer",
    "ciso": "chief information security officer",
    "hod": "head of department",
    "hr": "human resources",
    "infra": "infrastructure",
    "ops": "operations",
    "mktg": "marketing",
    "fin": "finance",
    "admin": "administration",
    "engr": "engineer",
    "engg": "engineering",
    "accts": "accounts",
    "biz": "business",
    "bdm": "business development manager",
    "bde": "business development executive",
    "kam": "key account manager",
    "sde": "software development engineer",
    "swe": "software engineer",
    "qa": "quality assurance",
    "cofounder": "co founder",
}
_PHRASES = {
    "r and d": "research and development",
    "business dev": "business development",
    "system administration": "system administrator",
    "dev ops": "devops",
    "business to business": "b2b",
    "business to consumer": "b2c",
    "direct to consumer": "d2c",
    "go to market": "gtm",
    "order to cash": "otc",
    "procure to pay": "p2p",
    "source to pay": "s2p",
    "record to report": "r2r",
}
_PHRASE = re.compile(r"\b(?:" + "|".join(_PHRASES) + r")\b")
_UPPER = frozenset(
    "it ai ml sap erp crm bpo kpo pmo ui ux seo sem hrbp gcc emea apac uk usa us b2b b2c d2c gtm "
    "otc p2p s2p r2r cxo cpo cro cdo cco cso cao md ea pa ehs vlsi ii iii iv".split()
)
_LOWER = frozenset("of and to the for in at with".split())
_DOTTED = re.compile(r"\b(?:[a-z]\.)+[a-z]\b")
_INNER_HYPHEN = re.compile(r"(?<=\w)[-\u2010\u2011](?=\w)")
_TOKEN = re.compile(r"[^\W_]+(?:'s\b)?|[&+]|[|/,;:()\[\]\u2022\u00b7\u2010-\u2015-]")


def _words(title: str) -> str | None:
    """The title in full lower-case words, with a bar for each separator.

    None means that the title is empty or has letters that are not Latin.
    """
    text = title[:_MAX_TITLE]
    if not text.isascii():
        text = unicodedata.normalize("NFKC", text).replace("\u2019", "'")
        for char in text:
            if char.isalpha() and not unicodedata.name(char, "").startswith("LATIN"):
                return None
    text = _INNER_HYPHEN.sub(" ", _DOTTED.sub(lambda m: m[0].replace(".", ""), text.lower()))
    words: list[str] = []
    for part in _TOKEN.findall(text):
        if part[0].isalnum() or part in "&+":
            words.append(_SHORT_FORMS.get(part, part))
        elif words and words[-1] != "|":
            words.append("|")
    while words and words[-1] == "|":
        words.pop()
    if not any(char.isalpha() for word in words for char in word):
        return None
    return _PHRASE.sub(lambda m: _PHRASES[m[0]], " ".join(words))


# Departments. Each line: department; sub-department; job specialty; words.
# A line that starts with ~ has weak words. They count only if the title has no other line.

_FUNCTIONS = {
    "Sales": "Revenue",
    "Marketing": "Revenue",
    "Customer Success": "Revenue",
    "Engineering": "Technology",
    "Information Technology": "Technology",
    "Data": "Technology",
    "Product": "Technology",
    "Design": "Technology",
    "Finance": "Corporate",
    "Human Resources": "Corporate",
    "Legal": "Corporate",
    "Administration": "Corporate",
    "General Management": "Corporate",
    "Operations": "Operations",
    "Supply Chain": "Operations",
    "Manufacturing": "Operations",
    "Quality": "Operations",
}
_DEPARTMENTS = """
Sales; ; ; sales, selling, account executive, revenue
Sales; Business Development; ; business development
Sales; Account Management; ; account manager, account management, key account, key accounts
Sales; Sales Operations; ; sales operations, revenue operations
Sales; Inside Sales; ; inside sales, telesales, telecaller
Sales; Presales; ; presales, pre sales, sales engineer, sales engineering, solution consultant
Sales; Channel Sales; ; channel sales, channel partner, partnerships, alliances
Marketing; ; ; marketing
Marketing; Digital Marketing; ; digital marketing, performance marketing
Marketing; Digital Marketing; SEO; seo, search engine optimization
Marketing; Product Marketing; ; product marketing
Marketing; Demand Generation; ; demand generation, lead generation, growth marketing
Marketing; Content; ; content, copywriter, content marketing
Marketing; Brand; ; brand, branding
Marketing; Communications; ; communications, public relations, corporate communications
Marketing; Marketing Operations; ; marketing operations
Customer Success; ; ; customer success, client success
Customer Success; Customer Support; ; customer support, customer service, customer care, call center
Engineering; ; ; chief technology officer
Engineering; Software Development; ; software, software engineering, software development, developer
Engineering; Software Development; Front End; front end, frontend, frontend developer
Engineering; Software Development; Back End; back end, backend, backend developer
Engineering; Software Development; Full Stack; full stack, fullstack, full stack developer
Engineering; Software Development; Mobile; android, ios, mobile developer
Engineering; Research and Development; ; research and development
Engineering; Software Testing; ; software testing, software tester, test automation, sdet
Engineering; Civil Engineering; ; civil engineer, civil engineering
Engineering; Mechanical Engineering; ; mechanical engineer, mechanical engineering
Engineering; Electrical Engineering; ; electrical engineer, electrical engineering
~Engineering; ; ; engineer, engineering, technology, technical
Information Technology; ; ; it, information technology, chief information officer
Information Technology; Infrastructure; ; infrastructure, it infrastructure
Information Technology; Infrastructure; DevOps; devops, devops engineer, site reliability
Information Technology; Infrastructure; Cloud; cloud, cloud engineer
Information Technology; Infrastructure; Network; network engineer, network administrator, networking
Information Technology; Infrastructure; Systems; system administrator, systems administrator
Information Technology; Information Security; ; information security, cyber security, cybersecurity
Information Technology; IT Support; ; it support, desktop support, help desk, helpdesk
Information Technology; Business Applications; ERP; sap, erp
Data; ; ; data
Data; Data Science; ; data science, data scientist, machine learning, ai, ml
Data; Data Engineering; ; data engineer, data engineering
Data; Analytics; ; data analyst, data analytics, business intelligence
~Data; Analytics; ; analytics
Product; ; ; product
Product; Product Management; ; product manager, product management, product owner
Design; ; ; design, designer, creative
Design; Product Design; UX; ui, ux, user experience, ux designer, product designer, product design
Finance; ; ; finance, financial, chief financial officer
Finance; Accounting; ; accounting, accounts, accountant, chartered accountant
Finance; Accounting; Accounts Payable; accounts payable
Finance; Accounting; Accounts Receivable; accounts receivable
Finance; Audit; ; audit, auditor, internal audit
Finance; Tax; ; tax, taxation
Finance; Treasury; ; treasury
Finance; Financial Planning; ; financial analyst, financial planning, fp and a
Human Resources; ; ; human resources, human resource, hrbp, people operations
Human Resources; Talent Acquisition; ; talent acquisition, recruiter, recruitment, recruiting
Human Resources; Learning and Development; ; learning and development, training and development
Human Resources; Payroll; ; payroll
Human Resources; Compensation and Benefits; ; compensation and benefits
Legal; ; ; legal, lawyer, attorney, counsel, general counsel
Legal; Compliance; ; compliance
Legal; Company Secretarial; ; company secretary
Supply Chain; ; ; supply chain
Supply Chain; Procurement; ; procurement, purchase, purchasing, sourcing, buyer
Supply Chain; Logistics; ; logistics, transport, transportation, dispatch
Supply Chain; Warehouse; ; warehouse, warehousing, stores, inventory
Manufacturing; ; ; manufacturing, plant
Manufacturing; Production; ; production
Manufacturing; Maintenance; ; maintenance
Quality; ; ; quality
Quality; Quality Assurance; ; quality assurance
Quality; Quality Control; ; quality control
Operations; Health and Safety; ; health and safety, ehs
Operations; ; ; chief operating officer
~Operations; ; ; operations
~Operations; Project Management; ; project manager, project management, program manager, pmo
Administration; ; ; administration, administrative, office manager, receptionist, facilities
~General Management; ; ; chief executive officer, chief executive, managing director, founder
~General Management; ; ; general manager, managing partner, proprietor, chairman, country head
~General Management; ; ; owner
"""


@dataclass(frozen=True, slots=True)
class _Department:
    name: str
    sub: str | None
    specialty: str | None
    weak: bool


def _department_table() -> dict[str, _Department]:
    table: dict[str, _Department] = {}
    for line in _DEPARTMENTS.strip().splitlines():
        name, sub, specialty, words = (part.strip() for part in line.split(";"))
        entry = _Department(name.lstrip("~"), sub or None, specialty or None, name[0] == "~")
        table.update((word.strip(), entry) for word in words.split(","))
    return table


_BY_WORDS = _department_table()


def department_words() -> dict[str, tuple[str, str | None]]:
    """The department and the sub-department for each word."""
    return {word: (entry.name, entry.sub) for word, entry in _BY_WORDS.items()}


_DEPARTMENT = re.compile(
    r"\b(?:" + "|".join(sorted(map(re.escape, _BY_WORDS), key=len, reverse=True)) + r")\b"
)
# In a row of words, the last department is the correct one: "IT Sales Manager" is in Sales.
# After one of these words, a new row starts.
_NEW_ROW = re.compile(r"\||\b(?:and|of|for|in|at|with|manager|head|director|president|executive)\b")


def _department(text: str) -> _Department | None:
    found = [(m.start(), m.end(), _BY_WORDS[m[0]]) for m in _DEPARTMENT.finditer(text)]
    strong = [item for item in found if not item[2].weak]
    if not strong:
        return found[0][2] if found else None
    _, end, best = strong[0]
    same_row = True
    for start, next_end, entry in strong[1:]:
        same_row = same_row and not _NEW_ROW.search(text, end, start)
        if entry.name == best.name:
            if best.sub is None:
                best = entry
        elif same_row:
            best = entry
        end = next_end
    return best


# Seniority

_CHIEF = r"chief executive|chief(?: \w+){1,5}? officer|cxo|cpo|cro|cdo|cco|cso|cao"
_CHAIR = r"chairman|chairperson|chairwoman|executive chair"
_LEADER = rf"(?:{_CHIEF}|managing director|{_CHAIR}|co founder|founder|owner|president|director|md)"
_NOT_OWNER = "product process service project system data application platform asset risk".split()
_ENTRY_WORDS = (
    "engineer|developer|programmer|analyst|associate|consultant|accountant|specialist|coordinator|"
    "representative|administrator|designer|officer|executive|assistant|clerk|technician|recruiter|"
    "auditor|advisor|adviser|agent|operator|buyer|planner|writer|copywriter|editor|receptionist|"
    "tester|scientist|architect|telecaller|cashier|junior"
)

# "Office of the CEO" and "Founder's Office" are places. "Owner's" is about a different person.
_OTHER_PERSON = re.compile(
    rf"\boffice of (?:the )?{_LEADER}\b|\b{_LEADER}(?:'s|s)? office\b|\b{_LEADER}'s"
)
_NOT_A_LEVEL = re.compile(
    r"\blead generation\b|\bhead (?:office|chef|cook|coach|nurse|teacher|cashier|clerk|constable)\b"
    r"|\bchief of staff\b|\bassistant professor\b|\b(?:school|college) principal\b"
    r"|\bsenior (?:living|care|citizen)\b"
)
_ASSISTANT = re.compile(
    r"\b(?:assistant|secretary|ea|pa) to\b"
    r"|\b(?:executive|personal|administrative|administration|office) assistant\b(?! manager)"
    r"|\b(?:executive|personal|private) secretary\b|^ea\b"
    rf"|\b(?:{_CHIEF}|managing director|{_CHAIR}|founder|owner)(?: officer)?"
    r" (?:assistant|secretary)\b"
    rf"|\bassistant (?:{_CHIEF}|{_CHAIR}|founder|owner)\b"
)
# A title of the past or of the future says nothing about the present level.
_NOT_NOW = re.compile(
    r"(?:ex|former|formerly|past|previous|previously|aspiring|future|seeking|looking)\b"
)
_ENDED = re.compile(r"(?:^|\| )(?:retired|retd|deceased)\b")

_INDIA_ONLY = re.compile(
    r"(?<!account )(?<!sales )(?<!service )(?<!support )\b(?:senior )?executive\b"
    r"(?! (?:officer|director|vice|chair))"
)
_OWNER = re.compile(
    r"\bfounder\b|\bproprietor\b|\bproprietress\b|\bproprietrix\b|\bmanaging partner\b|"
    + "".join(rf"(?<!\b{word} )" for word in _NOT_OWNER)
    + r"\bowner\b"
    r"|(?:^|\| )(?:(?:senior|founding|general|equity) )?partner(?= \||$| and )"
)
_CHIEF_LEVEL = re.compile(rf"\b(?:{_CHIEF}|{_CHAIR})\b")
_MANAGING_DIRECTOR = re.compile(r"\bmanaging director\b")
_GENERAL_MANAGER = re.compile(r"\bgeneral manager\b")
_INTERN = re.compile(
    r"\b(?:intern|trainee|apprentice)(?= \||$)|^trainee\b"  # wins over all other levels
)
_BY_WORD = (
    (3, re.compile(r"\bpresident\b")),
    (4, re.compile(r"\bhead\b")),
    (5, re.compile(r"\bdirector\b")),
    (6, re.compile(r"\bmanager\b")),
    (9, re.compile(r"\b(?:intern|internship|trainee|apprentice|apprenticeship)\b")),
    (_UNKNOWN, re.compile(r"\bchief\b")),  # for example "Chief Engineer"
    (
        7,
        re.compile(
            r"\b(?:senior|lead|principal|supervisor)\b"
            r"|\b(?:team|group|project|technical|tech|shift|section) leader\b"
            r"|\bstaff (?:\w+ )?(?:engineer|scientist|developer|designer)\b"
        ),
    ),
    (8, re.compile(rf"\b(?:{_ENTRY_WORDS}|(?:{'|'.join(_NOT_OWNER)}) owner)\b")),
)

_BOARD = re.compile(
    r"\b(?:independent|non executive|nominee|whole time|wholetime|additional) director\b"
    r"|(?<!\badvisory )\bboard (?:member|director|of directors)\b"
    rf"|\bof (?:the )?board\b|\b(?:{_CHAIR})\b"
)
# In India a director without a department is usually on the legal board.
_INDIA_BOARD = re.compile(
    r"(?:^|\| |\band |\bfounder )(?:(?:managing|executive|promoter) )?director(?= \||$| and )"
)


def _rank(text: str, india: bool, small: bool) -> int:
    if _INTERN.search(text):
        return 9
    if _OWNER.search(text):
        return 1
    if _CHIEF_LEVEL.search(text) or ((india or small) and _MANAGING_DIRECTOR.search(text)):
        return 2
    if small and text == "president":
        return 2
    general_manager = india and _GENERAL_MANAGER.search(text)
    for rank, pattern in _BY_WORD:
        if general_manager and rank == 5:
            return 5
        if pattern.search(text):
            return rank
    return _UNKNOWN


_BEFORE_DEPARTMENT = re.compile(r"\b(vice president|head|director)(?: \|)?(?: of)?(?: the)? ")


def _display(text: str) -> str:
    def add_of(match: re.Match[str]) -> str:
        is_department = _DEPARTMENT.match(text, match.end())
        return f"{match[1]} of " if is_department else match[0]

    words = [word for word in _BEFORE_DEPARTMENT.sub(add_of, text).split() if word != "|"]
    return " ".join(
        word.upper()
        if word in _UPPER
        else "DevOps"
        if word == "devops"
        else word
        if word in _LOWER and position
        else word[0].upper() + word[1:]
        for position, word in enumerate(words)
    )[:_MAX_NORMALISED].rstrip()


# Many rows have the same title, so the cache saves most of the work.
@lru_cache(maxsize=20_000)
def _classify(title: str, india: bool, small: bool) -> TitleClass:
    words = _words(title)
    if words is None:
        return TitleClass(None, None, None, None, None, *_UNKNOWN_LEVEL, False)
    if india:
        words = re.sub(r"\bmd\b", "managing director", words)
    normalised = _display(words)

    text = "" if _ENDED.search(words) else words
    text = " | ".join(part for part in text.split(" | ") if not _NOT_NOW.match(part))
    department: _Department | None
    if _ASSISTANT.search(text):
        rank, board, department = 8, False, _BY_WORDS["administration"]
    else:
        text = _OTHER_PERSON.sub("", text)
        text = text.partition(" to ")[0]  # "reports to the CEO"
        department = _department(text)
        text = _NOT_A_LEVEL.sub("", text)
        if not india:
            text = _INDIA_ONLY.sub("", text)
        rank = _rank(" ".join(text.split()), india, small)
        board = bool(_BOARD.search(text)) or (
            india
            and (department is None or department.name == "General Management")
            and bool(_INDIA_BOARD.search(text))
        )
    seniority, management = LEVELS[rank]
    return TitleClass(
        normalised_title=normalised,
        job_specialty=department.specialty if department else None,
        sub_department=department.sub if department else None,
        department=department.name if department else None,
        job_function=_FUNCTIONS[department.name] if department else None,
        seniority=seniority,
        seniority_rank=rank,
        management_level=management,
        board_member=board,
    )


def classify(title: str | None, country: str | None, employees: int | None = None) -> TitleClass:
    """The country is a name or an ISO code. India has its own rules for some titles."""
    small = employees is not None and 0 < employees <= _SMALL_COMPANY
    return _classify(title or "", country_code(country) == "IN", small)
