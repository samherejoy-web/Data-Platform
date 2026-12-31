// Makes the synthetic companies, people and signals of the demo. No value is from a real person.
// Each domain ends with .example, and each phone number is 555-01XX, which nobody can own.

// A generator with a fixed start, so each run gives the same data.
export const makeRandom = (seed) => {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let mixed = Math.imul(state ^ (state >>> 15), 1 | state);
    mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed;
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 4294967296;
  };
};

const words = (text) => text.split(/\s*,\s*/);
const FIRST_IN = words('Aarav, Aditi, Akash, Ananya, Arjun, Bhavna, Chetan, Deepa, Divya, Farhan, Gaurav, Harini, Ishaan, Jaya, Karan, Kavya, Lakshmi, Manish, Meera, Mohit, Nandini, Neha, Nikhil, Pooja, Pranav, Priya, Rahul, Ravi, Ritu, Rohan, Sameer, Sana, Shreya, Sunil, Tanvi, Uday, Varun, Vidya, Vikram, Zoya');
const LAST_IN = words('Agarwal, Bhat, Chandra, Desai, Fernandes, Ghosh, Gupta, Hegde, Iyer, Jain, Joshi, Kapoor, Khan, Kulkarni, Kumar, Malhotra, Mehta, Menon, Mishra, Nair, Patel, Pillai, Rao, Reddy, Saxena, Shah, Sharma, Singh, Subramanian, Verma');
const FIRST_US = words('Adam, Alicia, Amber, Brian, Caleb, Carmen, Daniel, Diana, Elena, Ethan, Felix, Grace, Hannah, Isaac, Jasmine, Jordan, Kevin, Laura, Leah, Marcus, Megan, Nathan, Nina, Oscar, Paige, Quentin, Rachel, Samuel, Tara, Victor');
const LAST_US = words('Abbott, Barnes, Bennett, Calloway, Carter, Cruz, Dalton, Ellis, Fischer, Garcia, Hayes, Holloway, Jensen, Keller, Lawson, Marsh, Mercer, Nolan, Ortiz, Parker, Quinn, Ramirez, Sawyer, Sutton, Tran, Vance, Walsh, Whitaker, Young, Zimmerman');
const NAME_A = words('Alto, Beryl, Cindra, Dovetail, Emberly, Fernway, Glint, Halcyon, Indigo, Juniper, Kestrel, Lumen, Marlow, Nimbra, Orchid, Pelican, Quillon, Rivermark, Saffron, Tamarind, Umbra, Vantor, Willowby, Yarrow, Zephra');
const NAME_B = {
  Software: ['Cloud', 'Labs', 'Software'],
  'Financial services': ['Capital', 'Finance', 'Payments'],
  Manufacturing: ['Industries', 'Works', 'Components'],
  Healthcare: ['Health', 'Diagnostics', 'Care'],
  Retail: ['Retail', 'Stores', 'Market'],
  Logistics: ['Logistics', 'Freight', 'Cargo'],
  Energy: ['Energy', 'Power', 'Solar'],
  Education: ['Learning', 'Academy', 'Education'],
  'IT services and IT consulting': ['Technologies', 'Consulting', 'Infotech'],
};
const SUB = {
  Software: 'Business software', 'Financial services': 'Digital payments', Manufacturing: 'Auto components',
  Healthcare: 'Diagnostics', Retail: 'E-commerce', Logistics: 'Freight forwarding', Energy: 'Solar power',
  Education: 'Online learning', 'IT services and IT consulting': 'Application services',
};
const CITIES = {
  India: [['Bengaluru', 'Karnataka'], ['Hyderabad', 'Telangana'], ['Pune', 'Maharashtra'], ['Mumbai', 'Maharashtra'], ['Chennai', 'Tamil Nadu'], ['Gurugram', 'Haryana'], ['Noida', 'Uttar Pradesh'], ['Kochi', 'Kerala']],
  'United States': [['Austin', 'Texas'], ['Boston', 'Massachusetts'], ['Chicago', 'Illinois'], ['Denver', 'Colorado'], ['New York', 'New York'], ['San Francisco', 'California'], ['Seattle', 'Washington'], ['Atlanta', 'Georgia']],
  Germany: [['Munich', 'Bavaria'], ['Berlin', 'Berlin']],
  'United Kingdom': [['London', 'England'], ['Leeds', 'England']],
  Japan: [['Tokyo', 'Tokyo']],
};
const TITLES = words('Chief Executive Officer, Chief Technology Officer, Chief Financial Officer, Chief Marketing Officer, Founder, VP Sales, VP Engineering, Vice President of Marketing, Head of Human Resources, Head of Data, Head of Procurement, Director of Sales, Director of Finance, Director of Product Management, Engineering Manager, Marketing Manager, Sales Manager, HR Manager, Operations Manager, IT Manager, Senior Software Engineer, Senior Data Analyst, Senior Accountant, Account Executive, Software Engineer, Business Analyst, Recruiter, Customer Success Manager, Marketing Intern');
const SKILLS = words('Salesforce, Python, Budgeting, Negotiation, Kubernetes, SQL, Recruiting, SEO, Forecasting, Java, Procurement, Excel, Product strategy, Data modeling');
const TECH = words('Salesforce, HubSpot, AWS, Microsoft Azure, Google Cloud, Snowflake, Kubernetes, SAP, Tableau, Zendesk, Slack, Jira, Shopify, PostgreSQL');
const STAGES = ['Seed', 'Series A', 'Series B', 'Series C', 'Private equity'];
const RANGES = [[10, '1-10'], [50, '11-50'], [200, '51-200'], [500, '201-500'], [1000, '501-1000'], [5000, '1001-5000'], [10000, '5001-10000'], [Infinity, '10001+']];
const MONEY = [[1e6, 'Under $1M'], [1e7, '$1M-$10M'], [5e7, '$10M-$50M'], [2.5e8, '$50M-$250M'], [1e9, '$250M-$1B'], [Infinity, 'Over $1B']];
const AREAS = [212, 303, 312, 404, 415, 512, 617, 206, 213, 305, 313, 314, 323, 408, 412, 416, 502, 503, 504, 510, 513, 515, 516, 518, 585, 602, 603, 608, 612, 614, 615, 616, 619, 626, 650, 702, 703, 704, 713, 714, 716, 718, 720, 801, 802, 803, 804, 805, 808, 813, 816, 817, 818, 847, 858, 901, 904, 916, 919, 949, 972, 973];

const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
const rangeOf = (list, value) => list.find(([most]) => value <= most)[1];

export const makeData = (today = new Date()) => {
  const random = makeRandom(20261231);
  const pick = (list) => list[Math.floor(random() * list.length)];
  const between = (low, high) => low + Math.floor(random() * (high - low + 1));
  const some = (list, count) => [...new Set(Array.from({ length: count }, () => pick(list)))].join('; ');
  const ago = (days) => new Date(today.getTime() - days * 86_400_000).toISOString().slice(0, 10);
  let phones = 0;
  const phone = () => {
    const number = phones++;
    const area = AREAS[Math.floor(number / 100) % AREAS.length];
    return `+1${area}55501${String(number % 100).padStart(2, '0')}`;
  };

  const names = [];
  for (const [industry, ends] of Object.entries(NAME_B))
    for (const first of NAME_A) for (const end of ends) names.push([`${first} ${end}`, industry]);
  // The same order each time, but mixed.
  for (let i = names.length - 1; i > 0; i--) {
    const j = Math.floor(random() * (i + 1));
    [names[i], names[j]] = [names[j], names[i]];
  }

  const companies = [];
  const company = (name, industry, country, employees, more = {}) => {
    const domain = `${slug(name)}.example`;
    const [city, state] = pick(CITIES[country]);
    const revenue = employees * between(40, 220) * 1000;
    const funded = employees < 3000 && random() < 0.45;
    const amount = between(2, 90) * 1_000_000;
    const row = {
      company_name: name, legal_name: country === 'India' ? `${name} Private Limited` : `${name} Inc`,
      domain, website: `https://www.${domain}`, company_linkedin_url: `https://www.linkedin.com/company/demo-${slug(name)}`,
      description: `${name} is a synthetic ${industry.toLowerCase()} company for tests.`,
      founded_year: between(1975, 2022), company_phone: phone(), company_city: city, company_state: state, company_country: country,
      employee_count: employees, employee_range: rangeOf(RANGES, employees),
      revenue, revenue_range: rangeOf(MONEY, revenue), revenue_currency: 'USD', industry, sub_industry: SUB[industry],
      company_type: employees > 5000 ? 'Public company' : 'Privately held', operating_status: 'Active',
      headcount_growth: ((random() - 0.25) * 40).toFixed(1), technologies: some(TECH, 5), keywords: `${SUB[industry]}; ${industry}`,
      latest_funding_stage: funded ? pick(STAGES) : '', latest_funding_amount: funded ? amount : '',
      latest_funding_date: funded ? ago(between(20, 900)) : '', total_funding: funded ? amount * between(1, 3) : '',
      parent_company: '', parent_domain: '', company_relation_type: '', ...more,
    };
    companies.push(row);
    return row;
  };

  const service = names.filter(([, industry]) => industry.startsWith('IT '));
  const other = names.filter(([, industry]) => !industry.startsWith('IT '));
  const abroad = ['United States', 'United States', 'Germany', 'United Kingdom', 'Japan'];
  const cities = ['Bengaluru', 'Hyderabad', 'Pune'];
  for (let i = 0; i < 26; i++) {
    const [name, industry] = (i % 6 === 5 ? service : other).pop();
    const parent = company(name, industry, abroad[i % abroad.length], between(4000, 60000));
    for (const city of cities.slice(0, 1 + (i % 3))) {
      const state = CITIES.India.find(([one]) => one === city)[1];
      company(`${name} ${city}`, industry, 'India', between(80, 4500), {
        company_city: city, company_state: state, parent_company: name, parent_domain: parent.domain, company_relation_type: 'gcc_unit',
        latest_funding_stage: '', latest_funding_amount: '', latest_funding_date: '', total_funding: '',
      });
    }
  }
  const size = () => Math.round(10 ** (0.9 + random() * 3));
  for (let i = 0; i < 230; i++) {
    const [name, industry] = (i % 8 === 7 ? service : other).pop();
    company(name, industry, i % 2 ? 'India' : 'United States', size());
  }

  const people = [];
  const person = (at, number) => {
    const home = at.company_country === 'India';
    const first = pick(home ? FIRST_IN : FIRST_US);
    const last = pick(home ? LAST_IN : LAST_US);
    const chance = random();
    const status = chance < 0.78 ? 'Valid' : chance < 0.88 ? 'Catch-all' : chance < 0.95 ? 'Unknown' : 'Invalid';
    return {
      first_name: first, last_name: last, title: pick(TITLES),
      person_linkedin_url: `https://www.linkedin.com/in/demo-${slug(first)}-${slug(last)}-${number}`,
      city: at.company_city, state: at.company_state, country: at.company_country,
      // The number keeps each address different.
      primary_email: `${slug(first)}.${slug(last)}${number}@${at.domain}`,
      primary_email_status: status, primary_email_last_checked_date: ago(between(1, 20)),
      mobile_phone: random() < 0.55 ? phone() : '', work_phone: random() < 0.35 ? phone() : '',
      mobile_phone_do_not_call: random() < 0.08 ? 'yes' : 'no',
      years_of_experience: between(1, 30), skills: some(SKILLS, 4),
      company_name: at.company_name, domain: at.domain, company_country: at.company_country,
    };
  };
  for (const at of companies)
    for (let i = 0; i < Math.min(28, 4 + Math.round(Math.log2(at.employee_count) * 0.8)); i++) people.push(person(at, people.length + 1));

  const india = people.filter((one) => one.country === 'India');
  const rest = people.filter((one) => one.country !== 'India');
  // People that we know already with a new title, some new people, and rows that the import refuses.
  const event = [
    ...rest.slice(0, 60).map((one) => ({ ...one, title: 'Director of Operations' })),
    ...Array.from({ length: 40 }, (_, i) => person(companies[i * 3], 90_000 + i)),
    ...Array.from({ length: 8 }, () => ({ title: 'Visitor', city: 'Austin', country: 'United States' })),
  ];
  const wrong = Array.from({ length: 25 }, (_, i) => person(companies[i], 95_000 + i));

  const signals = [];
  companies.forEach((one, i) => {
    const add = (kind, days, detail = {}) => signals.push({ company: one.domain, kind, on: ago(days), detail });
    if (i % 2 === 0) add('hiring', between(1, 45), { open_jobs: between(3, 140), titles: some(TITLES, 3).split('; '), locations: [one.company_city], departments: ['Engineering', 'Sales'] });
    if (one.latest_funding_stage && i % 3 === 0) add('funding', between(5, 80), { stage: one.latest_funding_stage, amount: one.latest_funding_amount, currency: 'USD' });
    if (i % 7 === 0) add('leadership_change', between(3, 85));
    if (i % 9 === 0) add('expansion', between(3, 85));
    if (i % 23 === 0) add('layoff', between(3, 85));
    if (i % 13 === 0) add('product_launch', between(3, 85));
  });
  return { companies, india, rest, event, wrong, signals };
};

export const toCsv = (rows, columns = Object.keys(rows[0]), headers = columns) => {
  const cell = (value) => {
    const text = String(value ?? '');
    return /[",\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  };
  return [headers, ...rows.map((row) => columns.map((key) => row[key]))].map((line) => line.map(cell).join(',')).join('\n') + '\n';
};
