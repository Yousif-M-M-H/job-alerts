"""Adzuna job search API: US jobs from many companies, found by keyword searches."""
from types import SimpleNamespace

import pytest
import requests

from job_alerts.adapters.adzuna import AdzunaAdapter
from job_alerts.adapters.base import AdapterError, RateLimitedError
from job_alerts.adapters.registry import build_adapter
from job_alerts.models import Company

QUERIES = ("new grad software engineer", "firmware engineer")


def _result(**overrides) -> dict:
    result = {
        "id": "5001", "title": "Software Engineer I", "company": {"display_name": "Garmin"},
        "location": {"display_name": "Olathe, Kansas"}, "description": "Write embedded C++ for ...",
        "redirect_url": "https://www.adzuna.com/land/ad/5001", "created": "2026-12-05T14:00:00Z",
    }
    return {**result, **overrides}


class FakeSession:
    def __init__(self, pages: dict[str, list[dict]] | None = None, status: int = 200) -> None:
        self.pages = pages or {}
        self.status = status
        self.calls: list[dict] = []

    def request(self, method, url, params=None, timeout=None):
        self.calls.append({"method": method, "url": url, "params": params})
        if self.status == 200:
            return SimpleNamespace(
                status_code=200, raise_for_status=lambda: None,
                json=lambda: {"results": self.pages.get(params["what"], [])},
            )
        response = requests.Response()
        response.status_code = self.status
        response.url = f"{url}?app_key={params['app_key']}"
        return response


@pytest.fixture(autouse=True)
def credentials(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "test-id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "secret-key-123")


def _adapter(session: FakeSession) -> AdzunaAdapter:
    adapter = AdzunaAdapter("adzuna", "us", QUERIES, max_days_old=3)
    adapter._session = session
    return adapter


def test_lists_results_with_company_in_the_title():
    adapter = _adapter(FakeSession({QUERIES[0]: [_result()]}))
    [summary] = adapter.list_jobs()
    assert summary.id == "5001"
    assert summary.title == "Garmin: Software Engineer I"
    job = adapter.get_job(summary)
    assert job.employer == "Garmin"
    assert job.locations == ("Olathe, Kansas",)
    assert job.url == "https://www.adzuna.com/land/ad/5001"
    assert job.posted_on == "2026-12-05"
    assert "embedded C++" in job.description_text


def test_sends_each_query_with_credentials_newest_first():
    session = FakeSession()
    _adapter(session).list_jobs()
    assert [call["params"]["what"] for call in session.calls] == list(QUERIES)
    params = session.calls[0]["params"]
    assert session.calls[0]["url"] == "https://api.adzuna.com/v1/api/jobs/us/search/1"
    assert params["app_id"] == "test-id" and params["app_key"] == "secret-key-123"
    assert params["sort_by"] == "date" and params["max_days_old"] == 3
    assert params["results_per_page"] == 50


def test_same_job_from_two_queries_is_listed_once():
    session = FakeSession({QUERIES[0]: [_result()], QUERIES[1]: [_result()]})
    assert len(_adapter(session).list_jobs()) == 1


def test_skips_rows_missing_id_title_company_or_link():
    rows = [_result(id=""), _result(id="2", title=""), _result(id="3", company={}), _result(id="4", redirect_url="")]
    assert _adapter(FakeSession({QUERIES[0]: rows})).list_jobs() == ()


def test_missing_credentials_name_the_secrets(monkeypatch):
    monkeypatch.delenv("ADZUNA_APP_KEY")
    with pytest.raises(AdapterError, match="ADZUNA_APP_ID and ADZUNA_APP_KEY"):
        _adapter(FakeSession()).list_jobs()


def test_http_failure_never_shows_the_key():
    with pytest.raises(AdapterError) as error:
        _adapter(FakeSession(status=401)).list_jobs()
    assert "secret-key-123" not in str(error.value)
    assert "401" in str(error.value)
    assert error.value.__cause__ is None and error.value.__suppress_context__


def test_rate_limit_is_reported_as_rate_limited():
    with pytest.raises(RateLimitedError):
        _adapter(FakeSession(status=429)).list_jobs()


def test_registry_builds_it_from_config():
    company = Company(
        id="adzuna", name="Adzuna search", ats="adzuna",
        ats_config={"board": "us", "queries": list(QUERIES), "maxDaysOld": 2},
    )
    assert isinstance(build_adapter(company), AdzunaAdapter)


def test_config_without_queries_is_rejected():
    company = Company(id="adzuna", name="Adzuna search", ats="adzuna", ats_config={"board": "us"})
    with pytest.raises(AdapterError, match="queries"):
        build_adapter(company)


def test_location_is_built_from_the_area_so_the_us_check_passes():
    row = _result(location={"display_name": "Austin, Travis County", "area": ["US", "Texas", "Travis County", "Austin"]})
    adapter = _adapter(FakeSession({QUERIES[0]: [row]}))
    [summary] = adapter.list_jobs()
    assert adapter.get_job(summary).locations == ("Austin, Travis County, Texas, US",)


def test_what_exclude_is_sent_when_configured():
    session = FakeSession()
    adapter = AdzunaAdapter("adzuna", "us", QUERIES, max_days_old=1, what_exclude="clearance polygraph")
    adapter._session = session
    adapter.list_jobs()
    assert all(call["params"]["what_exclude"] == "clearance polygraph" for call in session.calls)


def test_what_exclude_is_left_out_when_not_configured():
    session = FakeSession()
    _adapter(session).list_jobs()
    assert all("what_exclude" not in call["params"] for call in session.calls)


def test_registry_reads_what_exclude_from_config():
    company = Company(id="adzuna", name="Adzuna search", ats="adzuna",
                      ats_config={"board": "us", "queries": list(QUERIES), "whatExclude": "clearance"})
    assert build_adapter(company)._what_exclude == "clearance"


def test_logs_rows_and_new_rows_per_query_without_the_key(caplog):
    caplog.set_level("INFO", logger="job_alerts.adapters.adzuna")
    rows = {QUERIES[0]: [_result(), _result(id="2")], QUERIES[1]: [_result(), _result(id="3")]}
    _adapter(FakeSession(rows)).list_jobs()
    assert "query 'new grad software engineer': 2 rows, 2 not in earlier queries" in caplog.text
    assert "query 'firmware engineer': 2 rows, 1 not in earlier queries" in caplog.text
    assert "secret-key-123" not in caplog.text
