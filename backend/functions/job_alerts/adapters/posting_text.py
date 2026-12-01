"""Full text of one posting, from its link, for job systems with a public JSON API.

The new-grad lists have no descriptions, so the clearance/citizenship/sponsorship checks had nothing
to read. About half the lists' software links are on Workday, Greenhouse, Ashby or Lever (2026-12-01),
which serve a posting as JSON. Other links give "" and the job keeps its list-only description.
"""
import html
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .base import AdapterError
from .http import html_to_text
from .lever import lever_description

FetchJson = Callable[[str], Any]

_WORKDAY = re.compile(r"^([\w-]+)\.wd\d+\.myworkdayjobs\.com$")
_WORKDAY_PATH = re.compile(r"^/(?:[a-z]{2}-[A-Z]{2}/)?([^/]+)/(job/.+)$")
_GREENHOUSE_PATH = re.compile(r"^/([\w-]+)/jobs/(\d+)")
_SECOND_PART = re.compile(r"^/([\w-]+)/([\w-]+)")


def _object(payload: Any, url: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise AdapterError(f"{url} did not return a JSON object")
    return payload


def _workday(host: str, path: str, fetch_workday: FetchJson) -> str:
    tenant, match = _WORKDAY.match(host), _WORKDAY_PATH.match(path)
    if not tenant or not match:
        return ""
    api = f"https://{host}/wday/cxs/{tenant.group(1)}/{match.group(1)}/{match.group(2)}"
    info = _object(fetch_workday(api), api).get("jobPostingInfo")
    if not isinstance(info, dict):
        raise AdapterError(f"{api} has no jobPostingInfo")
    return html_to_text(info.get("jobDescription") or "")


def _greenhouse(path: str, query: str, fetch_json: FetchJson) -> str:
    match = _GREENHOUSE_PATH.match(path)
    params = parse_qs(query)
    board, job_id = match.groups() if match else (params.get("for", [""])[0], params.get("token", [""])[0])
    if not board or not job_id:
        return ""
    api = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
    # Greenhouse sends the description as escaped HTML: unescape once to get HTML, then to text.
    return html_to_text(html.unescape(_object(fetch_json(api), api).get("content") or ""))


def _lever(path: str, fetch_json: FetchJson) -> str:
    match = _SECOND_PART.match(path)
    if not match:
        return ""
    api = f"https://api.lever.co/v0/postings/{match.group(1)}/{match.group(2)}?mode=json"
    return lever_description(_object(fetch_json(api), api))


def _ashby(path: str, fetch_json: FetchJson) -> str:
    """Ashby has no single-posting API: read the board and pick the job."""
    match = _SECOND_PART.match(path)
    if not match:
        return ""
    api = f"https://api.ashbyhq.com/posting-api/job-board/{match.group(1)}"
    jobs = _object(fetch_json(api), api).get("jobs")
    if not isinstance(jobs, list):
        raise AdapterError(f"{api} has no jobs list")
    job = next((row for row in jobs if isinstance(row, dict) and row.get("id") == match.group(2)), None)
    if job is None:
        return ""
    return job.get("descriptionPlain") or html_to_text(job.get("descriptionHtml") or "")


def posting_text(url: str, fetch_json: FetchJson, fetch_workday: FetchJson) -> str:
    """'' for links on other job systems. Raises AdapterError when a supported fetch fails.
    fetch_workday is separate because Workday needs curl and pacing (see workday.py)."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host.endswith(".myworkdayjobs.com"):
        return _workday(host, parts.path, fetch_workday).strip()
    if host.endswith("greenhouse.io"):
        return _greenhouse(parts.path, parts.query, fetch_json).strip()
    if host == "jobs.lever.co":
        return _lever(parts.path, fetch_json).strip()
    if host == "jobs.ashbyhq.com":
        return _ashby(parts.path, fetch_json).strip()
    return ""
