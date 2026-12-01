"""The same job from two sources (two new-grad lists, or a list and a company board) alerts once."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from job_alerts.duplicates import DUPLICATE_WINDOW, alert_key
from job_alerts.models import Company, Job, JobScore, JobSummary, TitleLocationFilter
from job_alerts.pipeline import poll_company
from job_alerts.store.json_store import JsonStore

RULES = TitleLocationFilter(title_include=("software", "engineer"))
BOARD = Company("garmin", "Garmin", "workday", {}, RULES, min_score=60)
LIST_A = Company("newgrad_simplify", "New-grad list (Simplify)", "newgrad_list", {}, RULES, min_score=60)
LIST_B = Company("newgrad_vanshb03", "New-grad list (vanshb03)", "newgrad_list", {}, RULES, min_score=60)
NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def board_job(title: str = "Software Engineer 1") -> Job:
    return Job("b1", "garmin", title, ("Olathe, KS",), "https://x.test/b1", "text")


def list_job(company_id: str, job_id: str, employer: str = "Garmin", title: str = "Software Engineer 1") -> Job:
    return Job(job_id, company_id, f"{employer}: {title}", ("Olathe, KS",), f"https://x.test/{job_id}", "", employer=employer)


class OneJobAdapter:
    def __init__(self, job: Job | None):
        self.job = job

    def list_jobs(self):
        if self.job is None:
            return ()
        return (JobSummary(self.job.id, self.job.title, "", ""),)

    def get_job(self, summary):
        return self.job


@pytest.fixture
def store(tmp_path: Path) -> JsonStore:
    return JsonStore(tmp_path / "state.json")


def poll(company, job, store, sent, scored):
    def score(job):
        scored.append(job.id)
        return JobScore(80, "fits")

    return poll_company(company, OneJobAdapter(job), store, score, lambda c, j, s: sent.append(j.id))


def baseline(store, *companies):
    for company in companies:
        poll_company(company, OneJobAdapter(None), store, lambda job: None, lambda c, j, s: None)


def test_same_job_on_two_lists_alerts_once_and_is_not_rescored(store):
    sent, scored = [], []
    baseline(store, LIST_A, LIST_B)
    poll(LIST_A, list_job(LIST_A.id, "a1"), store, sent, scored)
    result = poll(LIST_B, list_job(LIST_B.id, "v1"), store, sent, scored)
    assert sent == ["a1"] and scored == ["a1"]
    assert result.rejected_duplicate == ("v1",)
    assert "v1" in store.seen_ids(LIST_B.id)


def test_list_job_matches_company_board_job(store):
    sent, scored = [], []
    baseline(store, BOARD, LIST_A)
    poll(BOARD, board_job(), store, sent, scored)
    poll(LIST_A, list_job(LIST_A.id, "a1", employer="Garmin Ltd."), store, sent, scored)
    assert sent == ["b1"]


def test_different_title_at_same_company_still_alerts(store):
    sent, scored = [], []
    baseline(store, LIST_A, LIST_B)
    poll(LIST_A, list_job(LIST_A.id, "a1", title="Software Engineer 1"), store, sent, scored)
    poll(LIST_B, list_job(LIST_B.id, "v1", title="Embedded Software Engineer"), store, sent, scored)
    assert sent == ["a1", "v1"]


def test_below_threshold_job_does_not_block_a_later_copy(store):
    sent = []
    baseline(store, LIST_A, LIST_B)
    poll_company(LIST_A, OneJobAdapter(list_job(LIST_A.id, "a1")), store, lambda job: JobScore(10, "no"),
                 lambda c, j, s: sent.append(j.id))
    poll(LIST_B, list_job(LIST_B.id, "v1"), store, sent, [])
    assert sent == ["v1"]


def test_job_skipped_for_citizenship_blocks_its_copy_from_another_list(store):
    # Sparksoft, 2026-12-01: Simplify's copy had the posting and was skipped; vanshb03's copy had none and alerted.
    sent, scored = [], []
    baseline(store, LIST_A, LIST_B)
    skipped = poll(LIST_A, replace(list_job(LIST_A.id, "a1"), description_text="Only U.S. citizens are eligible."),
                   store, sent, scored)
    copy = poll(LIST_B, list_job(LIST_B.id, "v1"), store, sent, scored)
    assert skipped.rejected_dealbreaker == ("a1",)
    assert copy.rejected_duplicate == ("v1",) and sent == [] and scored == []


def test_job_the_scorer_calls_a_dealbreaker_blocks_its_copy(store):
    sent = []
    baseline(store, LIST_A, LIST_B)
    poll_company(LIST_A, OneJobAdapter(list_job(LIST_A.id, "a1")), store, lambda job: JobScore(0, "no", True),
                 lambda c, j, s: sent.append(j.id))
    poll(LIST_B, list_job(LIST_B.id, "v1"), store, sent, [])
    assert sent == []


@pytest.mark.parametrize(
    "first, second",
    [
        (("Garmin", "Software Engineer 1"), ("Garmin, Inc.", "software engineer 1")),
        (("Schweitzer Engineering Laboratories", "Software Engineer"),
         ("Schweitzer Engineering Laboratories (SEL)", "Software Engineer")),
        (("Micron", "Software Engineer - New Grad"), ("Micron", "Software Engineer, New Grad")),
    ],
)
def test_alert_key_ignores_case_punctuation_and_suffixes(first, second):
    key = lambda employer, title: alert_key(LIST_A, list_job(LIST_A.id, "x", employer, title))
    assert key(*first) == key(*second)


def test_alert_key_uses_board_company_name_and_plain_title():
    assert alert_key(BOARD, board_job()) == alert_key(LIST_A, list_job(LIST_A.id, "a1"))


def test_store_forgets_alerts_after_the_window(store):
    store.record_alert("garmin|software engineer 1", NOW)
    assert store.was_alerted("garmin|software engineer 1", NOW + DUPLICATE_WINDOW - timedelta(hours=1))
    assert not store.was_alerted("garmin|software engineer 1", NOW + DUPLICATE_WINDOW + timedelta(hours=1))
    assert not store.was_alerted("other|title", NOW)


def test_old_alert_keys_are_pruned_when_saving(store):
    store.record_alert("old", NOW - DUPLICATE_WINDOW - timedelta(days=1))
    store.record_alert("new", NOW)
    assert "old" not in store.alerted_keys()
    assert store.was_alerted("new", NOW)


def test_alert_keys_do_not_disturb_company_state(store):
    baseline(store, LIST_A)
    store.record_alert("garmin|software engineer 1", NOW)
    assert store.is_baselined(LIST_A.id) and store.seen_ids(LIST_A.id) == frozenset()
