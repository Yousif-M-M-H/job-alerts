"""Staffing and training firms (SynergisticIT...) are skipped for free, before any Claude call."""
from pathlib import Path

import pytest

from job_alerts.cli import result_lines
from job_alerts.filters import BLOCKED_EMPLOYERS, is_blocked_employer
from job_alerts.models import Company, Job, JobScore, JobSummary, TitleLocationFilter
from job_alerts.pipeline import poll_company
from job_alerts.store.json_store import JsonStore

LIST = Company("newgrad", "New-grad list", "newgrad_list", {}, TitleLocationFilter(title_include=("developer",)),
               min_score=50)


class ListAdapter:
    def __init__(self, rows: dict[str, tuple[str, str]]):
        self.rows = rows  # job ID -> (employer, title)

    def list_jobs(self):
        return tuple(JobSummary(job_id, f"{emp}: {title}", "", "") for job_id, (emp, title) in self.rows.items())

    def get_job(self, summary):
        employer = self.rows[summary.id][0]
        return Job(summary.id, "newgrad", summary.title, ("Austin, TX",), "https://x.test", "text", employer=employer)


@pytest.mark.parametrize("name", [
    "SynergisticIT", "SynergisticIT Inc.", "Synergistic IT, LLC", "SYNERGISTICIT",
    # Staffing firms seen in Adzuna's first run (2026-12-06), and a training firm like SynergisticIT.
    "Actalent", "Manpower Engineering", "Mindlance", "US Tech Solutions, Inc.", "The Computer Merchant, Ltd",
    "Computer Merchant, Ltd., The", "Revature",
])
def test_blocked_employer_matches_cleaned_names(name):
    assert is_blocked_employer(name)


@pytest.mark.parametrize("name", ["Garmin", "Synergy Software", "", "Synopsys", "US Bank", "Mind Medicine"])
def test_other_employers_are_not_blocked(name):
    assert not is_blocked_employer(name)


def test_synergisticit_is_on_the_list():
    assert "SynergisticIT" in BLOCKED_EMPLOYERS


def test_blocked_employer_is_skipped_before_scoring_and_logged(tmp_path: Path):
    store = JsonStore(tmp_path / "state.json")
    scored, sent = [], []
    scorer = lambda job: scored.append(job.id) or JobScore(90, "SECRET REASON", sponsorship="yes")
    notify = lambda company, job, score: sent.append(job.id)
    poll_company(LIST, ListAdapter({}), store, scorer, notify)
    adapter = ListAdapter({"1": ("SynergisticIT", "Java Developer"), "2": ("Garmin", "Software Developer")})

    result = poll_company(LIST, adapter, store, scorer, notify)

    assert result.rejected_employer == ("1",)
    assert scored == ["2"] and sent == ["2"]
    assert "1" in store.seen_ids("newgrad")
    assert "  EMPLOYER BLOCKED 1  SynergisticIT: Java Developer" in result_lines(result)
