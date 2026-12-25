"""Adds the starting fields of spec section 5.1: python -m prooflead.fields.seed

There are 100 fields for a person and 100 for a company.
It inserts missing keys. A standard field that staff never changed also gets the present label
and header names. It changes nothing else in a field that exists.
It runs after the migrations, with the URL of the table owner.
"""

import asyncio
import os
from collections.abc import Iterator

from sqlalchemy import NullPool, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from prooflead.fields.header_names import HEADER_NAMES, normal
from prooflead.fields.models import CONTACT_TYPES, Entity, FieldDef, FieldType, Storage
from prooflead.fields.service import LOCK

# One line for each field: key, type, label. A star marks a real column.
# A minus marks a field that is not a filter, because the filters have a limit.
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
    "Title hierarchy": """
        seniority_rank* integer Seniority rank (1 is highest)
        management_level keyword Management level
        job_function* keyword Job function
        job_specialty keyword Job specialty
        secondary_titles- keyword_list Secondary titles
        reports_to_title- keyword Reports to (title)
        buying_role keyword Buying role
        people_manager boolean Manages people
        founder boolean Founder
        board_member boolean Board member
    """,
    "Career": """
        headline- text Headline
        employment_status keyword Employment status
        role_start_date date Role start date
        company_start_date date Company start date
        time_in_company integer Time in company (months)
        previous_title keyword Previous title
        previous_company keyword Previous company
        previous_seniority keyword Previous seniority
        past_titles keyword_list Past titles
        past_companies keyword_list Past companies
    """,
    "Background": """
        skills keyword_list Skills
        certifications keyword_list Certifications
        schools keyword_list Schools
        degrees- keyword_list Degrees
        fields_of_study- keyword_list Fields of study
        linkedin_connections- integer LinkedIn connections
    """,
    "Person location": """
        city* keyword City
        state* keyword State
        country* keyword Country
        postal_code keyword Postal code
        time_zone keyword Time zone
        world_region keyword World region
        metro_area keyword Metro area
    """,
    "Phone": """
        mobile_phone_do_not_call boolean Mobile phone do not call
        work_phone_do_not_call boolean Work direct phone do not call
    """,
    "Person signals": """
        person_signal_types keyword_list Person signal types
        latest_person_signal_date date Latest person signal date
        job_change_date date Job change date
        promotion_date date Promotion date
        left_company boolean Left the company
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
        company_email email Company email
        alternate_domains- keyword_list Alternate domains
        instagram_url url Instagram URL
        youtube_url url YouTube URL
        crunchbase_url url Crunchbase URL
        operating_status keyword Operating status
        stock_ticker- keyword Stock ticker
        stock_exchange keyword Stock exchange
        company_rankings keyword_list Company rankings
    """,
    "Company location": """
        company_street text Company street
        company_city* keyword Company city
        company_state* keyword Company state
        company_country* keyword Company country
        company_postal_code keyword Company postal code
        company_location_count integer Number of locations
        company_world_region keyword Company world region
        company_metro_area keyword Company metro area
        operating_countries keyword_list Operating countries
    """,
    "Company size": """
        employee_count* integer Employees
        employee_range* keyword Employee range
        revenue* integer Revenue
        revenue_range* keyword Revenue range
        headcount_growth decimal Headcount growth
        employees_by_department keyword_list Employees by department
        company_size_segment keyword Company size segment
        headcount_growth_two_year decimal Headcount growth (two years)
        revenue_growth decimal Revenue growth
        revenue_currency- keyword Revenue currency
        average_employee_tenure- decimal Average employee tenure (years)
        employee_turnover_rate decimal Employee turnover rate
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
        industry_group keyword Industry group
        sub_industry keyword Sub-industry
        business_models keyword_list Business models
        products_services keyword_list Products and services
        competitors keyword_list Competitors
    """,
    "Technology": """
        technologies keyword_list Technologies
        technology_categories keyword_list Technology categories
        email_provider keyword Email provider
        email_gateway- keyword Email gateway
        cloud_providers keyword_list Cloud providers
        crm_system keyword CRM system
    """,
    "Funding": """
        latest_funding_stage* keyword Latest funding stage
        latest_funding_amount integer Latest funding amount
        latest_funding_date date Latest funding date
        total_funding* integer Total funding
        funding_rounds integer Funding rounds
        investors keyword_list Investors
        funding_currency- keyword Funding currency
    """,
    "Structure": """
        parent_company* keyword Parent company
        parent_domain* keyword Parent domain
        ultimate_parent keyword Ultimate parent
        gcc_unit keyword GCC unit
        gcc_city keyword GCC city
        gcc_functions keyword_list GCC functions
        company_relation_type keyword Relation to parent
        hierarchy_level integer Hierarchy level
        subsidiary_count integer Number of subsidiaries
        ultimate_parent_domain- keyword Ultimate parent domain
    """,
    "India": """
        cin* keyword CIN
        gst_state keyword GST state
        registration_date date Registration date
        paid_up_capital integer Paid-up capital
        msme_category keyword MSME category
    """,
    "Signals": """
        signal_types keyword_list Signal types
        latest_signal_date date Latest signal date
        open_jobs integer Open jobs
        job_titles_in_demand keyword_list Job titles in demand
        job_locations keyword_list Job locations
        hiring_departments keyword_list Hiring departments
        leadership_change_date date Leadership change date
        expansion_date date Expansion date
        acquisition_date date Acquisition date
        layoff_date date Layoff date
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
    entity: Entity,
    group: str,
    key: str,
    field_type: FieldType,
    label: str,
    column: bool,
    filterable: bool = True,
) -> FieldDef:
    contact = field_type in CONTACT_TYPES
    return FieldDef(
        key=key,
        label=label,
        entity=entity,
        type=field_type,
        group_name=group,
        synonyms=HEADER_NAMES.get(key, []),
        storage=Storage.column if column else Storage.attributes,
        filterable=filterable and not contact and field_type != FieldType.url,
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
                entity,
                group,
                key.rstrip("*-"),
                FieldType(field_type),
                label,
                column=key.endswith("*"),
                filterable=not key.endswith("-"),
            )


def _system(entity: Entity, prefix: str) -> Iterator[FieldDef]:
    for field in _listed(entity, {"System": _SYSTEM}):
        if prefix:
            # The mapping list shows both entities, so each label must be different.
            field.key = prefix + field.key
            field.label = f"Company {field.label.lower()}"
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


async def _refresh(session: AsyncSession) -> None:
    """Gives the standard label and header names to each standard field in its first version.

    Each change by staff makes a new version, so this changes no work of staff.
    """
    standard = {field.key: field for field in starting_fields()}
    fields = (await session.scalars(select(FieldDef))).all()
    taken = {normal(name) for field in fields for name in field.synonyms}
    for field in fields:
        base = standard.get(field.key)
        # Staff can make a field with a standard key. Its type, entity or storage can be different.
        if (
            base is None
            or field.version != 1
            or (field.entity, field.type, field.storage) != (base.entity, base.type, base.storage)
        ):
            continue
        if field.storage == Storage.column:  # staff cannot make a column field
            field.label = base.label
        if not field.synonyms:
            field.synonyms = [name for name in base.synonyms if normal(name) not in taken]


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
            await session.flush()
            await _refresh(session)
    finally:
        await engine.dispose()
    return len(missing)


def main() -> None:
    count = asyncio.run(seed(os.environ["PL_MIGRATION_DATABASE_URL"]))
    print(f"field seed: {count} fields added")


if __name__ == "__main__":
    main()
