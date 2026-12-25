import asyncio
import os
import subprocess
import sys

import pytest
from conftest import DatabaseUrls, run_as, scalars
from sqlalchemy import text

from prooflead.fields.header_names import ASK_FIRST, HEADER_NAMES, normal, read_names
from prooflead.fields.seed import seed, starting_fields

PEOPLE = """
first_name middle_name last_name full_name honorific title normalised_title seniority department
sub_department person_linkedin_url other_profile_urls languages years_of_experience time_in_role
city state country postal_code time_zone
source_class source_name import_batch collected_date created_date updated_date data_score
""".split()
SYSTEM = PEOPLE[-7:]
EMAILS = [
    email + part
    for email in ("primary_email", "secondary_email", "third_email")
    for part in ("", "_status", "_catch_all", "_role_account", "_free_domain", "_last_checked_date")
]
PHONES = [
    phone + part
    for phone in ("mobile_phone", "work_phone", "home_phone", "other_phone")
    for part in ("", "_extension", "_line_type", "_format_status", "_shared")
]
COMPANIES = (
    """
company_name legal_name alternate_names website domain company_linkedin_url facebook_url x_url
logo_url description founded_year company_phone
company_street company_city company_state company_country company_postal_code company_location_count
employee_count employee_range revenue revenue_range headcount_growth employees_by_department
industry secondary_industries niche_tags keywords sic_codes naics_codes nic_codes company_type
technologies technology_categories
latest_funding_stage latest_funding_amount latest_funding_date total_funding
parent_company parent_domain ultimate_parent gcc_unit gcc_city gcc_functions
cin gst_state registration_date
signal_types latest_signal_date open_jobs job_titles_in_demand job_locations
""".split()
    + [f"company_{key}" for key in SYSTEM]
)


# Added after a comparison with the public field lists of Apollo, ZoomInfo and People Data Labs.
NEW_PEOPLE = """
seniority_rank management_level job_function job_specialty secondary_titles reports_to_title
buying_role people_manager founder board_member
headline employment_status role_start_date company_start_date time_in_company previous_title
previous_company previous_seniority past_titles past_companies
skills certifications schools degrees fields_of_study linkedin_connections
world_region metro_area mobile_phone_do_not_call work_phone_do_not_call
person_signal_types latest_person_signal_date job_change_date promotion_date left_company
""".split()
NEW_COMPANIES = """
company_email alternate_domains instagram_url youtube_url crunchbase_url operating_status
stock_ticker stock_exchange company_rankings
company_world_region company_metro_area operating_countries
company_size_segment headcount_growth_two_year revenue_growth revenue_currency
average_employee_tenure employee_turnover_rate
industry_group sub_industry business_models products_services competitors
email_provider email_gateway cloud_providers crm_system
funding_rounds investors funding_currency
company_relation_type hierarchy_level subsidiary_count ultimate_parent_domain
paid_up_capital msme_category
hiring_departments leadership_change_date expansion_date acquisition_date layoff_date
""".split()


async def column(urls: DatabaseUrls, query: str) -> list[object]:
    return await scalars(urls.superuser, text(query))


async def test_the_seed_creates_every_field(database_urls: DatabaseUrls) -> None:
    people_keys = [*PEOPLE, *EMAILS, *PHONES, *NEW_PEOPLE]
    expected = [*people_keys, *COMPANIES, *NEW_COMPANIES]
    # The user set a maximum of 100 standard fields for each entity.
    assert len(people_keys) == 100
    assert len(expected) == 200

    assert await seed(database_urls.owner) == len(expected)

    keys = await column(database_urls, "SELECT key FROM core.field_defs")
    assert sorted(map(str, keys)) == sorted(expected)
    people = await column(database_urls, "SELECT key FROM core.field_defs WHERE entity='person'")
    assert sorted(map(str, people)) == sorted(people_keys)
    [columns] = await column(
        database_urls, "SELECT count(*) FROM core.field_defs WHERE storage = 'column'"
    )
    assert isinstance(columns, int) and 40 <= columns <= 55
    [filterable] = await column(
        database_urls, "SELECT count(*) FROM core.field_defs WHERE filterable"
    )
    assert isinstance(filterable, int) and filterable <= 170  # staff need room for their own
    assert await column(
        database_urls,
        "SELECT count(*) FROM core.field_defs WHERE type IN ('email', 'phone')"
        " AND (filterable OR sortable OR NOT personal_data)",
    ) == [0]
    assert await column(
        database_urls, "SELECT count(*) FROM core.field_defs WHERE label ~* 'verif'"
    ) == [0]
    # Positions start at 1 and have no gaps in each entity.
    assert await column(
        database_urls,
        "SELECT min(position) = 1 AND max(position) = count(DISTINCT position)"
        " AND count(*) = count(DISTINCT position) FROM core.field_defs GROUP BY entity",
    ) == [True, True]


async def test_company_system_fields_match_the_person_fields(database_urls: DatabaseUrls) -> None:
    await seed(database_urls.owner)
    query = (
        "SELECT concat_ws('|', {key}, type, storage, filterable, sortable, visible,"
        " exportable, personal_data) FROM core.field_defs WHERE entity = '{entity}'"
        " AND group_name = 'System' ORDER BY 1"
    )

    person = await column(database_urls, query.format(key="key", entity="person"))
    company = await column(
        database_urls, query.format(key="replace(key, 'company_', '')", entity="company")
    )

    assert len(person) == len(SYSTEM)
    assert company == person


async def test_the_title_hierarchy_sorts_and_filters(database_urls: DatabaseUrls) -> None:
    await seed(database_urls.owner)
    query = (
        "SELECT filterable AND sortable FROM core.field_defs WHERE key IN"
        " ('seniority', 'seniority_rank', 'job_function', 'department')"
    )

    assert await column(database_urls, query) == [True] * 4


async def test_every_person_field_is_personal_data(database_urls: DatabaseUrls) -> None:
    await seed(database_urls.owner)
    query = "SELECT key FROM core.field_defs WHERE entity = 'person' AND NOT personal_data"

    assert await column(database_urls, query) == []


async def test_time_in_role_is_a_number_of_months(database_urls: DatabaseUrls) -> None:
    await seed(database_urls.owner)

    assert await column(
        database_urls,
        "SELECT concat_ws('|', type, label) FROM core.field_defs WHERE key = 'time_in_role'",
    ) == ["integer|Time in role (months)"]


async def test_the_seed_changes_no_existing_field(database_urls: DatabaseUrls) -> None:
    total = await seed(database_urls.owner)
    await run_as(
        database_urls.superuser,
        "UPDATE core.field_defs SET label = 'Given name', version = 2 WHERE key = 'first_name'",
        "UPDATE core.field_defs SET status = 'archived', archived_at = now(), version = 2"
        " WHERE key = 'title'",
        "DELETE FROM core.field_defs WHERE key = 'last_name'",
    )
    query = "SELECT concat_ws('|', key, label, status, archived_at, version) FROM core.field_defs"
    before = await column(database_urls, query)

    assert await seed(database_urls.owner) == 1

    after = await column(database_urls, query)
    assert len(after) == total
    assert set(before) < set(after)
    assert await seed(database_urls.owner) == 0


async def test_two_seeds_at_once_make_no_duplicates(database_urls: DatabaseUrls) -> None:
    counts = await asyncio.gather(seed(database_urls.owner), seed(database_urls.owner))

    assert sorted(counts)[0] == 0


def test_the_seed_runs_as_a_command(database_urls: DatabaseUrls) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "prooflead.fields.seed"],
        env=os.environ | {"PL_MIGRATION_DATABASE_URL": database_urls.owner},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    query = text("SELECT count(*) > 100 FROM core.field_defs")
    assert asyncio.run(scalars(database_urls.superuser, query)) == [True]


def test_each_header_name_leads_to_one_field() -> None:
    owners: dict[str, set[str]] = {}
    for field in starting_fields():
        for name in (field.key, field.label, *field.synonyms):
            owners.setdefault(normal(name), set()).add(field.key)

    assert {name: keys for name, keys in owners.items() if len(keys) > 1} == {}
    assert set(HEADER_NAMES) <= {field.key for field in starting_fields()}


def test_an_unclear_header_gets_no_automatic_field() -> None:
    clear = {normal(name) for names in HEADER_NAMES.values() for name in names}
    keys = {field.key for field in starting_fields()}

    assert {name for name in ASK_FIRST if normal(name) in clear} == set()
    assert {key for choices in ASK_FIRST.values() for key in choices} <= keys
    # A wrong guess here calls a person who refused, or joins companies that are not the same.
    unclear = {"Phone", "DND", "Name", "City", "Zip Code", "Address", "Turnover", "Email Domain"}
    assert unclear <= set(ASK_FIRST)
    assert set(ASK_FIRST["DND"]) == {"mobile_phone_do_not_call", "work_phone_do_not_call"}


def test_a_repeated_key_in_the_header_names_is_an_error() -> None:
    assert read_names("title: Job Title;\n    Position") == {"title": ["Job Title", "Position"]}
    with pytest.raises(ValueError, match="title"):
        read_names("title: Job Title\ntitle: Position")


@pytest.mark.parametrize(
    ("header", "key"),
    [
        ("# Employees", "employee_count"),
        ("First Name", "first_name"),
        ("FirstName", "first_name"),
        ("EMAIL_ID", "primary_email"),
        ("Person Linkedin Url", "person_linkedin_url"),
        ("Company Name for Emails", "company_name"),
        ("Designation", "title"),
        ("Company Zip Code", "company_postal_code"),
        ("Subsidiary of", "parent_company"),
    ],
)
def test_a_usual_file_header_finds_one_field(header: str, key: str) -> None:
    found = [
        field.key
        for field in starting_fields()
        if normal(header) in {normal(name) for name in (field.key, field.label, *field.synonyms)}
    ]

    assert found == [key]


async def test_the_seed_changes_only_standard_fields_that_staff_never_changed(
    database_urls: DatabaseUrls,
) -> None:
    await seed(database_urls.owner)
    await run_as(
        database_urls.superuser,
        # An old database: no header names, and the old label of the company field.
        "UPDATE core.field_defs SET synonyms = '{}' WHERE key IN ('title', 'seniority')",
        "UPDATE core.field_defs SET label = 'Source name' WHERE key = 'company_source_name'",
        # Staff changed this one.
        "UPDATE core.field_defs SET synonyms = '{}', label = 'Town', version = 2"
        " WHERE key = 'company_city'",
        # Staff made this one with a standard key, and the type is different.
        "UPDATE core.field_defs SET synonyms = '{}', label = 'Our type', type = 'text',"
        " storage = 'attributes' WHERE key = 'company_type'",
        # Staff gave a standard header name to their own field.
        "UPDATE core.field_defs SET synonyms = '{Job Level}', version = 2 WHERE key = 'skills'",
    )

    assert await seed(database_urls.owner) == 0

    rows = await column(
        database_urls,
        "SELECT concat_ws('|', key, label, cardinality(synonyms), version) FROM core.field_defs"
        " WHERE key IN ('title', 'seniority', 'company_source_name', 'company_city',"
        " 'company_type') ORDER BY key",
    )
    assert rows == [
        "company_city|Town|0|2",
        "company_source_name|Company source name|0|1",
        "company_type|Our type|0|1",
        # "Job Level" stays with the field that staff gave it to.
        f"seniority|Seniority|{len(HEADER_NAMES['seniority']) - 1}|1",
        f"title|Title|{len(HEADER_NAMES['title'])}|1",
    ]
