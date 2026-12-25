"""Adds the starting fields of spec section 5.1: python -m prooflead.fields.seed

It inserts missing keys only. It changes no field that exists, also not an archived field.
It runs after the migrations, with the URL of the table owner.
"""

import asyncio
import os
from collections.abc import Iterator

from sqlalchemy import NullPool, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from prooflead.fields.models import CONTACT_TYPES, Entity, FieldDef, FieldType, Storage
from prooflead.fields.service import LOCK

# One line for each field: key, type, label. A star marks a real column.
_PERSON = {
    "Person": """
        first_name* keyword First name
        middle_name keyword Middle name
        last_name* keyword Last name
        full_name* keyword Full name
        honorific keyword Honorific
        title* text Title
        normalised_title* keyword Normalised title
        seniority* keyword Seniority
        department* keyword Department
        sub_department keyword Sub-department
        person_linkedin_url* url Person LinkedIn URL
        other_profile_urls keyword_list Other profile URLs
        languages keyword_list Languages
        years_of_experience integer Years of experience
        time_in_role integer Time in role (months)
    """,
    "Person location": """
        city* keyword City
        state* keyword State
        country* keyword Country
        postal_code keyword Postal code
        time_zone keyword Time zone
    """,
}
# A person record and a company record have the same system fields.
_SYSTEM = """
    source_class* keyword Source class
    source_name* keyword Source name
    import_batch* keyword Import batch
    collected_date* date Collected date
    created_date* date Created date
    updated_date* date Updated date
    data_score* integer Data score
"""
_COMPANY = {
    "Company": """
        company_name* keyword Company name
        legal_name* keyword Legal name
        alternate_names keyword_list Alternate names
        website* url Website
        domain* keyword Domain
        company_linkedin_url* url Company LinkedIn URL
        facebook_url url Facebook URL
        x_url url X URL
        logo_url url Logo URL
        description text Description
        founded_year* integer Founded year
        company_phone* phone Company phone
    """,
    "Company location": """
        company_street text Company street
        company_city* keyword Company city
        company_state* keyword Company state
        company_country* keyword Company country
        company_postal_code keyword Company postal code
        company_location_count integer Number of locations
    """,
    "Company size": """
        employee_count* integer Employees
        employee_range* keyword Employee range
        revenue* integer Revenue
        revenue_range* keyword Revenue range
        headcount_growth decimal Headcount growth
        employees_by_department keyword_list Employees by department
    """,
    "Classification": """
        industry* keyword Industry
        secondary_industries keyword_list Secondary industries
        niche_tags keyword_list Niche tags
        keywords keyword_list Keywords
        sic_codes keyword_list SIC codes
        naics_codes keyword_list NAICS codes
        nic_codes keyword_list NIC codes
        company_type* keyword Company type
    """,
    "Technology": """
        technologies keyword_list Technologies
        technology_categories keyword_list Technology categories
    """,
    "Funding": """
        latest_funding_stage* keyword Latest funding stage
        latest_funding_amount integer Latest funding amount
        latest_funding_date date Latest funding date
        total_funding* integer Total funding
    """,
    "Structure": """
        parent_company* keyword Parent company
        parent_domain* keyword Parent domain
        ultimate_parent keyword Ultimate parent
        gcc_unit keyword GCC unit
        gcc_city keyword GCC city
        gcc_functions keyword_list GCC functions
    """,
    "India": """
        cin* keyword CIN
        gst_state keyword GST state
        registration_date date Registration date
    """,
    "Signals": """
        signal_types keyword_list Signal types
        latest_signal_date date Latest signal date
        open_jobs integer Open jobs
        job_titles_in_demand keyword_list Job titles in demand
        job_locations keyword_list Job locations
    """,
}

# Each email and each phone has the same set of fields: key end, type, label end.
_EMAILS = {
    "primary_email": "Primary email",
    "secondary_email": "Secondary email",
    "third_email": "Third email",
}
_EMAIL_PARTS = (
    ("", FieldType.email, ""),
    ("_status", FieldType.keyword, " status"),
    ("_catch_all", FieldType.boolean, " catch-all"),
    ("_role_account", FieldType.boolean, " role account"),
    ("_free_domain", FieldType.boolean, " free domain"),
    ("_last_checked_date", FieldType.date, " last checked date"),
)
_PHONES = {
    "mobile_phone": "Mobile phone",
    "work_phone": "Work direct phone",
    "home_phone": "Home phone",
    "other_phone": "Other phone",
}
_PHONE_PARTS = (
    ("", FieldType.phone, " number (E.164)"),
    ("_extension", FieldType.keyword, " extension"),
    ("_line_type", FieldType.keyword, " line type"),
    ("_format_status", FieldType.keyword, " format status"),
    ("_shared", FieldType.boolean, " shared number"),
)
_COLUMNS = frozenset(
    {
        "primary_email",
        "primary_email_status",
        "primary_email_last_checked_date",
        "secondary_email",
        "secondary_email_status",
        "mobile_phone",
        "work_phone",
    }
)


def _field(
    entity: Entity, group: str, key: str, field_type: FieldType, label: str, column: bool
) -> FieldDef:
    contact = field_type in CONTACT_TYPES
    return FieldDef(
        key=key,
        label=label,
        entity=entity,
        type=field_type,
        group_name=group,
        synonyms=[],
        storage=Storage.column if column else Storage.attributes,
        filterable=not contact and field_type != FieldType.url,
        # Only a real column sorts fast.
        sortable=column
        and not contact
        and field_type not in (FieldType.url, FieldType.keyword_list),
        visible=True,
        exportable=True,
        personal_data=contact or entity == Entity.person,
    )


def _listed(entity: Entity, groups: dict[str, str]) -> Iterator[FieldDef]:
    for group, lines in groups.items():
        for line in lines.strip().splitlines():
            key, field_type, label = line.split(maxsplit=2)
            yield _field(
                entity, group, key.rstrip("*"), FieldType(field_type), label, key.endswith("*")
            )


def _system(entity: Entity, prefix: str) -> Iterator[FieldDef]:
    for field in _listed(entity, {"System": _SYSTEM}):
        field.key = prefix + field.key
        # The company fields have the same switches as the person fields.
        field.personal_data = True
        yield field


def _contacts(
    group: str, names: dict[str, str], parts: tuple[tuple[str, FieldType, str], ...]
) -> Iterator[FieldDef]:
    for name, label in names.items():
        for key_end, field_type, label_end in parts:
            key = name + key_end
            yield _field(Entity.person, group, key, field_type, label + label_end, key in _COLUMNS)


def starting_fields() -> list[FieldDef]:
    return [
        *_listed(Entity.person, _PERSON),
        *_system(Entity.person, ""),
        *_contacts("Email", _EMAILS, _EMAIL_PARTS),
        *_contacts("Phone", _PHONES, _PHONE_PARTS),
        *_listed(Entity.company, _COMPANY),
        *_system(Entity.company, "company_"),
    ]


async def seed(url: str) -> int:
    """Inserts the missing fields, and returns how many."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session, session.begin():
            # The row security lets only staff write. This applies to the owner too.
            await session.execute(text("SELECT set_config('app.staff', 'seed', true)"))
            await session.execute(LOCK)
            keys = set(await session.scalars(select(FieldDef.key)))
            query = select(FieldDef.entity, func.max(FieldDef.position)).group_by(FieldDef.entity)
            last: dict[str, int] = dict((await session.execute(query)).all())
            missing = [field for field in starting_fields() if field.key not in keys]
            for field in missing:
                field.position = last[field.entity] = last.get(field.entity, 0) + 1
            session.add_all(missing)
    finally:
        await engine.dispose()
    return len(missing)


def main() -> None:
    count = asyncio.run(seed(os.environ["PL_MIGRATION_DATABASE_URL"]))
    print(f"field seed: {count} fields added")


if __name__ == "__main__":
    main()
