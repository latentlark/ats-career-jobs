"""Fetchers for public job-board APIs/feeds of common applicant tracking systems (ATS).

All endpoints used here are the official, unauthenticated job-board feeds that the ATS
vendors provide so that companies can publish their open positions on websites and job boards.
Only job-posting data is returned; recruiter contacts / mailboxes are deliberately dropped.
"""
from __future__ import annotations

import asyncio
import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator

import httpx

ATS_NAMES = ['personio', 'recruitee', 'greenhouse', 'lever', 'ashby', 'workable', 'smartrecruiters', 'workday']
# ATSs whose board slug can be guessed from a company name (Workday needs tenant + data center + site from a URL).
PROBE_NAMES = [a for a in ATS_NAMES if a != 'workday']

# Patterns to detect an ATS board from any URL / HTML snippet.
DETECT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ('personio', re.compile(r'([a-z0-9][a-z0-9-]*)\.jobs\.personio\.(?:de|com)', re.I)),
    ('recruitee', re.compile(r'([a-z0-9][a-z0-9-]*)\.recruitee\.com', re.I)),
    ('greenhouse', re.compile(r'boards-api(?:\.eu)?\.greenhouse\.io/v1/boards/([A-Za-z0-9_-]+)', re.I)),
    ('greenhouse', re.compile(r'(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([A-Za-z0-9_-]+)', re.I)),
    ('lever', re.compile(r'jobs\.(?:eu\.)?lever\.co/([A-Za-z0-9._-]+)', re.I)),
    ('lever', re.compile(r'api\.(?:eu\.)?lever\.co/v0/postings/([A-Za-z0-9._-]+)', re.I)),
    ('ashby', re.compile(r'api\.ashbyhq\.com/posting-api/job-board/([A-Za-z0-9._%-]+)', re.I)),
    ('ashby', re.compile(r'jobs\.ashbyhq\.com/([A-Za-z0-9._%-]+)', re.I)),
    ('workable', re.compile(r'apply\.workable\.com/(?!api\b|j/)([A-Za-z0-9_-]+)', re.I)),
    ('workable', re.compile(r'apply\.workable\.com/api/v\d/widget/accounts/([A-Za-z0-9_-]+)', re.I)),
    ('smartrecruiters', re.compile(r'(?:careers|jobs)\.smartrecruiters\.com/([A-Za-z0-9_-]+)', re.I)),
    ('smartrecruiters', re.compile(r'api\.smartrecruiters\.com/v1/companies/([A-Za-z0-9_-]+)', re.I)),
]
# Workday: https://{tenant}.wd{N}.myworkdayjobs.com/[en-US/]{site}/...  or  https://wd{N}.myworkdaysite.com/[en-US/]recruiting/{tenant}/{site}
WD_JOBS_RE = re.compile(r'([a-z0-9][a-z0-9-]*)\.(wd\d+(?:-impl)?)\.myworkdayjobs\.com(?:/wday/cxs/[a-z0-9_-]+)?(?:/[a-z]{2}-[A-Z]{2})?(?:/([A-Za-z0-9_-]+))?', re.I)
WD_SITE_RE = re.compile(r'(wd\d+)\.myworkdaysite\.com(?:/wday/cxs|(?:/[a-z]{2}-[A-Z]{2})?/recruiting)/([a-z0-9_-]+)/([A-Za-z0-9_-]+)', re.I)
WD_BAD_SITES = {'wday', 'job', 'jobs', 'login', 'refreshfacet', 'talentcommunity', 'introduceyourself', 'apply', 'details'}
BAD_SLUGS = {'embed', 'api', 'www', 'jobs', 'careers', 'static', 'assets', 'cdn', 'j', 'v1', 'js', 'oauth', 'login', 'app'}

TAG_RE = re.compile(r'<[^>]+>')
WS_RE = re.compile(r'[ \t\r\f\v]+')
NL_RE = re.compile(r'\n\s*\n+')


def pretty_slug(slug: str) -> str:
    return ' '.join(w.capitalize() for w in re.split(r'[-_]+', slug) if w) or slug


def html_to_text(s: str | None) -> str | None:
    if not s:
        return None
    s = re.sub(r'(?i)<br\s*/?>|</p>|</li>|</h\d>|</div>', '\n', s)
    s = re.sub(r'(?i)<li[^>]*>', '\n- ', s)
    s = html.unescape(TAG_RE.sub('', s))
    s = WS_RE.sub(' ', s)
    s = NL_RE.sub('\n\n', s)
    return '\n'.join(line.strip() for line in s.strip().split('\n'))


def iso(v: Any) -> str | None:
    if v in (None, ''):
        return None
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, tz=timezone.utc).isoformat()
        s = str(v).strip().replace(' UTC', '+00:00')
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', s):
            return s + 'T00:00:00+00:00'
        dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except Exception:
        return str(v)


def detect_workday(text: str) -> list[str]:
    """Return Workday board slugs: 'tenant.wdN/site' (or 'tenant.wdN' when the site is unknown) and
    'wdN.myworkdaysite.com/tenant/site' for the myworkdaysite.com variant."""
    out: list[str] = []
    for m in WD_SITE_RE.finditer(text):
        out.append(f'{m.group(1).lower()}.myworkdaysite.com/{m.group(2)}/{m.group(3)}')
    for m in WD_JOBS_RE.finditer(text):
        tenant, dc, site = m.group(1).lower(), m.group(2).lower(), m.group(3)
        if site and (site.lower() in WD_BAD_SITES or re.fullmatch(r'[a-z]{2}-[A-Z]{2}', site)):
            site = None
        out.append(f'{tenant}.{dc}/{site}' if site else f'{tenant}.{dc}')
    # prefer entries with a site; drop bare tenant entries if the same tenant has a site
    with_site = {o.split('/')[0].lower() for o in out if '/' in o}
    res: list[str] = []
    for o in out:
        if '/' not in o and o.lower() in with_site:
            continue
        if o.lower() not in {r.lower() for r in res}:
            res.append(o)
    res.sort(key=lambda o: '/' not in o)
    return res


def detect_in_text(text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for ats, pat in DETECT_PATTERNS:
        for m in pat.finditer(text):
            slug = m.group(1).strip('.').rstrip('/')
            if slug.lower() in BAD_SLUGS or len(slug) < 2:
                continue
            if (ats, slug.lower()) not in {(a, s.lower()) for a, s in found}:
                found.append((ats, slug))
    for wd in detect_workday(text):
        found.append(('workday', wd))
    return found


WD_REL_RE = re.compile(r'(\d+)\+?\s+days?\s+ago', re.I)


def workday_relative_date(posted_on: str | None, now: datetime | None = None) -> str | None:
    """'Posted Today' / 'Posted Yesterday' / 'Posted 3 Days Ago' -> ISO date. '30+ Days Ago' -> None (unknown)."""
    if not posted_on:
        return None
    now = now or datetime.now(timezone.utc)
    p = posted_on.lower()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if 'today' in p:
        return day.isoformat()
    if 'yesterday' in p:
        return (day - timedelta(days=1)).isoformat()
    m = WD_REL_RE.search(p)
    if m and '+' not in p:
        return (day - timedelta(days=int(m.group(1)))).isoformat()
    return None


def parse_workday_slug(slug: str) -> tuple[str, str, str | None]:
    """-> (host, tenant, site or None)"""
    parts = slug.strip('/').split('/')
    if '.myworkdaysite.com' in parts[0].lower():
        if len(parts) < 3:
            raise LookupError(f'workday board "{slug}": expected wdN.myworkdaysite.com/tenant/site')
        return parts[0].lower(), parts[1], parts[2]
    host = parts[0].lower()
    if not host.endswith('.myworkdayjobs.com'):
        host += '.myworkdayjobs.com'
    tenant = host.split('.')[0]
    if not re.fullmatch(r'[a-z0-9-]+\.wd\d+(?:-impl)?\.myworkdayjobs\.com', host):
        raise LookupError(f'workday board "{slug}": expected e.g. "workday:nvidia.wd5/NVIDIAExternalCareerSite"')
    return host, tenant, (parts[1] if len(parts) > 1 and parts[1] else None)


def base_item(ats: str, slug: str) -> dict[str, Any]:
    return {'ats': ats, 'boardSlug': slug}


def workplace(remote: Any = None, hybrid: Any = None, onsite: Any = None, raw: str | None = None) -> str:
    r = (raw or '').lower()
    if 'remote' in r or remote is True or str(remote).lower() == 'true':
        return 'remote'
    if 'hybrid' in r or hybrid is True:
        return 'hybrid'
    if r in ('onsite', 'on-site', 'on_site', 'office', 'in-office', 'in office') or onsite is True:
        return 'onsite'
    return 'unknown'


class AtsClient:
    def __init__(self, client: httpx.AsyncClient, include_description: bool, description_format: str,
                 personio_language: str | None, max_jobs: int, detail_concurrency: int = 8, include_office_locations: bool = True) -> None:
        self.c = client
        self.desc = include_description
        self.fmt = description_format
        self.lang = personio_language
        self.max_jobs = max_jobs
        self.include_office_locations = include_office_locations
        self.sem = asyncio.Semaphore(detail_concurrency)

    def _description(self, html_value: str | None, plain: str | None = None) -> str | None:
        if not self.desc:
            return None
        if self.fmt == 'html':
            return html_value or plain
        return plain.strip() if plain else html_to_text(html_value)

    async def _get(self, url: str, **kw: Any) -> httpx.Response:
        for attempt in range(4):
            try:
                r = await self.c.get(url, **kw)
                if r.status_code in (429, 500, 502, 503, 504):
                    await asyncio.sleep(2 ** attempt)
                    continue
                return r
            except httpx.TransportError:
                if attempt == 3:
                    raise
                await asyncio.sleep(2 ** attempt)
        return r

    async def exists(self, ats: str, slug: str) -> bool:
        """Cheap check whether a board exists and has the expected shape (used for slug guessing)."""
        try:
            async for _ in self.fetch(ats, slug, probe=True):
                return True
        except Exception:
            return False
        return False

    async def fetch(self, ats: str, slug: str, probe: bool = False) -> AsyncIterator[dict[str, Any]]:
        fn = getattr(self, f'_{ats}')
        n = 0
        async for item in fn(slug, probe):
            yield item
            n += 1
            if probe or (self.max_jobs and n >= self.max_jobs):
                return

    # ---------------- Personio (XML feed) ----------------
    async def _personio(self, slug: str, probe: bool) -> AsyncIterator[dict[str, Any]]:
        r = None
        for tld in ('de', 'com'):
            params = {'language': self.lang} if self.lang else None
            r = await self._get(f'https://{slug}.jobs.personio.{tld}/xml', params=params)
            if r.status_code == 200 and b'<workzag-jobs' in r.content[:500]:
                break
        else:
            raise LookupError(f'personio board "{slug}" not found')
        root = ET.fromstring(r.content)
        for p in root.findall('position'):
            g = lambda t: (p.findtext(t) or '').strip() or None  # noqa: E731
            jid = g('id')
            offices = [g('office')] + [o.text.strip() for o in p.findall('additionalOffices/office') if o.text]
            offices = [o for o in offices if o]
            parts = []
            for jd in p.findall('jobDescriptions/jobDescription'):
                name = (jd.findtext('name') or '').strip()
                val = (jd.findtext('value') or '').strip()
                parts.append((f'<h3>{html.escape(name)}</h3>' if name else '') + val)
            desc_html = '\n'.join(parts) if parts else None
            sched = g('schedule')
            yield {
                **base_item('personio', slug),
                'company': re.sub(r"\s*-\s*\d+$", "", g('subcompany') or "") or slug,
                'jobId': jid,
                'title': g('name'),
                'department': g('department'),
                'team': g('recruitingCategory'),
                'location': offices[0] if offices else None,
                'locations': offices,
                'country': None,
                'workplaceType': workplace(raw=' '.join(offices)),
                'employmentType': ', '.join(x for x in [g('employmentType'), sched] if x) or None,
                'seniority': g('seniority'),
                'postedAt': iso(g('createdAt')),
                'url': f'https://{slug}.jobs.personio.{tld}/job/{jid}',
                'applyUrl': f'https://{slug}.jobs.personio.{tld}/job/{jid}#apply',
                'salary': None,
                'description': self._description(desc_html),
                'extra': {'occupation': g('occupation'), 'occupationCategory': g('occupationCategory'),
                          'yearsOfExperience': g('yearsOfExperience'), 'keywords': g('keywords')},
            }

    # ---------------- Recruitee ----------------
    async def _recruitee(self, slug: str, probe: bool) -> AsyncIterator[dict[str, Any]]:
        r = await self._get(f'https://{slug}.recruitee.com/api/offers/')
        if r.status_code != 200:
            raise LookupError(f'recruitee board "{slug}" not found ({r.status_code})')
        for o in r.json().get('offers', []):
            locs = [l.get('name') or l.get('city') for l in (o.get('locations') or []) if l]
            sal = o.get('salary') or {}
            has_sal = any(sal.get(k) for k in ('min', 'max'))
            desc_html = (o.get('description') or '') + (('\n' + o['requirements']) if o.get('requirements') else '')
            yield {
                **base_item('recruitee', slug),
                'company': o.get('company_name') or slug,
                'jobId': str(o.get('id')),
                'title': o.get('title'),
                'department': o.get('department'),
                'team': None,
                'location': o.get('location'),
                'locations': [l for l in locs if l] or ([o['location']] if o.get('location') else []),
                'country': o.get('country_code'),
                'workplaceType': workplace(o.get('remote'), o.get('hybrid'), o.get('on_site')),
                'employmentType': o.get('employment_type_code'),
                'seniority': o.get('experience_code'),
                'postedAt': iso(o.get('published_at') or o.get('created_at')),
                'url': o.get('careers_url'),
                'applyUrl': o.get('careers_apply_url'),
                'salary': {'min': sal.get('min'), 'max': sal.get('max'), 'currency': sal.get('currency'),
                           'interval': sal.get('period'), 'text': None} if has_sal else None,
                'description': self._description(desc_html or None),
                'extra': {'minHoursPerWeek': o.get('min_hours'), 'maxHoursPerWeek': o.get('max_hours'),
                          'educationCode': o.get('education_code'), 'tags': o.get('tags')},
            }

    # ---------------- Greenhouse ----------------
    async def _greenhouse(self, slug: str, probe: bool) -> AsyncIterator[dict[str, Any]]:
        data = None
        for host in ('boards-api.greenhouse.io', 'boards-api.eu.greenhouse.io'):
            r = await self._get(f'https://{host}/v1/boards/{slug}/jobs', params={'content': 'true'} if (self.desc or self.include_office_locations) and not probe else None)
            if r.status_code == 200:
                data = r.json(); break
        if data is None:
            raise LookupError(f'greenhouse board "{slug}" not found')
        company = slug
        if not probe:
            rb = await self._get(f'https://{host}/v1/boards/{slug}')
            if rb.status_code == 200:
                company = rb.json().get('name') or slug
        for j in data.get('jobs', []):
            loc = (j.get('location') or {}).get('name')
            offices = [o.get('name') for o in j.get('offices') or [] if o.get('name')]
            yield {
                **base_item('greenhouse', slug),
                'company': j.get('company_name') or company,
                'jobId': str(j.get('id')),
                'title': j.get('title'),
                'department': ', '.join(d['name'] for d in j.get('departments') or [] if d.get('name')) or None,
                'team': None,
                'location': loc,
                'locations': list(dict.fromkeys(([loc] if loc else []) + offices)),
                'country': None,
                'workplaceType': workplace(raw=loc),
                'employmentType': None,
                'seniority': None,
                'postedAt': iso(j.get('first_published') or j.get('updated_at')),
                'url': j.get('absolute_url'),
                'applyUrl': j.get('absolute_url'),
                'salary': None,
                'description': self._description(html.unescape(j['content']) if j.get('content') else None),
                'extra': {'updatedAt': iso(j.get('updated_at')), 'requisitionId': j.get('requisition_id'),
                          'offices': offices},
            }

    # ---------------- Lever ----------------
    async def _lever(self, slug: str, probe: bool) -> AsyncIterator[dict[str, Any]]:
        data = None
        for host in ('api.lever.co', 'api.eu.lever.co'):
            r = await self._get(f'https://{host}/v0/postings/{slug}', params={'mode': 'json'})
            if r.status_code == 200 and isinstance(r.json(), list) and (r.json() or host == 'api.eu.lever.co'):
                data = r.json(); break
        if data is None:
            raise LookupError(f'lever board "{slug}" not found')
        for j in data:
            cat = j.get('categories') or {}
            sr = j.get('salaryRange') or None
            desc_html = (j.get('description') or '') + ''.join(
                f"<h3>{html.escape(l.get('text') or '')}</h3><ul>{l.get('content') or ''}</ul>" for l in j.get('lists') or []
            ) + (j.get('additional') or '')
            yield {
                **base_item('lever', slug),
                'company': pretty_slug(slug),
                'jobId': j.get('id'),
                'title': j.get('text'),
                'department': cat.get('department'),
                'team': cat.get('team'),
                'location': cat.get('location'),
                'locations': cat.get('allLocations') or ([cat['location']] if cat.get('location') else []),
                'country': j.get('country'),
                'workplaceType': workplace(raw=j.get('workplaceType') or cat.get('location')),
                'employmentType': cat.get('commitment'),
                'seniority': None,
                'postedAt': iso(j.get('createdAt')),
                'url': j.get('hostedUrl'),
                'applyUrl': j.get('applyUrl'),
                'salary': {'min': sr.get('min'), 'max': sr.get('max'), 'currency': sr.get('currency'),
                           'interval': sr.get('interval'), 'text': j.get('salaryDescriptionPlain')} if sr else None,
                'description': self._description(desc_html or None),
                'extra': {},
            }

    # ---------------- Ashby ----------------
    async def _ashby(self, slug: str, probe: bool) -> AsyncIterator[dict[str, Any]]:
        r = await self._get(f'https://api.ashbyhq.com/posting-api/job-board/{slug}', params={'includeCompensation': 'true'})
        if r.status_code != 200:
            raise LookupError(f'ashby board "{slug}" not found ({r.status_code})')
        for j in r.json().get('jobs', []):
            if j.get('isListed') is False:
                continue
            comp = j.get('compensation') or {}
            sal = None
            for c in comp.get('summaryComponents') or []:
                if c.get('compensationType') == 'Salary':
                    sal = {'min': c.get('minValue'), 'max': c.get('maxValue'), 'currency': c.get('currencyCode'),
                           'interval': c.get('interval'), 'text': comp.get('compensationTierSummary')}
                    break
            if not sal and comp.get('compensationTierSummary'):
                sal = {'min': None, 'max': None, 'currency': None, 'interval': None, 'text': comp['compensationTierSummary']}
            addr = ((j.get('address') or {}).get('postalAddress') or {})
            locs = [j.get('location')] + [s.get('location') for s in j.get('secondaryLocations') or []]
            yield {
                **base_item('ashby', slug),
                'company': pretty_slug(slug),
                'jobId': j.get('id'),
                'title': j.get('title'),
                'department': j.get('department'),
                'team': j.get('team'),
                'location': j.get('location'),
                'locations': [l for l in locs if l],
                'country': addr.get('addressCountry'),
                'workplaceType': workplace(j.get('isRemote'), raw=j.get('workplaceType')),
                'employmentType': j.get('employmentType'),
                'seniority': None,
                'postedAt': iso(j.get('publishedAt')),
                'url': j.get('jobUrl'),
                'applyUrl': j.get('applyUrl'),
                'salary': sal,
                'description': self._description(j.get('descriptionHtml'), j.get('descriptionPlain') if self.fmt == 'text' else None),
                'extra': {},
            }

    # ---------------- Workable ----------------
    async def _workable(self, slug: str, probe: bool) -> AsyncIterator[dict[str, Any]]:
        r = await self._get(f'https://apply.workable.com/api/v1/widget/accounts/{slug}',
                            params={'details': 'true'} if self.desc and not probe else None)
        if r.status_code != 200:
            raise LookupError(f'workable board "{slug}" not found ({r.status_code})')
        d = r.json()
        for j in d.get('jobs', []):
            locs = [', '.join(x for x in [l.get('city'), l.get('region'), l.get('country')] if x)
                    for l in j.get('locations') or [] if not l.get('hidden')]
            primary = ', '.join(x for x in [j.get('city'), j.get('state'), j.get('country')] if x) or None
            cc = next((l.get('countryCode') for l in j.get('locations') or [] if l.get('countryCode')), None)
            yield {
                **base_item('workable', slug),
                'company': d.get('name') or slug,
                'jobId': j.get('shortcode'),
                'title': j.get('title'),
                'department': j.get('department') or None,
                'team': j.get('function') or None,
                'location': primary,
                'locations': [l for l in locs if l] or ([primary] if primary else []),
                'country': cc,
                'workplaceType': workplace(j.get('telecommuting')),
                'employmentType': j.get('employment_type') or None,
                'seniority': j.get('experience') or None,
                'postedAt': iso(j.get('published_on') or j.get('created_at')),
                'url': j.get('url') or j.get('shortlink'),
                'applyUrl': j.get('application_url'),
                'salary': None,
                'description': self._description(j.get('description')),
                'extra': {'industry': j.get('industry') or None, 'education': j.get('education') or None},
            }

    # ---------------- SmartRecruiters ----------------
    async def _smartrecruiters(self, slug: str, probe: bool) -> AsyncIterator[dict[str, Any]]:
        offset, total = 0, None
        base = f'https://api.smartrecruiters.com/v1/companies/{slug}/postings'
        while total is None or offset < total:
            r = await self._get(base, params={'limit': 100, 'offset': offset})
            if r.status_code != 200:
                raise LookupError(f'smartrecruiters company "{slug}" not found ({r.status_code})')
            d = r.json()
            total = d.get('totalFound', 0)
            content = d.get('content') or []
            if not content:
                if offset == 0 and probe:
                    raise LookupError('empty smartrecruiters board')
                break
            if self.max_jobs:
                content = content[: max(0, self.max_jobs - offset)]
            details: list[Any] = [None] * len(content)
            if self.desc and not probe:
                async def det(i: int, pid: str) -> None:
                    async with self.sem:
                        rr = await self._get(f'{base}/{pid}')
                        if rr.status_code == 200:
                            details[i] = rr.json()
                await asyncio.gather(*(det(i, j['id']) for i, j in enumerate(content)))
            for j, dj in zip(content, details):
                loc = j.get('location') or {}
                desc_html = None
                if dj:
                    secs = ((dj.get('jobAd') or {}).get('sections') or {})
                    desc_html = '\n'.join(
                        (f"<h3>{html.escape(s.get('title') or '')}</h3>" if s.get('title') else '') + (s.get('text') or '')
                        for k in ('companyDescription', 'jobDescription', 'qualifications', 'additionalInformation')
                        if (s := secs.get(k)) and s.get('text'))
                yield {
                    **base_item('smartrecruiters', slug),
                    'company': (j.get('company') or {}).get('name') or slug,
                    'jobId': j.get('id'),
                    'title': j.get('name'),
                    'department': (j.get('department') or {}).get('label'),
                    'team': (j.get('function') or {}).get('label'),
                    'location': loc.get('fullLocation'),
                    'locations': [loc['fullLocation']] if loc.get('fullLocation') else [],
                    'country': (loc.get('country') or '').upper() or None,
                    'workplaceType': workplace(loc.get('remote'), loc.get('hybrid')),
                    'employmentType': (j.get('typeOfEmployment') or {}).get('label'),
                    'seniority': (j.get('experienceLevel') or {}).get('label'),
                    'postedAt': iso(j.get('releasedDate')),
                    'url': f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}",
                    'applyUrl': (dj or {}).get('applyUrl') or f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}",
                    'salary': None,
                    'description': self._description(desc_html),
                    'extra': {'industry': (j.get('industry') or {}).get('label'), 'refNumber': j.get('refNumber')},
                }
            offset += 100
            if probe or (self.max_jobs and offset >= self.max_jobs):
                break

    # ---------------- Workday (public CXS JSON API used by every Workday career site) ----------------
    WD_PAGE = 20          # Workday's maximum page size
    WD_CAP = 2000         # Workday returns at most 2,000 results per search; we split by facets above that

    async def _wd_sites(self, host: str) -> list[str]:
        """Career sites a tenant publishes (from robots.txt sitemap / Allow lines). Disallowed sites are skipped."""
        r = await self._get(f'https://{host}/robots.txt')
        if r.status_code != 200:
            return []
        sites: list[str] = []
        for line in r.text.splitlines():
            m = re.match(r'\s*(?:Sitemap:\s*https?://[^/]+/([A-Za-z0-9_-]+)/siteMap\.xml|Allow:\s*/([A-Za-z0-9_-]+)/?\s*$)', line, re.I)
            if m:
                site = m.group(1) or m.group(2)
                if site and site.lower() not in WD_BAD_SITES and site not in sites:
                    sites.append(site)
        return sites

    async def _wd_post(self, url: str, applied: dict[str, list[str]], offset: int) -> dict[str, Any]:
        body = {'appliedFacets': applied, 'limit': self.WD_PAGE, 'offset': offset, 'searchText': ''}
        for attempt in range(4):
            try:
                r = await self.c.post(url, json=body, headers={'Accept': 'application/json'})
                if r.status_code in (429, 500, 502, 503, 504):
                    await asyncio.sleep(2 ** attempt); continue
                if r.status_code != 200:
                    raise LookupError(f'workday board not found ({r.status_code})')
                return r.json()
            except httpx.TransportError:
                if attempt == 3:
                    raise
                await asyncio.sleep(2 ** attempt)
        raise LookupError(f'workday API kept failing ({r.status_code})')

    @staticmethod
    def _wd_facet_groups(facets: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
        """Flatten Workday facets (some are nested under locationMainGroup) to (parameter, values)."""
        out = []
        for f in facets or []:
            vals = f.get('values') or []
            if vals and all('values' in v for v in vals):  # nested group
                for g in vals:
                    if g.get('facetParameter') and g.get('values'):
                        out.append((g['facetParameter'], g['values']))
            elif f.get('facetParameter') and vals and f.get('facetParameter') != 'distance':
                out.append((f['facetParameter'], vals))
        return out

    async def _wd_list(self, url: str, applied: dict[str, list[str]], seen: set[str], depth: int = 0,
                       first: dict[str, Any] | None = None) -> AsyncIterator[dict[str, Any]]:
        d = first or await self._wd_post(url, applied, 0)
        total = d.get('total') or 0
        if total >= self.WD_CAP and depth < 3 and not (self.max_jobs and self.max_jobs <= total):
            groups = [(p, v) for p, v in self._wd_facet_groups(d.get('facets')) if p not in applied]

            # best split: every value under the cap and the highest coverage; otherwise the most granular facet
            def score(g: tuple[str, list[dict[str, Any]]]) -> tuple[int, int, int]:
                counts = [v.get('count') or 0 for v in g[1]]
                return (int(max(counts) < self.WD_CAP), sum(counts), len(counts))
            if groups:
                param, values = max(groups, key=score)
                async def branch(v: dict[str, Any]) -> list[dict[str, Any]]:
                    return [j async for j in self._wd_list(url, {**applied, param: [v['id']]}, seen, depth + 1)]
                vals = [v for v in values if v.get('id') and v.get('count')]
                for i in range(0, len(vals), 4):  # 4 facet branches at a time (each pages 6-wide)
                    for lst in await asyncio.gather(*(branch(v) for v in vals[i:i + 4])):
                        for j in lst:
                            yield j
                    if self.max_jobs and len(seen) >= self.max_jobs:
                        return
                if max(v.get('count') or 0 for v in values) < self.WD_CAP:
                    return
                # some facet values still exceed the cap: also walk the unfiltered list (dedupe keeps it clean)
        end = min(total or 0, self.WD_CAP)
        if self.max_jobs:
            end = min(end, self.max_jobs)
        pages = [d]
        offsets = list(range(self.WD_PAGE, end, self.WD_PAGE))
        if offsets:
            psem = asyncio.Semaphore(6)

            async def page(o: int) -> dict[str, Any]:
                async with psem:
                    return await self._wd_post(url, applied, o)
            pages += await asyncio.gather(*(page(o) for o in offsets))
        for pg in pages:
            for j in pg.get('jobPostings') or []:
                key = j.get('externalPath')
                if key and key not in seen:
                    seen.add(key)
                    yield j

    async def _workday(self, slug: str, probe: bool) -> AsyncIterator[dict[str, Any]]:
        host, tenant, site = parse_workday_slug(slug)
        if not site:
            sites = await self._wd_sites(host)
            if not sites:
                raise LookupError(f'workday tenant "{host}": no public career site found; paste the full career-site URL')
            site = sites[0]
        api = f'https://{host}/wday/cxs/{tenant}/{site}'
        public = (f'https://{host}/{site}' if 'myworkdayjobs' in host else f'https://{host}/recruiting/{tenant}/{site}')
        first = await self._wd_post(f'{api}/jobs', {}, 0)
        if probe:
            if first.get('jobPostings'):
                yield {'jobId': 'probe'}
            return
        company = pretty_slug(tenant)
        board = f'{host.replace(".myworkdayjobs.com", "")}/{site}' if 'myworkdayjobs' in host else f'{host}/{tenant}/{site}'

        def build(j: dict[str, Any], info: dict[str, Any] | None, org: dict[str, Any] | None) -> dict[str, Any]:
            info = info or {}
            path = j.get('externalPath') or ''
            jid = info.get('jobReqId') or next(iter(j.get('bulletFields') or []), None) or path.rsplit('_', 1)[-1]
            loc = info.get('location') or (None if re.fullmatch(r'\d+ Locations', j.get('locationsText') or '') else j.get('locationsText'))
            locs = [x for x in [loc, *(info.get('additionalLocations') or [])] if x]
            cc = ((info.get('jobRequisitionLocation') or {}).get('country') or {}).get('alpha2Code')
            posted = iso(info['startDate']) if info.get('startDate') else workday_relative_date(info.get('postedOn') or j.get('postedOn'))
            url = info.get('externalUrl') or f'{public}{path}'
            return {
                **base_item('workday', board),
                'company': company,
                'jobId': jid,
                'title': info.get('title') or j.get('title'),
                'department': None,
                'team': None,
                'location': loc,
                'locations': locs,
                'country': cc,
                'workplaceType': workplace(raw=' '.join(filter(None, [info.get('remoteType'), *locs]))),
                'employmentType': info.get('timeType'),
                'seniority': None,
                'postedAt': posted,
                'url': url,
                'applyUrl': url.rstrip('/') + '/apply' if url else None,
                'salary': None,
                'description': self._description(info.get('jobDescription')),
                'extra': {'postedOnText': info.get('postedOn') or j.get('postedOn'), 'locationsText': j.get('locationsText'),
                          'hiringEntity': (org or {}).get('name') or None, 'remoteType': info.get('remoteType'),
                          'jobPostingId': info.get('jobPostingId'), 'tenant': tenant, 'site': site},
            }

        seen: set[str] = set()
        batch: list[dict[str, Any]] = []

        async def detail(j: dict[str, Any]) -> dict[str, Any]:
            async with self.sem:
                rr = await self._get(f"{api}{j['externalPath']}", headers={'Accept': 'application/json'})
            if rr.status_code == 200:
                dd = rr.json()
                return build(j, dd.get('jobPostingInfo'), dd.get('hiringOrganization'))
            return build(j, None, None)

        async def flush() -> list[dict[str, Any]]:
            if self.desc:
                return list(await asyncio.gather(*(detail(j) for j in batch)))
            return [build(j, None, None) for j in batch]

        async for j in self._wd_list(f'{api}/jobs', {}, seen, first=first):
            batch.append(j)
            if len(batch) >= 40:
                for it in await flush():
                    yield it
                batch = []
        if batch:
            for it in await flush():
                yield it
