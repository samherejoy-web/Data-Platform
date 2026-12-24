import asyncio
import os
import subprocess
import sys

from conftest import DatabaseUrls, run_as, scalars
from sqlalchemy import text

from prooflead.fields.seed import seed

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


async def column(urls: DatabaseUrls, query: str) -> list[object]:
    return await scalars(urls.superuser, text(query))


async def test_the_seed_creates_every_field(database_urls: DatabaseUrls) -> None:
    expected = [*PEOPLE, *EMAILS, *PHONES, *COMPANIES]

    assert await seed(database_urls.owner) == len(expected)

    keys = await column(database_urls, "SELECT key FROM core.field_defs")
    assert sorted(map(str, keys)) == sorted(expected)
    people = await column(database_urls, "SELECT key FROM core.field_defs WHERE entity='person'")
    assert sorted(map(str, people)) == sorted([*PEOPLE, *EMAILS, *PHONES])
    [columns] = await column(
        database_urls, "SELECT count(*) FROM core.field_defs WHERE storage = 'column'"
    )
    assert isinstance(columns, int) and 40 <= columns <= 55
    [filterable] = await column(
        database_urls, "SELECT count(*) FROM core.field_defs WHERE filterable"
    )
    assert isinstance(filterable, int) and filterable <= 200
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
        "UPDATE core.field_defs SET label = 'Given name' WHERE key = 'first_name'",
        "UPDATE core.field_defs SET status = 'archived', archived_at = now() WHERE key = 'title'",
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
