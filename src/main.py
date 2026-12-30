from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from apify import Actor

from . import failsafe
from .country import fill_country, infer_country
from .ats import ATS_NAMES, PROBE_NAMES, AtsClient, detect_in_text

UA = 'Mozilla/5.0 (compatible; ats-career-jobs/1.0; +https://apify.com)'
CAREER_PATHS = ['/careers', '/jobs', '/karriere', '/career', '/en/careers', '/de/karriere', '/company/careers', '/about/careers']
GENERIC_HOST_PARTS = {'www', 'careers', 'career', 'jobs', 'karriere', 'join', 'about', 'de', 'en', 'com', 'co', 'io',
                      'ai', 'net', 'org', 'eu', 'app', 'gmbh', 'uk', 'at', 'ch', 'nl', 'fr'}


def domain_stems(host: str) -> list[str]:
    parts = [p for p in host.lower().split('.') if p]
    cands = [p for p in parts[:-1] if p not in GENERIC_HOST_PARTS]
    out: list[str] = []
    for c in cands[:1]:
        for v in (c, c.replace('-', ''), c + 'gmbh', c + '-gmbh'):
            if v not in out:
                out.append(v)
    return out


async def resolve(entry: str, client: httpx.AsyncClient, ats: AtsClient, guess: bool) -> tuple[list[tuple[str, str]], str]:
    e = entry.strip()
    m = re.fullmatch(r'([a-zA-Z]+)\s*:\s*([A-Za-z0-9._%/-]+)', e)
    if m and m.group(1).lower() in ATS_NAMES:
        return [(m.group(1).lower(), m.group(2))], 'explicit'
    found = detect_in_text(e)
    if found:
        return found[:1], 'url'
    if re.fullmatch(r'[A-Za-z0-9_-]+', e):  # bare company slug
        hits = await probe_all([e, e.lower()], ats)
        return hits, 'slug-guess'
    url = e if re.match(r'https?://', e, re.I) else 'https://' + e
    host = urlparse(url).netloc
    pages = [url] + [f'{urlparse(url).scheme}://{host}{p}' for p in CAREER_PATHS]
    for i, p in enumerate(pages):
        try:
            r = await client.get(p, follow_redirects=True, timeout=20)
        except Exception:
            continue
        if r.status_code >= 400:
            continue
        found = detect_in_text(str(r.url)) or detect_in_text(r.text[:20_000_000])
        if found:
            # prefer the most frequently referenced board on the page
            return found[:1], 'website' if i == 0 else f'website{p[len(url.rstrip("/")):] or ""}'
    if guess:
        hits = await probe_all(domain_stems(host), ats)
        if hits:
            # a domain guess can match unrelated boards on several ATS; keep only the best (first) one
            return hits[:1], 'slug-guess'
    return [], 'not-found'


async def probe_all(slugs: list[str], ats: AtsClient) -> list[tuple[str, str]]:
    cands = [(a, s) for s in dict.fromkeys(slugs) for a in PROBE_NAMES]
    res = await asyncio.gather(*(ats.exists(a, s) for a, s in cands))
    hits = [c for c, ok in zip(cands, res) if ok]
    seen, out = set(), []
    for a, s in hits:  # one board per ATS
        if a not in seen:
            seen.add(a); out.append((a, s))
    return out


def matches(item: dict[str, Any], inp: dict[str, Any], cutoff: datetime | None) -> bool:
    title = (item.get('title') or '').lower()
    hay = title + ' ' + ((item.get('description') or '').lower() if inp.get('searchInDescription') else '')
    kws = [k.lower().strip() for k in inp.get('keywords') or [] if k.strip()]
    if kws and not any(k in hay for k in kws):
        return False
    ex = [k.lower().strip() for k in inp.get('excludeKeywords') or [] if k.strip()]
    if ex and any(k in title for k in ex):
        return False
    locs = [l.lower().strip() for l in inp.get('locations') or [] if l.strip()]
    if locs:
        lhay = ' | '.join([item.get('location') or '', *(item.get('locations') or []), item.get('country') or '']).lower()
        country_text = item.get('country') or ''
        country_codes = {c.strip().lower() for c in country_text.split(';')}
        country_codes.update(c.strip().lower() for c in (infer_country(country_text) or '').split(';'))
        location_match = any(l in country_codes if len(l) == 2 and l.isalpha() else l in lhay for l in locs)
        if not location_match and not (inp.get('includeRemoteForLocations') and item.get('workplaceType') == 'remote'):
            return False
    if inp.get('remoteOnly') and item.get('workplaceType') != 'remote':
        return False
    if cutoff and item.get('postedAt'):
        try:
            if datetime.fromisoformat(item['postedAt']) < cutoff:
                return False
        except ValueError:
            pass
    return True


def status_row(error: str) -> dict[str, Any]:
    """Explanatory row that satisfies the dataset schema (company/title/ats/jobId are required)."""
    return {'company': '(run status)', 'title': f'Run stopped early: {error}'[:300], 'ats': 'none', 'jobId': 'status',
            'rowType': 'status', 'url': None, 'scrapedAt': datetime.now(timezone.utc).isoformat()}


async def confirmed_dataset_count(expected: int) -> int | None:
    """Dataset metadata is eventually consistent on the platform. Poll reads only;
    never replay a write while waiting for the count to catch up."""
    count = None
    for delay in (0, 0.25, 0.5, 1, 2, 4):
        if delay:
            await asyncio.sleep(delay)
        count = await failsafe.dataset_count()
        if count is not None and count >= expected:
            return count
    return count


async def main() -> None:
    async with Actor, failsafe.guard(status_row):
        inp: dict[str, Any] = await Actor.get_input() or {}
        companies = [c for c in (inp.get('companies') or []) if isinstance(c, str) and c.strip()]
        if not companies:
            note = 'Input "companies" is empty. Add career page URLs, websites or e.g. "personio:ottonova".'
            await Actor.push_data(status_row(note))
            await Actor.set_status_message(f'Nothing scraped: {note}', is_terminal=True)
            return
        days = inp.get('postedWithinDays') or 0
        cutoff = datetime.now(timezone.utc) - timedelta(days=days) if days else None
        max_total = inp.get('maxResults') or 0
        state_key = (inp.get('onlyNewSinceLastRunKey') or '').strip()
        state_store = await Actor.open_key_value_store(name='ats-career-jobs-state') if state_key else None
        seen_before: set[str] = set((await state_store.get_value(state_key)) or []) if state_store else set()
        seen_now: set[str] = set()

        limits = httpx.Limits(max_connections=20)
        async with httpx.AsyncClient(headers={'User-Agent': UA, 'Accept-Language': 'en,de;q=0.8'}, timeout=30,
                                     limits=limits, follow_redirects=True) as client:
            # A per-company cap applies to matching results, not the first raw postings.
            max_company = inp.get('maxJobsPerCompany') or 0
            ats = AtsClient(client, inp.get('includeDescription', True), inp.get('descriptionFormat', 'text'),
                            inp.get('personioLanguage') or None, 0,
                            include_office_locations=inp.get('includeOfficeLocations', True))
            sem = asyncio.Semaphore(inp.get('maxConcurrency') or 5)
            summary: list[dict[str, Any]] = []
            pushed = 0
            lock = asyncio.Lock()
            stop = asyncio.Event()

            async def handle(entry: str) -> None:
                nonlocal pushed
                async with sem:
                    if stop.is_set():
                        return
                    rec: dict[str, Any] = {'input': entry, 'boards': [], 'jobsFound': 0, 'jobsOutput': 0, 'error': None}
                    try:
                        boards, via = await resolve(entry, client, ats, inp.get('guessFromDomain', True))
                        rec['detectedVia'] = via
                        if not boards:
                            rec['error'] = 'No supported ATS job board found'
                            Actor.log.warning(f'{entry}: no supported ATS job board found')
                        for a, s in boards:
                            rec['boards'].append(f'{a}:{s}')
                            batch = []
                            batch_keys = set()
                            limit = min(x for x in (max_company - rec['jobsOutput'] if max_company else None,
                                                    max_total if max_total else None) if x is not None) if (max_company or max_total) else None
                            if limit == 0:
                                break
                            async for item in ats.fetch(a, s):
                                if stop.is_set():
                                    break
                                rec['jobsFound'] += 1
                                key = f"{a}:{s}:{item['jobId']}"
                                if key in seen_before or key in seen_now or key in batch_keys:
                                    continue
                                fill_country(item)
                                if not matches(item, inp, cutoff):
                                    continue
                                item = {**item, 'sourceInput': entry, 'detectedVia': via,
                                        'scrapedAt': datetime.now(timezone.utc).isoformat()}
                                batch.append((key, item))
                                batch_keys.add(key)
                                if limit is not None and len(batch) >= limit:
                                    break
                            async with lock:
                                # Recheck shared delivery state inside the lock. A repeated
                                # board input or duplicate upstream ID must not be exported twice.
                                selected = {}
                                remaining = max_total - pushed if max_total else len(batch)
                                company_remaining = max_company - rec['jobsOutput'] if max_company else len(batch)
                                for key, item in batch:
                                    if key not in seen_now and key not in selected:
                                        if len(selected) >= min(remaining, company_remaining):
                                            break
                                        selected[key] = item
                                if not selected or stop.is_set():
                                    continue
                                # A cost limit can truncate a dataset push. Advance state only
                                # for an observed, complete save; on ambiguous delivery stop.
                                before = await failsafe.dataset_count()
                                if before is None:
                                    stop.set()
                                    raise RuntimeError('Cannot confirm dataset count before delivery')
                                try:
                                    await Actor.push_data(list(selected.values()))
                                    after = await confirmed_dataset_count(before + len(selected))
                                except Exception:
                                    stop.set()
                                    raise
                                if after is None or after - before != len(selected):
                                    stop.set()
                                    rec['unconfirmedOutput'] = len(selected)
                                    raise RuntimeError('Delivery count mismatch; monitor state not advanced for this batch. Inspect dataset before retrying.')
                                seen_now.update(selected)
                                pushed += len(selected)
                                rec['jobsOutput'] += len(selected)
                                if max_total and pushed >= max_total:
                                    stop.set()
                            Actor.log.info(f'{entry} -> {a}:{s}: {rec["jobsFound"]} jobs, {rec["jobsOutput"]} output')
                    except Exception as ex:  # keep going with other companies
                        rec['error'] = failsafe.redact(f'{type(ex).__name__}: {ex}')[:300]
                        Actor.log.warning(f'{entry}: {rec["error"]}')
                    summary.append(rec)

            await asyncio.gather(*(handle(c) for c in dict.fromkeys(companies)))

        if state_store is not None:
            await state_store.set_value(state_key, sorted(seen_before | seen_now))
        await Actor.set_value('SUMMARY', {'totalOutput': pushed, 'companies': summary,
                                          'deliveryState': 'incomplete' if any(r['error'] for r in summary) else 'complete'})
        Actor.log.info(f'Done. {pushed} jobs saved from {len(companies)} inputs.')
        failed = [s for s in summary if s['error']]
        if failed:
            Actor.log.info(f'{len(failed)} input(s) without results: ' + ', '.join(s["input"] for s in failed)[:1000])
        status = f'Saved {pushed} jobs from {len(companies)} companies.'
        if failed:
            status += f' {len(failed)} input(s) had no job board or no results (see SUMMARY): ' + ', '.join(s["input"] for s in failed)[:300]
        await Actor.set_status_message(status, is_terminal=True)
