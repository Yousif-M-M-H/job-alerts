"""Full posting text for new-grad list jobs, fetched from the job system the list links to."""
from datetime import datetime, timedelta, timezone

import pytest

from job_alerts.adapters.base import AdapterError, RateLimitedError
from job_alerts.adapters.newgrad_list import NO_DESCRIPTION_NOTE, NewGradListAdapter
from job_alerts.adapters.posting_text import posting_text
from job_alerts.filters import has_dealbreaker
from job_alerts.models import JobSummary

WORKDAY = "https://globalhr.wd5.myworkdayjobs.com/en-US/rec_rtx_ext_gateway/job/US-IA-CEDAR-RAPIDS/Software-Engineer-1_01812345?source=Simplify"
WORKDAY_API = "https://globalhr.wd5.myworkdayjobs.com/wday/cxs/globalhr/rec_rtx_ext_gateway/job/US-IA-CEDAR-RAPIDS/Software-Engineer-1_01812345"


class Fetcher:
    def __init__(self, payloads: dict[str, object]):
        self.payloads, self.calls = payloads, []

    def __call__(self, url: str):
        self.calls.append(url)
        if url not in self.payloads:
            raise AdapterError(f"unexpected {url}")
        return self.payloads[url]


class Redirects:
    """Fake redirect lookup: the Location a link answers with, or '' when it doesn't redirect."""
    def __init__(self, locations: dict[str, str] | None = None):
        self.locations, self.calls = locations or {}, []

    def __call__(self, url: str) -> str:
        self.calls.append(url)
        return self.locations.get(url, "")


def fetch(url, payloads, workday_payloads=None, redirects=None):
    plain, workday = Fetcher(payloads), Fetcher(workday_payloads or {})
    return posting_text(url, plain, workday, redirects or Redirects()), plain.calls, workday.calls


def test_workday_link_uses_the_job_api_through_the_workday_fetcher():
    text, plain, workday = fetch(WORKDAY, {}, {WORKDAY_API: {"jobPostingInfo": {"jobDescription": "<p>Build <b>C++</b></p>"}}})
    assert text == "Build C++" and workday == [WORKDAY_API] and plain == []


@pytest.mark.parametrize("url", [
    "https://boards.greenhouse.io/acme/jobs/123?gh_src=x",
    "https://job-boards.greenhouse.io/acme/jobs/123",
    "https://boards.greenhouse.io/embed/job_app?for=acme&token=123",
])
def test_greenhouse_links(url):
    payload = {"content": "&lt;p&gt;Must be a U.S. citizen&lt;/p&gt;"}
    text, _, _ = fetch(url, {"https://boards-api.greenhouse.io/v1/boards/acme/jobs/123": payload})
    assert text == "Must be a U.S. citizen"


def test_lever_link():
    payload = {"descriptionPlain": "About", "lists": [{"text": "Needs", "content": "<li>Rust</li>"}], "additionalPlain": "Visa: no"}
    text, _, _ = fetch("https://jobs.lever.co/acme/abc-123/apply", {"https://api.lever.co/v0/postings/acme/abc-123?mode=json": payload})
    assert text == "About\nNeeds\nRust\nVisa: no"


def test_ashby_link_finds_the_job_on_the_board():
    payload = {"jobs": [{"id": "other", "descriptionPlain": "x"}, {"id": "abc-123", "descriptionPlain": "Python role"}]}
    text, _, _ = fetch("https://jobs.ashbyhq.com/acme/abc-123/application", {"https://api.ashbyhq.com/posting-api/job-board/acme": payload})
    assert text == "Python role"


def test_unsupported_link_gives_empty_text_without_requests():
    assert fetch("https://spacedynamicslaboratory.applytojob.com/apply/17Au/Embedded", {}) == ("", [], [])


GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/acme/jobs/123"
CITIZEN_ONLY = {"content": "&lt;p&gt;Only US Citizens will be considered&lt;/p&gt;"}


def test_vansh_short_link_is_followed_to_the_real_posting():
    # Every vanshb03 link is a go.vansh.nyc short link (855 of 855 on 2026-12-01).
    redirects = Redirects({"https://go.vansh.nyc/1Nz": "https://job-boards.greenhouse.io/acme/jobs/123"})
    text, plain, _ = fetch("https://go.vansh.nyc/1Nz", {GREENHOUSE_API: CITIZEN_ONLY}, redirects=redirects)
    assert text == "Only US Citizens will be considered" and plain == [GREENHOUSE_API]


def test_greenhouse_job_on_the_company_site_finds_its_board_through_greenhouse():
    # Gruve, 2026-12-01: a Greenhouse job shown on the company's own careers page.
    embed = "https://boards.greenhouse.io/embed/job_app?token=123"
    redirects = Redirects({embed: "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=123"})
    text, _, _ = fetch("https://gruve.ai/careers/?gh_jid=123", {GREENHOUSE_API: CITIZEN_ONLY}, redirects=redirects)
    assert text == "Only US Citizens will be considered" and redirects.calls == [embed]


def test_short_link_to_a_greenhouse_job_on_the_company_site():
    # 9 of 150 vanshb03 short links on 2026-12-01 (C3.ai and others).
    embed = "https://boards.greenhouse.io/embed/job_app?token=123"
    redirects = Redirects({"https://go.vansh.nyc/c3": "https://c3.ai/job-description/?gh_jid=123",
                           embed: "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=123"})
    text, _, _ = fetch("https://go.vansh.nyc/c3", {GREENHOUSE_API: CITIZEN_ONLY}, redirects=redirects)
    assert text == "Only US Citizens will be considered"


@pytest.mark.parametrize("url", ["https://gruve.ai/careers/?gh_jid=123", "https://go.vansh.nyc/gone"])
def test_link_without_a_redirect_gives_empty_text(url):
    # A closed Greenhouse job no longer redirects; the job keeps its list-only description.
    assert fetch(url, {})[:2] == ("", [])


def test_short_link_to_an_unsupported_job_system_gives_empty_text():
    redirects = Redirects({"https://go.vansh.nyc/x": "https://acme.applytojob.com/apply/17Au"})
    assert fetch("https://go.vansh.nyc/x", {}, redirects=redirects)[:2] == ("", [])


@pytest.mark.parametrize("url", ["https://acme.com/careers/?gh_jid=abc", "https://jobs.lever.co/acme/abc-123"])
def test_other_links_are_not_looked_up(url):
    redirects = Redirects()
    fetch(url, {"https://api.lever.co/v0/postings/acme/abc-123?mode=json": {"descriptionPlain": "x"}}, redirects=redirects)
    assert redirects.calls == []


@pytest.mark.parametrize("payload", [{}, {"jobPostingInfo": "x"}, ["list"]])
def test_unexpected_payload_raises(payload):
    with pytest.raises(AdapterError):
        fetch(WORKDAY, {}, {WORKDAY_API: payload})


def _list_adapter(monkeypatch, url: str, fetched: str | Exception) -> NewGradListAdapter:
    row = {"id": "r1", "company_name": "RTX", "title": "Software Engineer 1", "url": url, "active": True,
           "is_visible": True, "category": "Software", "locations": ["Cedar Rapids, IA"], "sponsorship": "Other"}
    monkeypatch.setattr("job_alerts.adapters.newgrad_list.fetch_json_value", lambda *a, **k: [row])

    def fake_posting_text(link, plain, workday, redirect):
        if isinstance(fetched, Exception):
            raise fetched
        return fetched

    monkeypatch.setattr("job_alerts.adapters.newgrad_list.posting_text", fake_posting_text)
    adapter = NewGradListAdapter("newgrad_simplify", "SimplifyJobs/New-Grad-Positions")
    adapter.list_jobs()
    return adapter


def test_list_job_gets_the_full_posting_so_the_free_check_can_read_it(monkeypatch):
    adapter = _list_adapter(monkeypatch, WORKDAY, "U.S. citizenship is required for this role.")
    job = adapter.get_job(JobSummary("r1", "RTX: Software Engineer 1", "", "r1"))
    assert NO_DESCRIPTION_NOTE not in job.description_text
    assert "Company: RTX" in job.description_text and "Full posting:" in job.description_text
    assert has_dealbreaker(job.description_text)


@pytest.mark.parametrize("fetched", ["", AdapterError("HTTP 404")])
def test_list_job_keeps_the_list_description_when_no_posting_is_found(monkeypatch, fetched):
    adapter = _list_adapter(monkeypatch, WORKDAY, fetched)
    job = adapter.get_job(JobSummary("r1", "RTX: Software Engineer 1", "", "r1"))
    assert NO_DESCRIPTION_NOTE in job.description_text


def _dated_list_adapter(monkeypatch, days_old, error):
    posted = datetime.now(timezone.utc) - timedelta(days=days_old)
    row = {"id": "r1", "company_name": "CACI", "title": "Software Developer", "url": WORKDAY, "active": True,
           "is_visible": True, "category": "Software", "locations": ["Houston, TX"], "date_posted": posted.timestamp()}
    monkeypatch.setattr("job_alerts.adapters.newgrad_list.fetch_json_value", lambda *a, **k: [row])

    def rate_limited(link, plain, workday, redirect):
        raise error

    monkeypatch.setattr("job_alerts.adapters.newgrad_list.posting_text", rate_limited)
    adapter = NewGradListAdapter("newgrad_simplify", "SimplifyJobs/New-Grad-Positions")
    adapter.list_jobs()
    return adapter


def test_rate_limited_fresh_posting_is_left_for_the_next_run(monkeypatch):
    adapter = _dated_list_adapter(monkeypatch, 0, RateLimitedError("429"))
    with pytest.raises(RateLimitedError):
        adapter.get_job(JobSummary("r1", "CACI: Software Developer", "", "r1"))


@pytest.mark.parametrize("days_old, error", [(3, RateLimitedError("429")), (0, AdapterError("HTTP 404"))])
def test_old_or_broken_posting_falls_back_to_the_list_description(monkeypatch, days_old, error):
    adapter = _dated_list_adapter(monkeypatch, days_old, error)
    job = adapter.get_job(JobSummary("r1", "CACI: Software Developer", "", "r1"))
    assert NO_DESCRIPTION_NOTE in job.description_text


# Wording taken from real postings (Northrop Grumman, RTX, CAE, Booz Allen, Veradigm, BRG), 2026-12-01.
@pytest.mark.parametrize("text", [
    "U.S. citizenship is required, as only U.S. citizens are authorized to access information",
    "Must be able to obtain and maintain a U.S. Government Secret clearance and (SCI) access -U.S. Citizenship Required",
    "Be able to obtain a U.S. Government security clearance (U.S. citizenship is a pre-requisite).",
    "Due to U.S. Government contract requirements, only U.S. citizens are eligible for this role.",
    "This job requires a U.S. Person. A U.S. Person is a lawful permanent resident",
    "Ability to obtain a Secret clearance",
    "Incumbent must be eligible for DoD Personal Security Clearance.",
    "Active and transferable U.S. government issued security clearance is required prior to start date.",
    "Candidates must be a US citizen.",
    "Are a United States Citizen",  # TE Connectivity, 2026-12-07 (a bulleted "You're the kind of person..." list)
    "Visa Sponsorship is not offered for this position.",
    "verification of their legal right to work in the U.S. without sponsorship.",
])
def test_dealbreaker_wording_from_real_postings(text):
    assert has_dealbreaker(text)


@pytest.mark.parametrize("text", [
    "CLEARANCE REQUIRED FOR START: No CLEARANCE TYPE: None TRAVEL: Yes",
    "U.S. Citizen, U.S. Person, or Immigration Status Requirements: None",
    "without regard to race, color, national origin, citizenship status, disability",
    "No security clearance is required for this position.",
    "We sponsor visas and welcome international students.",
    "Are you a U.S. citizen? Answer on the application form.",
    "Applicants who are not U.S. citizens are welcome to apply.",
])
def test_harmless_wording_is_not_a_dealbreaker(text):
    assert not has_dealbreaker(text)
