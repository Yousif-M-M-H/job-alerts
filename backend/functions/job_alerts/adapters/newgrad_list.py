"""Community-kept new-grad job lists on GitHub, read from their listings.json.

Config: {"board": "<owner>/<repo>"}, e.g. "SimplifyJobs/New-Grad-Positions" (~150 new US new-grad
postings a week across hundreds of companies, checked 2026-11-30). One "company" covers the whole list,
so the job title carries the real company: "Fiserv: Software Engineer I".

The list has no job descriptions: the scorer sees company, title, locations, category and degrees.
Rows without a category (vanshb03's list) are kept for the title filter.
Rows the list marks as not sponsoring or needing US citizenship are dropped here.
"""
import logging
import time
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..models import Job, JobSummary
from .base import AdapterError, RateLimitedError
from .feed import FeedAdapter, require
from .http import fetch_json_curl, fetch_json_value, redirect_location
from .posting_text import posting_text
from .workday import REQUEST_INTERVAL_SECONDS

LISTINGS_URL = "https://raw.githubusercontent.com/{board}/dev/.github/scripts/listings.json"
CATEGORIES = frozenset({"Software", "Software Engineering", "Hardware", "AI/ML/Data"})
NO_SPONSORSHIP = frozenset({"Does Not Offer Sponsorship", "U.S. Citizenship is Required"})
REQUIRED_KEYS = ("id", "company_name", "title", "url")
NO_DESCRIPTION_NOTE = (
    "Source: a community list of new-grad roles. There is no full job description; "
    "judge from the company, title, locations and degrees."
)
# A rate-limited posting this new waits for the next run, so it is not judged unread. Older ones go through
# on the list description, so a link that stays blocked cannot hold a job back for good.
RETRY_POSTED_WITHIN = timedelta(days=1)
logger = logging.getLogger(__name__)


def _is_wanted(row: Any) -> bool:
    return (
        isinstance(row, dict)
        and row.get("active") is True
        and row.get("is_visible", True) is True
        and (row.get("category") is None or row.get("category") in CATEGORIES)  # vanshb03 rows have none
        and row.get("sponsorship") not in NO_SPONSORSHIP
    )


def _posted_on(row: dict[str, Any]) -> str:
    timestamp = row.get("date_posted")
    if not isinstance(timestamp, (int, float)):
        return ""
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).date().isoformat()


def _is_fresh(posted_on: str) -> bool:
    if not posted_on:
        return False
    return datetime.now(timezone.utc).date() - date.fromisoformat(posted_on) <= RETRY_POSTED_WITHIN


def _description(row: dict[str, Any]) -> str:
    degrees = ", ".join(row.get("degrees") or []) or "not stated"
    return (
        f"Company: {row['company_name']}\n"
        f"Category: {row.get('category', '')}\n"
        f"Degrees: {degrees}\n"
        f"{NO_DESCRIPTION_NOTE}"
    )


class NewGradListAdapter(FeedAdapter):
    def _fetch_jobs(self) -> tuple[Job, ...]:
        rows = fetch_json_value(self._session, "GET", LISTINGS_URL.format(board=self._board))
        if not isinstance(rows, list):
            raise AdapterError(f"new-grad list '{self._board}' is not a JSON list")
        return tuple(self._parse(require(row, REQUIRED_KEYS, "New-grad list")) for row in rows if _is_wanted(row))

    def _parse(self, row: dict[str, Any]) -> Job:
        title = f"{row['company_name']}: {row['title']}"
        job = self._job(row["id"], title, tuple(row.get("locations") or ()), row["url"], _description(row))
        return replace(job, posted_on=_posted_on(row), employer=row["company_name"])

    def _fetch_workday(self, url: str) -> Any:
        """Same pacing as the Workday board adapter: Workday rate-limits quick requests."""
        last = getattr(self, "_last_workday_at", None)
        if last is not None:
            time.sleep(max(0.0, last + REQUEST_INTERVAL_SECONDS - time.monotonic()))
        try:
            return fetch_json_curl("GET", url)
        finally:
            self._last_workday_at = time.monotonic()

    def get_job(self, summary: JobSummary) -> Job:
        """Adds the real posting when its job system has an API, so the clearance/citizenship/
        sponsorship checks and the scorer can read it. A rate-limited fetch of a fresh posting raises, so it
        is retried next run; any other failed fetch never blocks the job."""
        job = super().get_job(summary)
        try:
            text = posting_text(job.url, lambda url: fetch_json_value(self._session, "GET", url), self._fetch_workday,
                                lambda url: redirect_location(self._session, url))
        except AdapterError as error:
            if isinstance(error, RateLimitedError) and _is_fresh(job.posted_on):
                raise
            logger.warning("%s: posting text for job %s not fetched: %s", self._company_id, job.id, error)
            return job
        if not text:
            return job
        return replace(job, description_text=job.description_text.replace(NO_DESCRIPTION_NOTE, f"Full posting:\n{text}"))
