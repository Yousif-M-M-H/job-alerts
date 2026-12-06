"""Adzuna job search API: US jobs from many companies, found by keyword searches.

Config: {"board": "<country code, e.g. us>", "queries": ["new grad software engineer", ...], "maxDaysOld": 1,
"whatExclude": "clearance polygraph"}. whatExclude drops jobs with those words anywhere in the posting, so they
don't take any of the 50 result slots per query.
Credentials come from the ADZUNA_APP_ID and ADZUNA_APP_KEY environment variables (GitHub secrets).
Each query is one request (newest 50 jobs), so requests per run = number of queries; keep the
company's checkEveryMinutes high enough for the account's request limits (shown in the Adzuna account).

Like the new-grad lists, one "company" covers many employers, so the title carries the real one:
"Garmin: Software Engineer I". Adzuna returns only a snippet of the description.

The repo's logs are public: request errors are rebuilt here without the URL, which holds the app key.
"""
import logging
import os
from dataclasses import replace
from typing import Any

import requests

from ..models import Company, Job
from .base import AdapterError, RateLimitedError
from .feed import FeedAdapter
from .http import TIMEOUT_SECONDS, TOO_MANY_REQUESTS

SEARCH_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/1"
RESULTS_PER_PAGE = 50
DEFAULT_MAX_DAYS_OLD = 3
logger = logging.getLogger(__name__)
SNIPPET_NOTE = "Source: a job search engine. This is only the start of the job description."


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _company_name(row: dict[str, Any]) -> str:
    company = row.get("company")
    return _text(company.get("display_name")) if isinstance(company, dict) else ""


def _location(row: dict[str, Any]) -> str:
    """'Austin, Travis County, Texas, US' from the area list (country first), so the US check sees the
    state and country; the display name alone ('Austin, Travis County') can lack both."""
    location = row.get("location")
    if not isinstance(location, dict):
        return ""
    area = [part for part in location.get("area") or () if isinstance(part, str) and part.strip()]
    return ", ".join(reversed(area)) if area else _text(location.get("display_name"))


def _is_usable(row: Any) -> bool:
    """A search engine returns odd rows now and then; skip them rather than fail the whole search."""
    return (
        isinstance(row, dict)
        and bool(_text(str(row.get("id") or "")))
        and bool(_text(row.get("title")))
        and bool(_company_name(row))
        and bool(_text(row.get("redirect_url")))
    )


def _credentials() -> tuple[str, str]:
    app_id, app_key = os.environ.get("ADZUNA_APP_ID", ""), os.environ.get("ADZUNA_APP_KEY", "")
    if not app_id or not app_key:
        raise AdapterError("ADZUNA_APP_ID and ADZUNA_APP_KEY must be set")
    return app_id, app_key


class AdzunaAdapter(FeedAdapter):
    def __init__(self, company_id: str, country: str, queries: tuple[str, ...], max_days_old: int,
                 what_exclude: str = "") -> None:
        super().__init__(company_id, country)
        self._queries = queries
        self._max_days_old = max_days_old
        self._what_exclude = what_exclude

    @classmethod
    def from_company(cls, company: Company) -> "AdzunaAdapter":
        config = company.ats_config
        queries = config.get("queries")
        if not config.get("board") or not isinstance(queries, list) or not all(isinstance(q, str) and q for q in queries):
            raise AdapterError(f"company '{company.id}': atsConfig needs board and a list of queries")
        return cls(company.id, config["board"], tuple(queries), int(config.get("maxDaysOld", DEFAULT_MAX_DAYS_OLD)),
                   str(config.get("whatExclude", "")))

    def _search(self, query: str, app_id: str, app_key: str) -> list[Any]:
        params = {
            "app_id": app_id, "app_key": app_key, "what": query, "sort_by": "date",
            "max_days_old": self._max_days_old, "results_per_page": RESULTS_PER_PAGE,
            "content-type": "application/json",
            **({"what_exclude": self._what_exclude} if self._what_exclude else {}),
        }
        try:
            response = self._session.request("GET", SEARCH_URL.format(country=self._board), params=params,
                                             timeout=TIMEOUT_SECONDS)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as error:
            status = error.response.status_code if error.response is not None else None
            if status == TOO_MANY_REQUESTS:
                raise RateLimitedError(f"Adzuna search '{query}' was rate limited (429)") from None
            reason = f"HTTP {status}" if status else type(error).__name__
            raise AdapterError(f"Adzuna search '{query}' failed: {reason}") from None
        except ValueError:
            raise AdapterError(f"Adzuna search '{query}' did not return JSON") from None
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            raise AdapterError(f"Adzuna search '{query}' returned no results list")
        return results

    def _fetch_jobs(self) -> tuple[Job, ...]:
        app_id, app_key = _credentials()
        jobs: dict[str, Job] = {}
        for query in self._queries:
            rows = [row for row in self._search(query, app_id, app_key) if _is_usable(row)]
            fresh = {str(row["id"]): row for row in rows if str(row["id"]) not in jobs}
            jobs = {**jobs, **{job_id: self._parse(row) for job_id, row in fresh.items()}}
            # Shows which queries only repeat earlier ones, so they can be dropped to save calls.
            logger.info("query '%s': %d rows, %d not in earlier queries", query, len(rows), len(fresh))
        return tuple(jobs.values())

    def _parse(self, row: dict[str, Any]) -> Job:
        employer = _company_name(row)
        description = f"Company: {employer}\n{SNIPPET_NOTE}\n{_text(row.get('description'))}"
        job = self._job(row["id"], f"{employer}: {_text(row['title'])}", (_location(row),),
                        _text(row["redirect_url"]), description)
        return replace(job, posted_on=_text(row.get("created"))[:10], employer=employer)
