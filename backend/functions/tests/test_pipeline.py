"""Dedupe, baseline and retry behaviour, using a fake adapter and the real JSON store."""
from pathlib import Path
from types import SimpleNamespace

from dataclasses import replace

import anthropic
import pytest
import requests

from job_alerts.adapters.base import AdapterError
from job_alerts.config import ConfigError, parse_company
from job_alerts.filters import passes_location, passes_title
from job_alerts.matching.rerank import ClaudeScorer
from job_alerts.models import Company, Job, JobScore, JobSummary, TitleLocationFilter
from job_alerts.notify.base import NotifyError
from job_alerts.notify.telegram import TelegramNotifier, format_alert
from job_alerts.pipeline import INSTANT_ALERT_SCORE, poll_company as run_poll
from job_alerts.store.json_store import JsonStore


def poll_company(company, adapter, store, notify=lambda company, job, score: None, scorer=lambda job: None):
    return run_poll(company, adapter, store, scorer, notify)

RULES = TitleLocationFilter(
    title_include=("software", "engineer"),
    title_exclude=("mechanical",),
    locations=("Boise",),
)
COMPANY = Company("sel", "SEL", "workday", {}, RULES)


def summary(job_id: str, title: str = "Software Engineer") -> JobSummary:
    return JobSummary(job_id, title, "Idaho - Boise", f"/job/{job_id}")


class FakeAdapter:
    def __init__(self, jobs, failing=(), locations=("Idaho - Boise",)):
        self.jobs, self.failing, self.locations = tuple(jobs), set(failing), locations
        self.detail_calls: list[str] = []

    def list_jobs(self):
        return self.jobs

    def get_job(self, job_summary):
        self.detail_calls.append(job_summary.id)
        if job_summary.id in self.failing:
            raise AdapterError("boom")
        return Job(job_summary.id, "sel", job_summary.title, self.locations, "https://x.test", "text")


@pytest.fixture
def store(tmp_path: Path) -> JsonStore:
    return JsonStore(tmp_path / "state.json")


def test_first_poll_is_baseline_with_no_candidates(store):
    result = poll_company(COMPANY, FakeAdapter([summary("1"), summary("2")]), store)
    assert result.is_baseline and result.candidates == ()
    assert store.seen_ids("sel") == {"1", "2"}


def test_new_job_is_candidate_once_and_never_again(store):
    poll_company(COMPANY, FakeAdapter([summary("1")]), store)
    adapter = FakeAdapter([summary("1"), summary("2")])
    assert [job.id for job in poll_company(COMPANY, adapter, store).candidates] == ["2"]
    assert poll_company(COMPANY, adapter, store).candidates == ()


def test_removed_then_reposted_job_does_not_return(store):
    poll_company(COMPANY, FakeAdapter([summary("1")]), store)
    poll_company(COMPANY, FakeAdapter([]), store)
    assert poll_company(COMPANY, FakeAdapter([summary("1")]), store).candidates == ()


def test_duplicate_rows_in_one_list_give_one_candidate(store):
    poll_company(COMPANY, FakeAdapter([]), store)
    result = poll_company(COMPANY, FakeAdapter([summary("1"), summary("1")]), store)
    assert len(result.candidates) == 1


def test_title_reject_skips_detail_fetch(store):
    poll_company(COMPANY, FakeAdapter([]), store)
    adapter = FakeAdapter([summary("1", "Mechanical Engineer")])
    result = poll_company(COMPANY, adapter, store)
    assert result.rejected_title == ("1",) and adapter.detail_calls == []


def test_location_reject_uses_detail_locations(store):
    poll_company(COMPANY, FakeAdapter([]), store)
    adapter = FakeAdapter([summary("1")], locations=("Washington - Pullman",))
    assert poll_company(COMPANY, adapter, store).rejected_location == ("1",)


def test_failed_detail_retries_next_poll(store):
    poll_company(COMPANY, FakeAdapter([]), store)
    failed = poll_company(COMPANY, FakeAdapter([summary("1")], failing=["1"]), store)
    assert failed.failed_ids == ("1",) and failed.candidates == ()
    retried = poll_company(COMPANY, FakeAdapter([summary("1")]), store)
    assert [job.id for job in retried.candidates] == ["1"]


def test_baseline_sends_no_alerts(store):
    alerts = []
    poll_company(COMPANY, FakeAdapter([summary("1")]), store, lambda company, job, score: alerts.append(job.id))
    assert alerts == []


def test_new_job_alerts_exactly_once(store):
    alerts = []
    send = lambda company, job, score: alerts.append(job.id)
    poll_company(COMPANY, FakeAdapter([]), store, send)
    adapter = FakeAdapter([summary("1")])
    poll_company(COMPANY, adapter, store, send)
    poll_company(COMPANY, adapter, store, send)
    assert alerts == ["1"]


def test_failed_alert_stays_unseen_and_retries(store):
    def fail(company, job, score):
        raise NotifyError("down")

    poll_company(COMPANY, FakeAdapter([]), store)
    failed = poll_company(COMPANY, FakeAdapter([summary("1")]), store, fail)
    assert failed.failed_ids == ("1",) and "1" not in store.seen_ids("sel")
    assert [job.id for job in poll_company(COMPANY, FakeAdapter([summary("1")]), store).candidates] == ["1"]


def test_one_failed_alert_does_not_block_others(store):
    def fail_first(company, job, score):
        if job.id == "1":
            raise NotifyError("down")

    poll_company(COMPANY, FakeAdapter([]), store)
    result = poll_company(COMPANY, FakeAdapter([summary("1"), summary("2")]), store, fail_first)
    assert result.failed_ids == ("1",) and [job.id for job in result.candidates] == ["2"]


def test_alert_has_title_company_location_and_link():
    job = Job("1", "sel", "Firmware Engineer", ("Idaho - Boise", "Utah"), "https://x.test/1", "text")
    assert format_alert(COMPANY, job, JobScore(88, "Strong C++.")) == (
        "Firmware Engineer · 88%\nSEL · Idaho - Boise; Utah\nStrong C++.\nSponsorship not mentioned\nhttps://x.test/1"
    )
    assert format_alert(COMPANY, job, None) == (
        "Firmware Engineer · not scored\nSEL · Idaho - Boise; Utah\nhttps://x.test/1"
    )


def test_below_threshold_stays_silent_and_is_never_rescored(store):
    alerts, calls = [], []

    def scorer(job):
        calls.append(job.id)
        return JobScore(COMPANY.min_score - 1, "weak")

    send = lambda company, job, score: alerts.append(job.id)
    poll_company(COMPANY, FakeAdapter([]), store)
    adapter = FakeAdapter([summary("1")])
    result = poll_company(COMPANY, adapter, store, send, scorer)
    poll_company(COMPANY, adapter, store, send, scorer)
    assert alerts == [] and calls == ["1"]
    assert result.rejected_score == (("1", COMPANY.min_score - 1),)


def test_score_at_instant_threshold_alerts_with_score(store):
    # Lower passing scores wait for the daily digest (tests/test_digest.py).
    sent = []
    poll_company(COMPANY, FakeAdapter([]), store)
    poll_company(
        COMPANY,
        FakeAdapter([summary("1")]),
        store,
        lambda company, job, score: sent.append(score),
        lambda job: JobScore(INSTANT_ALERT_SCORE, "fits"),
    )
    assert sent == [JobScore(INSTANT_ALERT_SCORE, "fits")]


def test_failed_scoring_still_alerts(store):
    sent = []
    poll_company(COMPANY, FakeAdapter([]), store)
    poll_company(COMPANY, FakeAdapter([summary("1")]), store, lambda company, job, score: sent.append((job.id, score)))
    assert sent == [("1", None)]


def fake_client(parse):
    return SimpleNamespace(messages=SimpleNamespace(parse=parse))


JOB = Job("1", "sel", "Dev", ("Boise",), "https://x.test", "text")
BUCKETS = dict(sponsorship="unclear", sponsorship_quote="", grad_eligible="unclear", grad_quote="")


def test_scorer_returns_parsed_score():
    response = SimpleNamespace(parsed_output=SimpleNamespace(score=88, reason=" Fits. ", dealbreaker=False, **BUCKETS), stop_reason="end_turn")
    assert ClaudeScorer("cv", fake_client(lambda **kwargs: response))(JOB) == JobScore(88, "Fits.")


@pytest.mark.parametrize(
    "output", [None, SimpleNamespace(score=101, reason="x", dealbreaker=False), SimpleNamespace(score=-1, reason="x", dealbreaker=False)]
)
def test_scorer_returns_none_for_unusable_output(output):
    response = SimpleNamespace(parsed_output=output, stop_reason="refusal")
    assert ClaudeScorer("cv", fake_client(lambda **kwargs: response))(JOB) is None


def test_scorer_returns_none_on_api_failure_without_logging_details(caplog):
    def fail(**kwargs):
        raise anthropic.APIConnectionError(request=SimpleNamespace(), message="SECRET-CV")

    assert ClaudeScorer("cv", fake_client(fail))(JOB) is None
    assert "SECRET-CV" not in caplog.text


def test_config_rejects_bad_min_score():
    raw = {"id": "a", "name": "A", "ats": "workday", "atsConfig": {}, "minScore": 101}
    with pytest.raises(ConfigError):
        parse_company(raw)


def test_telegram_error_never_contains_token(monkeypatch):
    def explode(url, **kwargs):
        raise requests.ConnectionError(f"could not reach {url}")

    monkeypatch.setattr(requests, "post", explode)
    job = Job("1", "sel", "T", ("L",), "https://x.test", "text")
    with pytest.raises(NotifyError) as caught:
        TelegramNotifier("SECRET-TOKEN", "1")(COMPANY, job, None)
    assert "SECRET-TOKEN" not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_failed_list_leaves_state_untouched(store):
    class DownAdapter(FakeAdapter):
        def list_jobs(self):
            raise AdapterError("down")

    with pytest.raises(AdapterError):
        poll_company(COMPANY, DownAdapter([]), store)
    assert not store.is_baselined("sel")


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Software Engineer", True),
        ("Firmware Engineer", True),
        ("Mechanical Engineer", False),
        ("Engineering Support Specialist", False),
        ("Customer Service Representative", False),
    ],
)
def test_title_filter(title, expected):
    assert passes_title(title, RULES) is expected


def test_title_always_beats_exclude():
    rules = TitleLocationFilter(
        title_include=("engineer",), title_exclude=("protection", "power"), title_always=("firmware", "software")
    )
    assert passes_title("Firmware Engineer - Protection Systems Platforms", rules)
    assert passes_title("Power Systems Software Engineer", rules)
    assert not passes_title("Power Systems Protection Engineer", rules)


def test_empty_location_filter_allows_all():
    assert passes_location(["Anywhere"], TitleLocationFilter())


@pytest.mark.parametrize(
    "title",
    [
        "Senior Software Engineer",
        "Sr. Firmware Engineer",
        "Sr Software Developer",
        "Staff Embedded Engineer",
        "Principal Software Engineer",
        "Lead Software Developer",
        "Software Engineering Manager",
        "Mgr Embedded Software Engineer 3",
        # Company boards (added 2026-12-01) also list these; only full-time entry-level roles are wanted.
        "Director of Software Engineering, CPBU",
        "2027 Summer Internship – Software Engineer",
        "Software Engineer Intern",
        "IT Engineer Intern (Early Careers Summer 2027)",
    ],
)
def test_senior_titles_rejected_even_when_title_always_matches(title):
    rules = TitleLocationFilter(title_include=("engineer",), title_always=("software", "firmware", "embedded", "developer"))
    assert not passes_title(title, rules)


@pytest.mark.parametrize(
    "title",
    ["Software Engineer I", "Associate Software Engineer", "New Grad Firmware Engineer", "Leadership Development Program - Software"],
)
def test_entry_level_titles_still_pass(title):
    rules = TitleLocationFilter(title_include=("engineer",), title_always=("software", "firmware"))
    assert passes_title(title, rules)


def test_scorer_prompt_targets_new_grad_roles():
    captured = {}

    def capture(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(parsed_output=SimpleNamespace(score=80, reason="ok", dealbreaker=False, **BUCKETS), stop_reason="end_turn")

    ClaudeScorer("cv", fake_client(capture))(JOB)
    system = captured["system"]
    assert "May 2027" in system
    assert "New Grad" in system and "3-5+ years" in system


def test_scorer_requests_high_effort():
    captured = {}

    def capture(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(parsed_output=SimpleNamespace(score=80, reason="ok", dealbreaker=False, **BUCKETS), stop_reason="end_turn")

    ClaudeScorer("cv", fake_client(capture))(JOB)
    assert captured["output_config"] == {"effort": "high"}


@pytest.mark.parametrize(
    "title",
    [
        "General Dynamics Mission Systems, Inc: Software Engineer - Entry Level - Top Secret Clearance Required",
        "TalentOps: Entry-Level Software Engineer – TS/SCI with Polygraph",
        "Software Engineer (Secret)",
        "Embedded Software Engineer - Active Clearance",
    ],
)
def test_clearance_titles_rejected_even_when_title_always_matches(title):
    rules = TitleLocationFilter(title_include=("engineer",), title_always=("software", "embedded"))
    assert not passes_title(title, rules)


def test_secrets_management_title_is_not_a_clearance():
    rules = TitleLocationFilter(title_always=("software",))
    assert passes_title("Software Engineer, Secrets Management", rules)


def test_source_with_alerts_on_first_run_skips_the_baseline(store):
    alerts = []
    company = replace(COMPANY, alerts_on_first_run=True)
    scorer = lambda job: JobScore(80, "fits")
    poll_company(company, FakeAdapter([summary("1")]), store, lambda c, job, score: alerts.append(job.id), scorer)
    assert alerts == ["1"]


def test_alerts_on_first_run_is_read_from_config():
    raw = {"id": "a", "name": "A", "ats": "adzuna", "atsConfig": {"board": "us"}, "alertsOnFirstRun": True}
    assert parse_company(raw).alerts_on_first_run
    assert not parse_company({**raw, "alertsOnFirstRun": False}).alerts_on_first_run
