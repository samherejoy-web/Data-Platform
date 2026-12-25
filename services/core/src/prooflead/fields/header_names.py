"""Common column names of source files, for each standard field.

The import suggests a field from these names. Each name leads to one field only.
The names come from Apollo and ZoomInfo files, and from usual Access and SQL Server columns.
"""

import re

# Key, then the names with a semicolon between them. An indented line continues the line above.
_NAMES = """
first_name: First; FName; Given Name; Forename
middle_name: MName; Middle Initial; Middle
last_name: Last; LName; Surname; Family Name
full_name: Name; Contact Name; Person Name; Contact; Contact Person
honorific: Salutation; Prefix; Name Prefix
title: Job Title; Designation; Position; Contact Title
normalised_title: Normalized Title; Standard Title; Standard Job Title
seniority: Seniority Level; Job Level; Title Level
seniority_rank: Level Rank
management_level: Management; Mgmt Level
department: Departments; Dept; Job Department
sub_department: Sub Departments; Sub Dept; Subdepartment
job_function: Function; Functional Area; Job Role
job_specialty: Job Sub Role; Sub Role; Sub Function
person_linkedin_url: LinkedIn; LinkedIn URL; LinkedIn Profile; Contact LinkedIn URL;
    LinkedIn Contact Profile URL
years_of_experience: Total Years of Experience; Experience; Total Experience
time_in_role: Time in Current Role; Months in Role
role_start_date: Job Start Date; Position Start Date
job_change_date: Job Last Changed
city: Person City; Contact City
state: Person State; Contact State; Province
country: Person Country; Contact Country
postal_code: Person Zip Code; Person Postal Code; Person Pincode
metro_area: Person Metro Area
world_region: Person Continent; Person Region
primary_email: Email; Email Address; E-mail; Work Email; Business Email; Email ID; Mail; Email 1
primary_email_status: Email Status
primary_email_catch_all: Primary Email Catch-all Status
secondary_email: Email 2; Alternate Email; Supplemental Email
third_email: Email 3; Tertiary Email
third_email_status: Tertiary Email Status
mobile_phone: Mobile; Mobile Number; Cell; Cell Phone; Mobile No
mobile_phone_do_not_call: Mobile Do Not Call; Mobile DNC; Mobile DND
work_phone: Work Direct Phone; Direct Phone; Direct Phone Number; Direct Dial; Phone;
    Phone Number; Work Phone
work_phone_do_not_call: Direct Phone Do Not Call; Do Not Call; DNC; DND
work_phone_extension: Extension; Ext; Phone Ext
home_phone: Home Phone; Home Number; Residence Phone
other_phone: Other Phone; Alternate Phone; Phone 2
company_name: Company; Account Name; Organization; Organisation; Employer; Firm Name;
    Company Name for Emails
legal_name: Registered Name; Company Legal Name
alternate_names: Also Known As; AKA; DBA
website: Company Website; Web Site; URL; Web; Homepage
domain: Company Domain; Company Domain Name; Email Domain; Website Domain
company_linkedin_url: LinkedIn Company Profile URL; Company LinkedIn; Organization LinkedIn URL
facebook_url: Facebook; Company Facebook URL
x_url: Twitter URL; Twitter; Company Twitter URL
logo_url: Logo; Company Logo
description: Company Description; Short Description; About
founded_year: Founded; Company Founded Year; Year Founded; Year Established
company_phone: Corporate Phone; Company HQ Phone; HQ Phone; Board Number; Switchboard;
    Company Phone Number
company_email: General Email; Company General Email; Info Email
company_street: Company Address; Address; Street; Street Address; Company Street Address
company_city: HQ City; Head Office City
company_state: HQ State; Company Province
company_country: HQ Country; Country HQ
company_postal_code: Company Zip Code; Zip; Zip Code; Pincode; Pin Code; Company Zip
company_location_count: Location Count; Number of Retail Locations; Office Count
employee_count: # Employees; No of Employees; Number of Employees; Employee Size; Headcount;
    Employee Strength
employee_range: Employee Size Range; Company Size; Size Range
revenue: Annual Revenue; Company Revenue; Turnover; Sales Volume; Annual Turnover
revenue_range: Annual Revenue Range; Turnover Range
headcount_growth: Employee Growth; One Year Employee Growth
headcount_growth_two_year: Two Year Employee Growth
industry: Primary Industry; Company Industry; Sector; Vertical
sub_industry: Primary Sub-Industry; Subindustry
industry_group: Industry Sector; Industry Category
secondary_industries: All Industries; Other Industries
sic_codes: SIC; SIC Code; Primary SIC Code
naics_codes: NAICS; NAICS Code; Primary NAICS Code
nic_codes: NIC; NIC Code
company_type: Ownership Type; Organization Type; Type of Company
operating_status: Company Status; Operational Status
technologies: Tech Stack; Technology; Software Used
latest_funding_stage: Latest Funding; Funding Stage; Last Funding Type
latest_funding_amount: Recent Funding Amount; Last Funding Amount
latest_funding_date: Last Raised At; Recent Funding Date; Last Funding Date
total_funding: Total Funding Amount; Total Funding Raised
parent_company: Subsidiary Of; Parent Name; Parent Company Name
ultimate_parent: Ultimate Parent Company Name; Ultimate Parent Name; Global Parent
stock_ticker: Ticker; Ticker Symbol; Stock Symbol
cin: Corporate Identification Number; Company CIN; CIN Number
registration_date: Date of Registration; Date of Incorporation; Incorporation Date
paid_up_capital: Paidup Capital; Paid Up Share Capital
msme_category: MSME; Udyam Category
open_jobs: Job Postings; Number of Open Jobs; Active Job Postings
intent_topics: Primary Intent Topic; Buying Intent
"""


def normal(name: str) -> str:
    """Two headers are the same if only case, spaces or marks are different.

    The number sign becomes a word, because "# Employees" is a count.
    """
    return "".join(re.findall(r"[a-z0-9]+", name.lower().replace("#", "number")))


HEADER_NAMES: dict[str, list[str]] = {
    key: [name.strip() for name in names.split(";")]
    for key, names in (
        line.split(":", 1) for line in _NAMES.strip().replace(";\n    ", ";").splitlines()
    )
}
