"""Structured scoring: sponsorship and graduation buckets, and the jobs they drop before alerting."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from job_alerts.cli import result_lines
from job_alerts.matching.rerank import ClaudeScorer, ScoreOutput
from job_alerts.models import Company, Job, JobScore, JobSummary, TitleLocationFilter
from job_alerts.pipeline import poll_company
from job_alerts.store.json_store import JsonStore

JOB = Job("1", "sel", "Software Engineer I", ("Boise, ID",), "https://x.test/1", "text")
COMPANY = Company("sel", "SEL", "workday", {}, TitleLocationFilter(title_include=("software",)), min_score=50)


def output(**overrides):
    fields = {
        "score": 82, "reason": " C# match. ", "dealbreaker": False,
        "sponsorship": "yes", "sponsorship_quote": " We sponsor H-1B visas. ",
        "grad_eligible": "yes", "grad_quote": " Graduating 2026-2027. ",
    }
    return SimpleNamespace(**{**fields, **overrides})


def scorer_returning(parsed, captured=None):
    def parse(**kwargs):
        if captured is not None:
            captured.update(kwargs)
        return SimpleNamespace(parsed_output=parsed, stop_reason="end_turn")

    return ClaudeScorer("cv", SimpleNamespace(messages=SimpleNamespace(parse=parse)))


def test_scorer_returns_sponsorship_and_graduation_fields():
    assert scorer_returning(output())(JOB) == JobScore(
        82, "C# match.", sponsorship="yes", sponsorship_quote="We sponsor H-1B visas.",
        grad_eligible="yes", grad_quote="Graduating 2026-2027.",
    )


def test_scorer_uses_the_structured_output_model_at_high_effort():
    captured = {}
    scorer_returning(output(), captured)(JOB)
    assert captured["output_format"] is ScoreOutput
    assert captured["output_config"] == {"effort": "high"}
    assert captured["model"] == "claude-haiku-5-5"


@pytest.mark.parametrize("field, value", [("sponsorship", "maybe"), ("grad_eligible", "probably")])
def test_output_model_rejects_unknown_buckets(field, value):
    valid = vars(output())
    with pytest.raises(ValidationError):
        ScoreOutput.model_validate({**valid, field: value})


def test_output_model_accepts_every_bucket():
    valid = vars(output())
    for sponsorship in ("no", "opt_only", "yes", "unclear"):
        for grad in ("yes", "no", "unclear"):
            ScoreOutput.model_validate({**valid, "sponsorship": sponsorship, "grad_eligible": grad})


def test_prompt_states_targets_buckets_and_graduation_rule():
    captured = {}
    scorer_returning(output(), captured)(JOB)
    system = captured["system"]
    for phrase in ("full-time", "new-grad", "junior", "associate", "C#/.NET", "React", "TypeScript", "mobile",
                   "opt_only", "unclear", "Spring 2027", "June 2027", "exact sentence"):
        assert phrase in system, phrase


def test_successful_scoring_logs_nothing(caplog):
    scorer_returning(output(reason="SECRET REASON", sponsorship_quote="SECRET QUOTE"))(JOB)
    assert caplog.text == ""


@pytest.mark.parametrize(
    "score, expected",
    [
        (JobScore(80, "r", sponsorship="no"), True),
        (JobScore(80, "r", sponsorship="opt_only"), True),
        (JobScore(80, "r", grad_eligible="no"), True),
        (JobScore(80, "r", is_dealbreaker=True), True),
        (JobScore(80, "r", sponsorship="yes", grad_eligible="yes"), False),
        (JobScore(80, "r"), False),  # unclear on both: kept, the digest asks to verify
    ],
)
def test_score_says_whether_the_job_is_ruled_out(score, expected):
    assert score.is_ruled_out is expected


class Adapter:
    def __init__(self, ids):
        self.ids = ids

    def list_jobs(self):
        return tuple(JobSummary(job_id, "Software Engineer I", "", "") for job_id in self.ids)

    def get_job(self, summary):
        return Job(summary.id, "sel", summary.title, ("Boise, ID",), f"https://x.test/{summary.id}", "text")


def poll_with(tmp_path: Path, score: JobScore):
    store = JsonStore(tmp_path / "state.json")
    sent = []
    notify = lambda company, job, s: sent.append(job.id)
    poll_company(COMPANY, Adapter(()), store, lambda job: score, notify)
    result = poll_company(COMPANY, Adapter(("1",)), store, lambda job: score, notify)
    return result, sent, store


@pytest.mark.parametrize("sponsorship", ["no", "opt_only"])
def test_no_future_sponsorship_drops_the_job(tmp_path, sponsorship):
    result, sent, store = poll_with(tmp_path, JobScore(95, "great", sponsorship=sponsorship))
    assert sent == [] and result.rejected_dealbreaker == ("1",)
    assert store.digest_entries() == ()
    assert "1" in store.seen_ids("sel")


def test_graduation_too_early_drops_the_job_and_logs_it(tmp_path):
    result, sent, store = poll_with(tmp_path, JobScore(95, "great", sponsorship="yes", grad_eligible="no"))
    assert sent == [] and result.rejected_grad == ("1",)
    assert store.digest_entries() == ()
    assert "  GRAD DATE REJECTED 1  Software Engineer I" in result_lines(result)


def test_scorer_dealbreaker_still_drops_the_job(tmp_path):
    result, sent, _ = poll_with(tmp_path, JobScore(95, "great", is_dealbreaker=True, sponsorship="yes"))
    assert sent == [] and result.rejected_dealbreaker == ("1",)
