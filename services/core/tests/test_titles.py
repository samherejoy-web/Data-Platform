import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from prooflead.imports.countries import country_code
from prooflead.imports.titles import LEVELS, classify


@pytest.mark.parametrize(
    ("title", "country", "rank"),
    [
        # The examples of the table in spec section 5.2.
        ("Founder", None, 1),
        ("Proprietor", "India", 1),
        ("Managing Partner", "US", 1),
        ("CEO", None, 2),
        ("CFO", "US", 2),
        ("CTO", "India", 2),
        ("Managing Director", "India", 2),
        ("President - Cement Business", "India", 3),
        ("SVP", "US", 3),
        ("VP", None, 3),
        ("AVP", "India", 3),
        ("Head of Sales", None, 4),
        ("Country Head", "India", 4),
        ("Director", "US", 5),
        ("General Manager", "India", 5),
        ("Senior Manager", None, 6),
        ("Manager", None, 6),
        ("Deputy Manager", "India", 6),
        ("Senior Engineer", None, 7),
        ("Lead", None, 7),
        ("Principal", "US", 7),
        ("Engineer", None, 8),
        ("Executive", "India", 8),
        ("Associate", "US", 8),
        ("Intern", None, 9),
        ("Trainee", "India", 9),
        ("Apprentice", None, 9),
        ("", None, 10),
        (None, "India", 10),
        ("Wizard of Light Bulb Moments", "US", 10),
        # The country and the company size.
        ("Executive", "US", 10),
        ("Executive", None, 10),
        ("Senior Executive", "India", 7),
        ("Senior Executive", "US", 10),
        ("Account Executive", "US", 8),
        ("General Manager", "US", 6),
        ("GM", "IN", 5),
        ("Managing Director", "US", 5),
        ("MD", "India", 2),
        ("MD", "US", 10),
        ("CEO & MD", None, 2),
        # Different forms.
        ("Co-Founder & CEO", "India", 1),
        ("C.E.O.", None, 2),
        ("Chief Information Security Officer", None, 2),
        ("Chief Financial and Operating Officer", None, 2),
        ("Sr. Vice-President", None, 3),
        ("V.P. Engineering", None, 3),
        ("Executive Vice President", "India", 3),
        ("Asst. Vice President", "India", 3),
        ("Associate Director", None, 5),
        ("Asst General Manager", "India", 5),
        ("Asst. Mgr", "India", 6),
        ("Chief Manager", "India", 6),
        ("Team Leader", "India", 7),
        ("Management Consultant", None, 8),
        ("Software Engineer | Ex-CEO", None, 8),
        ("Partner", "India", 1),
        ("Business Owner", "US", 1),
        # A trap: a word of a high level that does not give the person this level.
        ("Assistant to the CEO", "US", 8),
        ("Executive Assistant to Managing Director", "India", 8),
        ("EA to MD", "India", 8),
        ("Executive Assistant - CEO", "India", 8),
        ("CEO Assistant", None, 8),
        ("Secretary to the Chairman", "India", 8),
        ("Manager, Office of the CEO", None, 6),
        ("Founder's Office", "India", 10),
        ("Founder\u2019s Office Associate", "India", 8),
        ("Owner's Representative", "US", 8),
        ("Product Owner", None, 8),
        ("Lead Generation Specialist", "US", 8),
        ("Lead Generation Executive", "India", 8),
        ("HR Business Partner", "India", 10),
        ("Channel Partner Manager", "India", 6),
        ("Head Office", "India", 10),
        ("Head Chef", "US", 10),
        ("Chief of Staff", "US", 10),
        ("Assistant Professor", "India", 10),
        ("Customer Support Executive", "US", 8),
        ("Chief Engineer", "India", 10),
        ("Back Office Executive", "India", 8),
        ("Graduate Engineer Trainee", "India", 9),
        ("Management Trainee", "India", 9),
        ("Product Manager Intern", "US", 9),
        ("Internship Program Manager", "US", 6),
        ("Go to Market Manager", "US", 6),
        ("Business to Business Sales Manager", "US", 6),
        ("Former CEO", None, 10),
        ("Retired", "India", 10),
        ("Aspiring Founder", None, 10),
        ("Self-employed", None, 10),
        ("Student", None, 10),
        # A different language or script stays unclear.
        ("प्रबंध निदेशक", "India", 10),
        ("मैनेजर / Manager", "India", 10),
        ("Geschäftsführer", None, 10),
        ("директор", None, 10),
    ],
)
def test_rank(title: str | None, country: str | None, rank: int) -> None:
    result = classify(title, country)
    assert result.seniority_rank == rank
    assert (result.seniority, result.management_level) == LEVELS[rank]


def test_the_levels_have_the_words_of_the_spec() -> None:
    assert LEVELS == {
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


@pytest.mark.parametrize(
    ("title", "employees", "rank"),
    [
        ("President", 40, 2),
        ("President", 5000, 3),
        ("President", None, 3),
        ("President, Sales", 40, 3),
        ("Vice President", 40, 3),
        ("Managing Director", 40, 2),
        ("Managing Director", 5000, 5),
    ],
)
def test_the_company_size_changes_the_rank(title: str, employees: int | None, rank: int) -> None:
    assert classify(title, "US", employees).seniority_rank == rank


@pytest.mark.parametrize(
    ("title", "normalised"),
    [
        ("VP Sales & Marketing", "Vice President of Sales and Marketing"),
        ("Sr. Mgr - IT Infra", "Senior Manager IT Infrastructure"),
        ("Head HR", "Head of Human Resources"),
        ("head of hr", "Head of Human Resources"),
        ("C.E.O", "Chief Executive Officer"),
        ("  software   ENGINEER ", "Software Engineer"),
        ("", None),
        ("---", None),
        ("प्रबंध निदेशक", None),
    ],
)
def test_normalised_title(title: str, normalised: str | None) -> None:
    assert classify(title, "India").normalised_title == normalised


@pytest.mark.parametrize(
    ("title", "department", "sub_department", "job_function"),
    [
        ("VP Sales & Marketing", "Sales", None, "Revenue"),
        ("Sr. Mgr - IT Infra", "Information Technology", "Infrastructure", "Technology"),
        ("Head HR", "Human Resources", None, "Corporate"),
        ("CFO", "Finance", None, "Corporate"),
        ("CTO", "Engineering", None, "Technology"),
        ("IT Sales Manager", "Sales", None, "Revenue"),
        ("Technical Recruiter", "Human Resources", "Talent Acquisition", "Corporate"),
        ("Head of Product Marketing", "Marketing", "Product Marketing", "Revenue"),
        ("Software Engineer", "Engineering", "Software Development", "Technology"),
        ("Purchase Manager", "Supply Chain", "Procurement", "Operations"),
        ("Company Secretary", "Legal", "Company Secretarial", "Corporate"),
        ("Manager", None, None, None),
        ("Assistant to the CFO", "Administration", None, "Corporate"),
    ],
)
def test_department(
    title: str, department: str | None, sub_department: str | None, job_function: str | None
) -> None:
    result = classify(title, "India")
    assert (result.department, result.sub_department, result.job_function) == (
        department,
        sub_department,
        job_function,
    )


def test_job_specialty() -> None:
    result = classify("Senior DevOps Engineer", "US")
    assert (result.job_specialty, result.sub_department, result.department) == (
        "DevOps",
        "Infrastructure",
        "Information Technology",
    )


@pytest.mark.parametrize(
    ("title", "country", "board"),
    [
        ("Director", "India", True),
        ("Director", "US", False),
        ("Director - Sales", "India", False),
        ("Sales Director", "India", False),
        ("Managing Director", "India", True),
        ("Whole-time Director", "India", True),
        ("Independent Director", "US", True),
        ("Non-Executive Director", None, True),
        ("Board Member", None, True),
        ("Member of the Board of Directors", None, True),
        ("Chairman", None, True),
        ("Advisory Board Member", None, False),
        ("Assistant to the Chairman", "India", False),
        ("Dashboard Developer", None, False),
        ("CEO", None, False),
    ],
)
def test_board_member(title: str, country: str | None, board: bool) -> None:
    assert classify(title, country).board_member is board


@settings(deadline=None, max_examples=300)
@given(st.text(max_size=200), st.none() | st.text(max_size=20), st.none() | st.integers())
def test_classify_accepts_any_text(title: str, country: str | None, employees: int | None) -> None:
    result = classify(title, country, employees)
    assert 1 <= result.seniority_rank <= 10


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("India", "IN"),
        (" in ", "IN"),
        ("U.S.A.", "US"),
        ("United States of America", "US"),
        ("The Netherlands", "NL"),
        ("UK", "GB"),
        ("de", "DE"),
        ("XX", None),
        ("Atlantis", None),
        ("", None),
        (None, None),
    ],
)
def test_country_code(text: str | None, code: str | None) -> None:
    assert country_code(text) == code
