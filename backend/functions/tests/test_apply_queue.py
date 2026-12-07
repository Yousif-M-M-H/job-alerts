"""Apply queue: Simplify-list jobs that may be worth applying to with Simplify Autopilot.

The bot only saves candidates. Checking and submitting happen later, with the user's OK
(docs/AUTO_APPLY_PLAN.md, step 3).
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from job_alerts.eligibility import APPLY_MIN_SCORE, APPLY_QUEUE_KEEP, is_candidate
from job_alerts.models import Company, Job, JobScore, JobSummary, QueueEntry, TitleLocationFilter
from job_alerts.pipeline import INSTANT_ALERT_SCORE, poll_company
from job_alerts.store.json_store import JsonStore

NOW = datetime(2026, 12, 7, 21, tzinfo=timezone.utc)
POSTING_ID = "13b3dca0-cc47-4910-95b4-b967d46c65c3"
SIMPLIFY_LIST = Company("newgrad_simplify", "New-grad list (Simplify)", "newgrad_list", {},
                        TitleLocationFilter(title_include=("software",)), min_score=50)
BOARD = Company("sel", "SEL", "workday", {}, TitleLocationFilter(title_include=("software",)), min_score=50)


class ListAdapter:
    def __init__(self, ids):
        self.ids = ids

    def list_jobs(self):
        return tuple(JobSummary(job_id, "Applied Materials: Software Engineer New Grad", "", "") for job_id in self.ids)

    def get_job(self, summary):
        return Job(summary.id, "newgrad_simplify", summary.title, ("Santa Clara, CA",), "https://x.test",
                   "text", employer="Applied Materials")


def poll_with(tmp_path: Path, score: JobScore | None, company: Company = SIMPLIFY_LIST) -> JsonStore:
    store = JsonStore(tmp_path / "state.json", "secret")
    notify = lambda company, job, s: None
    poll_company(company, ListAdapter(()), store, lambda job: score, notify)
    poll_company(company, ListAdapter((POSTING_ID,)), store, lambda job: score, notify)
    return store


def queue_entry(entry_id: str, added_at: datetime = NOW) -> QueueEntry:
    return QueueEntry(id=entry_id, posting_id=entry_id, employer="Co", title="Software Engineer", score=60,
                      sponsorship="unclear", added_at=added_at)


# --- which jobs are candidates ----------------------------------------------------------------------

@pytest.mark.parametrize("score", [APPLY_MIN_SCORE, INSTANT_ALERT_SCORE])
def test_simplify_list_job_from_the_cutoff_up_is_queued(tmp_path, score):
    store = poll_with(tmp_path, JobScore(score, "fit", sponsorship="unclear"))
    (queued,) = store.apply_queue()
    assert (queued.id, queued.posting_id, queued.employer, queued.title, queued.score, queued.sponsorship) == (
        f"newgrad_simplify:{POSTING_ID}", POSTING_ID, "Applied Materials", "Software Engineer New Grad", score,
        "unclear")


def test_job_below_the_cutoff_goes_to_the_digest_but_not_the_queue(tmp_path):
    store = poll_with(tmp_path, JobScore(APPLY_MIN_SCORE - 1, "fit"))
    assert store.apply_queue() == () and len(store.digest_entries()) == 1


def test_job_from_another_source_is_not_queued(tmp_path):
    """Only Simplify's list carries Simplify posting IDs; matching other jobs by title could apply to the wrong one."""
    assert poll_with(tmp_path, JobScore(80, "fit"), BOARD).apply_queue() == ()


@pytest.mark.parametrize("score", [
    JobScore(80, "fit", sponsorship="no"),
    JobScore(80, "fit", sponsorship="opt_only"),
    JobScore(80, "fit", is_dealbreaker=True),
    JobScore(80, "fit", grad_eligible="no"),
])
def test_ruled_out_job_is_never_queued(tmp_path, score):
    assert poll_with(tmp_path, score).apply_queue() == ()


def test_unscored_job_is_never_queued(tmp_path):
    """It still alerts ("not scored"), but nothing about its fit is known."""
    assert poll_with(tmp_path, None).apply_queue() == ()


def test_is_candidate_needs_the_simplify_list_and_a_passing_score():
    assert is_candidate(SIMPLIFY_LIST, JobScore(APPLY_MIN_SCORE, "fit"))
    assert not is_candidate(BOARD, JobScore(90, "fit"))
    assert not is_candidate(SIMPLIFY_LIST, None)


# --- store: public file, kept a week ------------------------------------------------------------------

def test_reason_and_quote_are_not_in_the_public_state_file(tmp_path):
    poll_with(tmp_path, JobScore(70, "SECRET CV REASON", sponsorship="yes", sponsorship_quote="We sponsor H-1B."))
    text = (tmp_path / "state.json").read_text()
    assert '"_queue"' in text
    assert "SECRET CV REASON" not in text and "We sponsor H-1B." not in text


def test_entries_older_than_the_keep_window_are_dropped(tmp_path):
    store = JsonStore(tmp_path / "state.json")
    store.queue_for_apply(queue_entry("old", NOW - APPLY_QUEUE_KEEP - timedelta(minutes=1)))
    store.queue_for_apply(queue_entry("new"))
    assert [entry.id for entry in store.apply_queue()] == ["new"]


def test_queueing_the_same_job_twice_keeps_one_entry(tmp_path):
    store = JsonStore(tmp_path / "state.json")
    store.queue_for_apply(queue_entry("a"))
    store.queue_for_apply(queue_entry("a"))
    assert len(store.apply_queue()) == 1


def test_empty_state_has_an_empty_queue(tmp_path):
    assert JsonStore(tmp_path / "state.json").apply_queue() == ()
