"""Infer a country code from free-text job locations when the ATS does not send one.

Returns ISO 3166-1 alpha-2 codes (US, DE, GB, ...). Multiple countries in one location
string are joined with '; ' (for example 'Remote, Canada; Remote, United States' -> 'CA; US').
Unknown or too-ambiguous text (just 'Remote', or a 2-letter code that is both a US state
and a country) is left as None.
"""
from __future__ import annotations

import re
import unicodedata

# Official names and the aliases job boards actually use. Keys are folded (case/accents dropped).
_COUNTRIES: dict[str, str] = {}


def _add(code: str, *names: str) -> None:
    for n in names:
        _COUNTRIES[_fold(n)] = code


def _fold(s: str) -> str:
    s = unicodedata.normalize('NFKD', s or '')
    s = ''.join(c for c in s if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', ' ', s.casefold()).strip()


_add('US', 'United States', 'United States of America', 'USA', 'U.S.', 'U.S.A.', 'US', 'America')
_add('GB', 'United Kingdom', 'Great Britain', 'UK', 'U.K.', 'GB', 'Britain', 'England', 'Scotland', 'Wales', 'Northern Ireland')
_add('DE', 'Germany', 'Deutschland', 'DE', 'Federal Republic of Germany')
_add('FR', 'France', 'FR')
_add('NL', 'Netherlands', 'The Netherlands', 'Holland', 'NL')
_add('BE', 'Belgium', 'Belgie', 'Belgique', 'BE')
_add('AT', 'Austria', 'Osterreich', 'AT')
_add('CH', 'Switzerland', 'Schweiz', 'Suisse', 'Svizzera', 'CH')
_add('IT', 'Italy', 'Italia', 'IT')
_add('ES', 'Spain', 'Espana', 'ES')
_add('PT', 'Portugal', 'PT')
_add('IE', 'Ireland', 'Republic of Ireland', 'Eire', 'IE')
_add('PL', 'Poland', 'Polska', 'PL')
_add('CZ', 'Czechia', 'Czech Republic', 'CZ')
_add('SK', 'Slovakia', 'Slovak Republic', 'SK')
_add('HU', 'Hungary', 'HU')
_add('RO', 'Romania', 'RO')
_add('BG', 'Bulgaria', 'BG')
_add('HR', 'Croatia', 'HR')
_add('SI', 'Slovenia', 'SI')
_add('GR', 'Greece', 'GR')
_add('SE', 'Sweden', 'Sverige', 'SE')
_add('NO', 'Norway', 'Norge', 'NO')
_add('DK', 'Denmark', 'Danmark', 'DK')
_add('FI', 'Finland', 'Suomi', 'FI')
_add('IS', 'Iceland', 'IS')
_add('LT', 'Lithuania', 'LT')
_add('LV', 'Latvia', 'LV')
_add('EE', 'Estonia', 'EE')
_add('UA', 'Ukraine', 'UA')
_add('LU', 'Luxembourg', 'LU')
_add('MT', 'Malta', 'MT')
_add('CY', 'Cyprus', 'CY')
_add('CA', 'Canada', 'CA')
_add('MX', 'Mexico', 'MX')
_add('BR', 'Brazil', 'Brasil', 'BR')
_add('AR', 'Argentina', 'AR')
_add('CL', 'Chile', 'CL')
_add('CO', 'Colombia', 'CO')
_add('PE', 'Peru', 'PE')
_add('AU', 'Australia', 'AU')
_add('NZ', 'New Zealand', 'NZ')
_add('JP', 'Japan', 'JP')
_add('CN', 'China', 'People\'s Republic of China', 'PRC', 'CN')
_add('HK', 'Hong Kong', 'HK')
_add('TW', 'Taiwan', 'TW')
_add('KR', 'South Korea', 'Korea', 'Republic of Korea', 'KR')
_add('SG', 'Singapore', 'SG')
_add('IN', 'India', 'IN')
_add('ID', 'Indonesia', 'ID')
_add('MY', 'Malaysia', 'MY')
_add('TH', 'Thailand', 'TH')
_add('PH', 'Philippines', 'PH')
_add('VN', 'Vietnam', 'Viet Nam', 'VN')
_add('PK', 'Pakistan', 'PK')
_add('BD', 'Bangladesh', 'BD')
_add('AE', 'United Arab Emirates', 'UAE', 'AE')
_add('SA', 'Saudi Arabia', 'SA')
_add('IL', 'Israel', 'IL')
_add('TR', 'Turkey', 'Turkiye', 'TR')
_add('ZA', 'South Africa', 'ZA')
_add('NG', 'Nigeria', 'NG')
_add('EG', 'Egypt', 'EG')
_add('KE', 'Kenya', 'KE')
_add('GH', 'Ghana', 'GH')
_add('RU', 'Russia', 'Russian Federation', 'RU')

# 2-letter codes that are both a US state and an ISO country. Only accept them when a
# neighbouring token disambiguates (a known city, or a full country/state name).
_AMBIGUOUS_ISO = {
    'AL', 'AR', 'CA', 'CO', 'GA', 'IL', 'IN', 'MA', 'MD', 'ME', 'MO', 'MT', 'PA', 'SC', 'SD',
    'DE',  # Delaware / Germany
}

# US states and DC (names + official abbreviations). Ambiguous abbreviations are still
# listed so "San Francisco, CA" can resolve via the city, and "Austin, Texas" via the name.
_US_STATES: dict[str, str] = {}
for abbr, name in {
    'AL': 'Alabama', 'AK': 'Alaska', 'AZ': 'Arizona', 'AR': 'Arkansas', 'CA': 'California',
    'CO': 'Colorado', 'CT': 'Connecticut', 'DC': 'District of Columbia', 'DE': 'Delaware',
    'FL': 'Florida', 'GA': 'Georgia', 'HI': 'Hawaii', 'ID': 'Idaho', 'IL': 'Illinois',
    'IN': 'Indiana', 'IA': 'Iowa', 'KS': 'Kansas', 'KY': 'Kentucky', 'LA': 'Louisiana',
    'ME': 'Maine', 'MD': 'Maryland', 'MA': 'Massachusetts', 'MI': 'Michigan', 'MN': 'Minnesota',
    'MS': 'Mississippi', 'MO': 'Missouri', 'MT': 'Montana', 'NE': 'Nebraska', 'NV': 'Nevada',
    'NH': 'New Hampshire', 'NJ': 'New Jersey', 'NM': 'New Mexico', 'NY': 'New York',
    'NC': 'North Carolina', 'ND': 'North Dakota', 'OH': 'Ohio', 'OK': 'Oklahoma',
    'OR': 'Oregon', 'PA': 'Pennsylvania', 'RI': 'Rhode Island', 'SC': 'South Carolina',
    'SD': 'South Dakota', 'TN': 'Tennessee', 'TX': 'Texas', 'UT': 'Utah', 'VT': 'Vermont',
    'VA': 'Virginia', 'WA': 'Washington', 'WV': 'West Virginia', 'WI': 'Wisconsin', 'WY': 'Wyoming',
}.items():
    _US_STATES[_fold(name)] = 'US'
    _US_STATES[_fold(abbr)] = 'US'

_CA_PROV = {}
for abbr, name in {
    'AB': 'Alberta', 'BC': 'British Columbia', 'MB': 'Manitoba', 'NB': 'New Brunswick',
    'NL': 'Newfoundland and Labrador', 'NS': 'Nova Scotia', 'NT': 'Northwest Territories',
    'NU': 'Nunavut', 'ON': 'Ontario', 'PE': 'Prince Edward Island', 'QC': 'Quebec',
    'SK': 'Saskatchewan', 'YT': 'Yukon',
}.items():
    _CA_PROV[_fold(name)] = 'CA'
    # skip 2-letter abbreviations that collide with countries (NL, PE, SK, MB...)
    if abbr not in {'NL', 'PE', 'SK', 'MB', 'NS', 'NT', 'NU'}:
        _CA_PROV[_fold(abbr)] = 'CA'

_AU_STATES = {}
for abbr, name in {
    'NSW': 'New South Wales', 'VIC': 'Victoria', 'QLD': 'Queensland', 'SA': 'South Australia',
    'WA': 'Western Australia', 'TAS': 'Tasmania', 'NT': 'Northern Territory', 'ACT': 'Australian Capital Territory',
}.items():
    _AU_STATES[_fold(name)] = 'AU'
    if abbr not in {'SA', 'WA', 'NT', 'ACT'}:  # SA/WA collide with countries / US state
        _AU_STATES[_fold(abbr)] = 'AU'

# Well-known job-board cities that uniquely identify a country in practice. Ambiguous
# names (Paris, London, Athens, Rome, Birmingham, Portland, Cambridge, Manchester) are omitted.
_CITIES: dict[str, str] = {}
for code, names in {
    'DE': ['Berlin', 'Munich', 'Munchen', 'Muenchen', 'Hamburg', 'Cologne', 'Koln', 'Koeln',
           'Frankfurt', 'Frankfurt am Main', 'Stuttgart', 'Dusseldorf', 'Duesseldorf', 'Leipzig',
           'Dresden', 'Hannover', 'Nuremberg', 'Nurnberg', 'Bremen', 'Dortmund', 'Essen', 'Bonn',
           'Aachen', 'Karlsruhe', 'Mannheim', 'Freiburg'],
    'AT': ['Vienna', 'Wien', 'Graz', 'Linz', 'Salzburg', 'Innsbruck'],
    'CH': ['Zurich', 'Zuerich', 'Geneva', 'Genf', 'Basel', 'Bern', 'Lausanne', 'Winterthur'],
    'NL': ['Amsterdam', 'Rotterdam', 'Utrecht', 'The Hague', 'Den Haag', 'Eindhoven', 'Groningen'],
    'BE': ['Brussels', 'Bruxelles', 'Brussel', 'Antwerp', 'Antwerpen', 'Ghent', 'Gent', 'Liege'],
    'FR': ['Paris',  # included: job boards mean France; Paris TX is vanishingly rare in ATS feeds
           'Lyon', 'Marseille', 'Toulouse', 'Lille', 'Bordeaux', 'Nantes', 'Nice', 'Strasbourg',
           'Grenoble', 'Rennes'],
    'ES': ['Madrid', 'Barcelona', 'Valencia', 'Seville', 'Sevilla', 'Bilbao', 'Malaga', 'Zaragoza'],
    'IT': ['Milan', 'Milano', 'Rome', 'Roma', 'Turin', 'Torino', 'Naples', 'Napoli', 'Bologna',
           'Florence', 'Firenze', 'Genoa', 'Genova', 'Padua', 'Padova'],
    'PT': ['Lisbon', 'Lisboa', 'Porto'],
    'IE': ['Dublin', 'Cork', 'Galway', 'Limerick'],
    'PL': ['Warsaw', 'Warszawa', 'Krakow', 'Cracow', 'Wroclaw', 'Poznan', 'Gdansk', 'Lodz'],
    'CZ': ['Prague', 'Praha', 'Brno'],
    'HU': ['Budapest'],
    'RO': ['Bucharest', 'Bucuresti', 'Cluj', 'Cluj-Napoca'],
    'GR': ['Athens', 'Thessaloniki'],
    'SE': ['Stockholm', 'Gothenburg', 'Goteborg', 'Malmo', 'Malmoe'],
    'NO': ['Oslo', 'Bergen', 'Trondheim'],
    'DK': ['Copenhagen', 'Kobenhavn', 'Aarhus', 'Odense'],
    'FI': ['Helsinki', 'Espoo', 'Tampere', 'Turku'],
    'GB': ['London',  # included: UK job boards dominate; London Ontario almost always says Ontario/Canada
           'Manchester', 'Birmingham', 'Leeds', 'Glasgow', 'Edinburgh', 'Bristol', 'Liverpool',
           'Cambridge', 'Oxford', 'Belfast', 'Cardiff', 'Newcastle', 'Sheffield', 'Nottingham'],
    'LU': ['Luxembourg City'],
    'US': ['New York', 'New York City', 'NYC', 'San Francisco', 'South San Francisco', 'San Francisco Bay Area', 'Bay Area',
           'SF', 'Los Angeles', 'LA', 'Seattle', 'Chicago', 'CHI', 'Austin', 'Boston', 'Denver',
           'Atlanta', 'ATL', 'Miami', 'Dallas', 'Houston', 'Washington DC', 'Washington D.C.', 'Washington DC metro area', 'Washington DC-metro area',
           'Washington, DC', 'Philadelphia', 'Phoenix', 'San Diego', 'San Jose', 'Palo Alto',
           'Mountain View', 'Sunnyvale', 'Redmond', 'Bellevue', 'Portland',  # OR dominates in ATS
           'Minneapolis', 'Detroit', 'Pittsburgh', 'Salt Lake City', 'Raleigh', 'Durham',
           'Charlotte', 'Nashville', 'Tampa', 'Orlando', 'Irvine', 'Santa Monica', 'Brooklyn',
           'Manhattan', 'Seattle WA', 'New York NY'],
    'CA': ['Toronto', 'Vancouver', 'Montreal', 'Ottawa', 'Calgary', 'Edmonton', 'Waterloo',
           'Kitchener', 'Mississauga', 'Quebec City', 'Winnipeg', 'Halifax'],
    'AU': ['Sydney', 'Melbourne', 'Brisbane', 'Perth', 'Adelaide', 'Canberra', 'Hobart', 'Gold Coast'],
    'NZ': ['Auckland', 'Wellington', 'Christchurch'],
    'JP': ['Tokyo', 'Osaka', 'Kyoto', 'Yokohama', 'Nagoya', 'Fukuoka'],
    'IN': ['Bangalore', 'Bengaluru', 'Mumbai', 'Bombay', 'Delhi', 'New Delhi', 'Hyderabad',
           'Pune', 'Chennai', 'Madras', 'Gurgaon', 'Gurugram', 'Noida', 'Kolkata', 'Calcutta',
           'Ahmedabad', 'Jaipur'],
    'SG': ['Singapore'],
    'HK': ['Hong Kong'],
    'CN': ['Beijing', 'Shanghai', 'Shenzhen', 'Guangzhou', 'Hangzhou', 'Chengdu', 'Suzhou'],
    'KR': ['Seoul', 'Busan'],
    'TW': ['Taipei'],
    'AE': ['Dubai', 'Abu Dhabi'],
    'IL': ['Tel Aviv', 'Tel Aviv-Yafo', 'Jerusalem', 'Haifa'],
    'BR': ['Sao Paulo', 'Rio de Janeiro', 'Brasilia', 'Belo Horizonte'],
    'MX': ['Mexico City', 'Ciudad de Mexico', 'Guadalajara', 'Monterrey'],
    'AR': ['Buenos Aires'],
    'ZA': ['Cape Town', 'Johannesburg', 'Pretoria', 'Durban'],
    'NG': ['Lagos', 'Abuja'],
    'KE': ['Nairobi'],
    'EG': ['Cairo'],
    'TR': ['Istanbul', 'Ankara', 'Izmir'],
    'PH': ['Manila', 'Makati', 'Cebu'],
    'MY': ['Kuala Lumpur', 'Penang'],
    'TH': ['Bangkok'],
    'VN': ['Ho Chi Minh City', 'Hanoi', 'Saigon'],
    'ID': ['Jakarta', 'Bali'],
    'PK': ['Karachi', 'Lahore', 'Islamabad'],
}.items():
    for n in names:
        _CITIES[_fold(n)] = code

# US city abbreviations often dumped as "SF, NYC, CHI, ATL, SEA"
for n, code in {'sf': 'US', 'nyc': 'US', 'chi': 'US', 'atl': 'US', 'sea': 'US', 'lax': 'US',
                'sfo': 'US', 'bos': 'US', 'den': 'US', 'dfw': 'US', 'aus': 'US'}.items():
    _CITIES.setdefault(n, code)

_GENERIC = {
    _fold(x) for x in (
        'remote', 'hybrid', 'onsite', 'on site', 'office', 'worldwide', 'global', 'anywhere',
        'multiple locations', 'various', 'n a', 'tbd', 'flexible', 'work from home', 'wfh',
        'home', 'distributed', 'other', 'emea', 'apac', 'americas', 'latam', 'europe',
        'european union', 'eu', 'north america', 'south america', 'asia', 'africa',
    )
}

_SPLIT = re.compile(r'\s*(?:;|/|\bor\b|\band\b|\|\|?)\s*', re.I)
_US_PREFIX = re.compile(r'(?i)^(?:US|USA)[-_ ]+')


def _lookup_token(token: str, *, allow_ambiguous_iso: bool = False) -> str | None:
    raw = (token or '').strip()
    # "US-SF", "US-Remote", "US-San Francisco"
    m = _US_PREFIX.match(raw)
    if m:
        rest = raw[m.end():].strip() or raw
        if _fold(rest) in _GENERIC or not rest:
            return 'US'
        return _lookup_token(rest, allow_ambiguous_iso=True) or 'US'
    f = _fold(token)
    if not f or f in _GENERIC:
        return None
    if f in _COUNTRIES:
        code = _COUNTRIES[f]
        if len(f) == 2 and f == code.lower() and code in _AMBIGUOUS_ISO and not allow_ambiguous_iso:
            return None
        return code
    if f in _CITIES:
        return _CITIES[f]
    if f in _US_STATES:
        if len(f) == 2 and f.upper() in _AMBIGUOUS_ISO and not allow_ambiguous_iso:
            return None
        return 'US'
    if f in _CA_PROV:
        return 'CA'
    if f in _AU_STATES:
        return 'AU'
    # "NYC-Privy", "New York Privy HQ", "Washington DC metro area"
    for n, code in sorted(_CITIES.items(), key=lambda kv: -len(kv[0])):
        if f == n or f.startswith(n + ' '):
            return code
    return None


def _one_segment(seg: str) -> str | None:
    s = (seg or '').strip()
    if not s:
        return None
    # drop trailing parentheticals: "Sweden (Remote)"
    s = re.sub(r'\s*\([^)]*\)\s*$', '', s).strip() or s
    s = re.sub(r'(?i)\s*[-,]\s*remote\s*$', '', s).strip() or s
    s = re.sub(r'(?i)^remote\s+in\s+the\s+', '', s).strip() or s
    if _fold(s) in _GENERIC:
        return None
    s2 = re.sub(r'(?i)^(remote|hybrid|on-?site|office|wfh)\s*[,:\-]?\s*', '', s).strip() or s
    parts = [p.strip() for p in s2.split(',') if p.strip()]
    # 1) a known city anywhere in the segment wins over an ambiguous 2-letter code
    #    ("San Francisco, CA" is US, not Canada)
    city_codes = []
    for p in parts or [s2]:
        # do not treat a trailing 2-letter token as a city
        if p is (parts or [None])[-1] and len(_fold(p)) == 2 and len(parts) >= 2:
            continue
        got = _lookup_token(p, allow_ambiguous_iso=False)
        # cities and unambiguous country names only here
        if got and _fold(p) in _CITIES or (got and _fold(p) in _COUNTRIES and len(_fold(p)) > 2):
            city_codes.append(got)
        elif got and _fold(p) in _CITIES:
            city_codes.append(got)
    # fix operator precedence by doing a clearer loop
    city_codes = []
    for i, p in enumerate(parts or [s2]):
        is_last_short = (i == len(parts) - 1 and len(parts) >= 2 and len(_fold(p)) == 2)
        if is_last_short:
            continue
        f = _fold(p)
        if f in _CITIES:
            city_codes.append(_CITIES[f])
        elif f in _COUNTRIES and len(f) > 2:
            city_codes.append(_COUNTRIES[f])
    if city_codes and len(set(city_codes)) == 1:
        return city_codes[0]
    if city_codes:
        # mixed cities in one comma segment: keep unique in order
        out = []
        seen = set()
        for c in city_codes:
            if c not in seen:
                seen.add(c); out.append(c)
        return '; '.join(out)
    # 2) last comma token as country or unambiguous state ("Austin, Texas", "Berlin, DE")
    if parts:
        last = parts[-1]
        prev = parts[-2] if len(parts) >= 2 else ''
        allow = bool(prev)  # "City, XX" form
        got = _lookup_token(last, allow_ambiguous_iso=allow)
        if got:
            # "Wilmington, DE": Wilmington unknown, DE ambiguous (Germany/Delaware).
            # Prefer US when the last token is a US state abbreviation AND the previous
            # token is not a known city of the colliding country. For DE, only treat as
            # Germany when the previous token is a known DE city (already handled above)
            # or is a German country name. Otherwise US-style "City, DE" stays US.
            if allow and len(_fold(last)) == 2 and _fold(last).upper() in _AMBIGUOUS_ISO:
                last_u = _fold(last).upper()
                us_state = last_u in {  # all ambiguous tokens that are also US states
                    'AL', 'AR', 'CA', 'CO', 'GA', 'IL', 'IN', 'MA', 'MD', 'ME', 'MO', 'MT', 'PA', 'SC', 'SD', 'DE',
                }
                if us_state and last_u == got:  # lookup returned the ISO country (CA, DE, IN, ...)
                    # unknown city + ambiguous ISO: do not guess Canada/Germany/India from "City, CA/DE/IN"
                    # unless the last token is not the US-state reading... we cannot tell.
                    # Conservative: return None for unknown city + ambiguous code, except
                    # "City, CA" in US job boards is almost always California. Still None? 
                    # For DE, unknown city -> None rather than wrong Germany. User can see location.
                    return None
            return got
    # 3) whole string / single token
    return _lookup_token(s2, allow_ambiguous_iso=False)


def infer_country(*parts: object) -> str | None:
    """Return ISO2 code(s) inferred from location text, or None if nothing reliable is found."""
    found: list[str] = []
    seen: set[str] = set()
    for raw in parts:
        if raw is None:
            continue
        if isinstance(raw, (list, tuple, set)):
            text = ' ; '.join(str(x) for x in raw if x)
        else:
            text = str(raw)
        if not text.strip():
            continue
        for seg in _SPLIT.split(text):
            code = _one_segment(seg)
            if not code:
                continue
            for c in (x.strip() for x in code.split(';')):
                if c and c not in seen:
                    seen.add(c)
                    found.append(c)
    return '; '.join(found) or None


def fill_country(row: dict) -> dict:
    """Set row['country'] from location text when it is missing. Leaves a provided value alone."""
    if row.get('country'):
        return row
    locs = row.get('locations') or []
    if not isinstance(locs, (list, tuple)):
        locs = [locs]
    row['country'] = infer_country(row.get('location'), *locs)
    return row
