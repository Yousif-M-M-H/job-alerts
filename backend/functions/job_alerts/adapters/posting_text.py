"""Full text of one posting, from its link, for job systems with a public JSON API.

The new-grad lists have no descriptions, so the clearance/citizenship/sponsorship checks had nothing
to read. About half the lists' software links are on Workday, Greenhouse, Ashby or Lever (2026-12-01),
which serve a posting as JSON; short links and Greenhouse jobs on company sites are looked up first
(_real_link). Other links give "" and the job keeps its list-only description.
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
Redirect = Callable[[str], str]

SHORT_LINK_HOSTS = frozenset({"go.vansh.nyc"})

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


def _real_link(url: str, redirect: Redirect) -> str:
    """The job system's own link behind a short link or a company careers page, else the link itself.

    - vanshb03's links are all go.vansh.nyc short links (855 of 855 on 2026-12-01).
    - Some Greenhouse jobs show on the company's site ("gruve.ai/careers/?gh_jid=123"). The board name
      can't be guessed from the domain (25 of 51 domains worked), but Greenhouse's embed link
      redirects to "...?for=<board>&token=<id>" (101 of 103 Simplify links; the other 2 had closed).
      A short link can lead to such a page too (9 of 150 vanshb03 links), so both steps can apply.
    """
    link = redirect(url) if (urlsplit(url).hostname or "") in SHORT_LINK_HOSTS else url
    parts = urlsplit(link)
    host = parts.hostname or ""
    job_id = parse_qs(parts.query).get("gh_jid", [""])[0]
    if job_id.isdigit() and not host.endswith("greenhouse.io"):
        return redirect(f"https://boards.greenhouse.io/embed/job_app?token={job_id}")
    return link


def posting_text(url: str, fetch_json: FetchJson, fetch_workday: FetchJson, redirect: Redirect) -> str:
    """'' for links on other job systems. Raises AdapterError when a supported fetch fails.
    fetch_workday is separate because Workday needs curl and pacing (see workday.py).
    redirect gives where a link redirects to ('' if it doesn't), without following it."""
    parts = urlsplit(_real_link(url, redirect))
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
