"""Community new-grad job lists (SimplifyJobs/New-Grad-Positions listings.json)."""
import pytest

from job_alerts.adapters import newgrad_list
from job_alerts.adapters.base import AdapterError
from job_alerts.adapters.newgrad_list import NewGradListAdapter
from job_alerts.adapters.registry import build_adapter
from job_alerts.models import Company, TitleLocationFilter


def _row(**overrides) -> dict:
    row = {
        "id": "uuid-1", "company_name": "Fiserv", "title": "Software Engineer I", "active": True,
        "is_visible": True, "category": "Software", "sponsorship": "Other", "degrees": ["Bachelor's"],
        "url": "https://fiserv.example/job/1", "locations": ["King of Prussia, PA", "Alpharetta, GA"],
        "date_posted": 1795996800,
    }
    return {**row, **overrides}


def _adapter(monkeypatch, rows) -> NewGradListAdapter:
    monkeypatch.setattr(newgrad_list, "fetch_json_value", lambda *args, **kwargs: rows)
    return NewGradListAdapter("newgrad", "SimplifyJobs/New-Grad-Positions")


def test_lists_active_rows_with_company_in_the_title(monkeypatch):
    adapter = _adapter(monkeypatch, [_row()])
    [summary] = adapter.list_jobs()
    assert summary.id == "uuid-1"
    assert summary.title == "Fiserv: Software Engineer I"
    job = adapter.get_job(summary)
    assert job.locations == ("King of Prussia, PA", "Alpharetta, GA")
    assert job.url == "https://fiserv.example/job/1"
    assert job.posted_on == "2026-11-30"
    assert "Fiserv" in job.description_text and "Bachelor's" in job.description_text


@pytest.mark.parametrize(
    "overrides",
    [
        {"active": False},
        {"is_visible": False},
        {"category": "Product"},
        {"category": "Quant"},
        {"sponsorship": "Does Not Offer Sponsorship"},
        {"sponsorship": "U.S. Citizenship is Required"},
    ],
)
def test_skips_closed_hidden_off_topic_and_no_sponsorship_rows(monkeypatch, overrides):
    assert _adapter(monkeypatch, [_row(**overrides)]).list_jobs() == ()


@pytest.mark.parametrize("category", ["Software", "Software Engineering", "Hardware", "AI/ML/Data"])
def test_keeps_software_hardware_and_data_categories(monkeypatch, category):
    assert len(_adapter(monkeypatch, [_row(category=category)]).list_jobs()) == 1


def test_description_does_not_trip_the_sponsorship_dealbreaker(monkeypatch):
    from job_alerts.filters import has_dealbreaker

    adapter = _adapter(monkeypatch, [_row()])
    [summary] = adapter.list_jobs()
    assert not has_dealbreaker(adapter.get_job(summary).description_text)


def test_non_list_payload_raises(monkeypatch):
    with pytest.raises(AdapterError):
        _adapter(monkeypatch, {"error": "nope"}).list_jobs()


def test_row_missing_required_fields_raises(monkeypatch):
    with pytest.raises(AdapterError):
        _adapter(monkeypatch, [_row(url="")]).list_jobs()


def test_registered_as_newgrad_list():
    company = Company("newgrad", "New-grad list", "newgrad_list", {"board": "SimplifyJobs/New-Grad-Positions"},
                      TitleLocationFilter())
    assert isinstance(build_adapter(company), NewGradListAdapter)


def test_job_carries_the_real_employer(monkeypatch):
    adapter = _adapter(monkeypatch, [_row()])
    [summary] = adapter.list_jobs()
    assert adapter.get_job(summary).employer == "Fiserv"


def test_rows_without_a_category_are_kept_for_the_title_filter(monkeypatch):
    row = {key: value for key, value in _row().items() if key != "category"}
    assert len(_adapter(monkeypatch, [row]).list_jobs()) == 1
