from __future__ import annotations

import re
import time
import uuid

import requests
from bs4 import BeautifulSoup

from .models import Job


# JobSearch.az was rebuilt in December 2026: the old Nuxt front-end and its
# /api-az/vacancies-az endpoint were replaced by a Next.js app that talks to a
# REST API on a separate host. The old endpoint now returns 404, which silently
# reduced the bot to "Scraped 0 jobs" until this migration.
#
# The new API is cleaner: fixed 50-item pages, an explicit pagination block, and
# - crucially for auto-apply - the vacancy detail exposes how to apply
# (request_type + email / link / phone) instead of burying it in a popup.
#
# The only access control is an X-Guest-Token header. It is not validated against
# anything server-side: any UUID is accepted, so we mint a fresh one per session
# rather than reusing a real visitor's token.
API_BASE = "https://api.jobsearch.az/api"

# Vacancy ids restarted from a new sequence with this rewrite (current ids are
# ~2000, the retired ones were 85000-148000), so the existing seen-store stays
# valid: a new id cannot collide with an already-seen old one.

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
    ),
    "Accept": "application/json",
    "Origin": "https://jobsearch.az",
    "Referer": "https://jobsearch.az/",
}


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(HEADERS)
    session.headers["X-Guest-Token"] = str(uuid.uuid4())
    return session


def get_json(session: requests.Session, url: str, attempts: int = 4) -> dict:
    """GET JSON with retries. Datacenter IPs (e.g. GitHub Actions) sometimes hit
    transient rate-limits / 5xx, so back off and retry instead of letting a
    single bad response crash the whole run."""
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = session.get(url, timeout=30)
            if response.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {response.status_code}")
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))  # 2s, 4s, 6s backoff
    raise RuntimeError(f"Request failed after {attempts} attempts: {url} ({last_error})")


def unwrap(payload: dict) -> dict:
    """The API wraps every response in {success, message, data}."""
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


def fetch_all_jobs(session: requests.Session | None = None, max_pages: int = 300) -> list[Job]:
    """Return every vacancy on the site by walking the paginated list endpoint."""
    session = session or build_session()

    jobs: list[Job] = []
    seen_ids: set[str] = set()
    page: int | None = 1
    pages = 0

    while page and pages < max_pages:
        try:
            data = unwrap(get_json(session, f"{API_BASE}/vacancies?page={page}"))
        except RuntimeError as exc:
            # Give up on further pages but keep everything gathered so far, so a
            # transient failure deep in pagination does not abort the whole run.
            print(f"Warning: stopped paginating early: {exc}")
            break

        items = data.get("items") or []
        for item in items:
            job = job_from_item(item)
            if job.id in seen_ids:
                continue
            seen_ids.add(job.id)
            jobs.append(job)

        pages += 1
        if not items:
            break

        pagination = data.get("pagination") or {}
        page = pagination.get("next_page")

    return jobs


def job_from_item(item: dict) -> Job:
    slug = item.get("slug") or str(item.get("id", ""))

    company = ""
    company_data = item.get("company")
    if isinstance(company_data, dict):
        company = clean_text(company_data.get("title", ""))

    return Job(
        id=str(item.get("id") or slug),
        title=clean_text(item.get("title", "")),
        company=company,
        url=f"https://jobsearch.az/vacancies/{slug}",
        date_text=clean_text(str(item.get("start_date") or "")),
        salary=clean_text(str(item.get("salary") or "")),
    )


def enrich_job(job: Job, session: requests.Session | None = None) -> Job:
    """Fetch a vacancy's full text, deadline and application channel."""
    session = session or build_session()
    slug = job.url.rstrip("/").rsplit("/", 1)[-1]
    payload = unwrap(get_json(session, f"{API_BASE}/vacancies/{slug}"))

    data = payload.get("vacancy")
    if not isinstance(data, dict):
        # Listing pulled or renamed between the list and detail call.
        raise RuntimeError(f"No vacancy payload for {slug}")

    title = clean_text(data.get("title", "")) or job.title

    company = job.company
    company_data = data.get("company")
    if isinstance(company_data, dict) and company_data.get("title"):
        company = clean_text(company_data.get("title", ""))

    category = ""
    category_data = data.get("category")
    if isinstance(category_data, dict):
        category = clean_text(category_data.get("title", ""))
    elif isinstance(category_data, str):
        category = clean_text(category_data)

    description = html_to_text(data.get("description", ""))
    full_description = "\n".join(part for part in [category, description] if part)

    return Job(
        id=job.id,
        title=title,
        company=company,
        url=job.url,
        date_text=clean_text(str(data.get("start_date") or job.date_text)),
        deadline=clean_text(str(data.get("end_date") or "")),
        summary=category,
        description=full_description[:12000],
        salary=clean_text(str(data.get("salary") or job.salary)),
        apply_email=clean_text(str(data.get("email") or "")).lower(),
        apply_link=clean_text(str(data.get("link") or "")),
        apply_phone=clean_text(str(data.get("phone") or "")),
        request_type=clean_text(str(data.get("request_type") or "")),
    )


def html_to_text(html: str) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    return clean_text(soup.get_text(" ", strip=True))


def clean_text(text: str) -> str:
    if text in (None, "None"):
        return ""
    return re.sub(r"\s+", " ", text or "").strip()
