"""Community-kept new-grad job lists on GitHub, read from their listings.json.

Config: {"board": "<owner>/<repo>"}, e.g. "SimplifyJobs/New-Grad-Positions" (~150 new US new-grad
postings a week across hundreds of companies, checked 2026-11-30). One "company" covers the whole list,
so the job title carries the real company: "Fiserv: Software Engineer I".

The list has no job descriptions: the scorer sees company, title, locations, category and degrees.
Rows without a category (vanshb03's list) are kept for the title filter.
Rows the list marks as not sponsoring or needing US citizenship are dropped here.
"""
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from ..models import Job
from .base import AdapterError
from .feed import FeedAdapter, require
from .http import fetch_json_value

LISTINGS_URL = "https://raw.githubusercontent.com/{board}/dev/.github/scripts/listings.json"
CATEGORIES = frozenset({"Software", "Software Engineering", "Hardware", "AI/ML/Data"})
NO_SPONSORSHIP = frozenset({"Does Not Offer Sponsorship", "U.S. Citizenship is Required"})
REQUIRED_KEYS = ("id", "company_name", "title", "url")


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


def _description(row: dict[str, Any]) -> str:
    degrees = ", ".join(row.get("degrees") or []) or "not stated"
    return (
        f"Company: {row['company_name']}\n"
        f"Category: {row.get('category', '')}\n"
        f"Degrees: {degrees}\n"
        f"Source: a community list of new-grad roles. There is no full job description; "
        f"judge from the company, title, locations and degrees."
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
