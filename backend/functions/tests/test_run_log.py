"""Run logs are public: they show job titles (public anyway) but never the scorer's reasons."""
from pathlib import Path

from job_alerts.cli import result_lines
from job_alerts.models import Company, Job, JobScore, JobSummary, PollResult, TitleLocationFilter
from job_alerts.pipeline import poll_company
from job_alerts.store.json_store import JsonStore

COMPANY = Company("sel", "SEL", "workday", {}, TitleLocationFilter(title_include=("software",)), min_score=60)


class Adapter:
    def __init__(self, titles: dict[str, str]):
        self.titles = titles

    def list_jobs(self):
        return tuple(JobSummary(job_id, title, "", "") for job_id, title in self.titles.items())

    def get_job(self, summary):
        return Job(summary.id, "sel", summary.title, ("Boise, ID",), "https://x.test", "text")


def run(tmp_path: Path, titles: dict[str, str], score: int) -> PollResult:
    store = JsonStore(tmp_path / "state.json")
    poll_company(COMPANY, Adapter({}), store, lambda job: None, lambda c, j, s: None)
    return poll_company(COMPANY, Adapter(titles), store, lambda job: JobScore(score, "SECRET REASON"),
                        lambda c, j, s: None)


def test_alerted_and_title_rejected_jobs_show_their_titles(tmp_path):
    result = run(tmp_path, {"1": "Software Engineer I", "2": "Accountant"}, score=80)
    text = "\n".join(result_lines(result))
    assert "ALERTED 1  score 80  Software Engineer I" in text
    assert "TITLE REJECTED 2  Accountant" in text
    assert "SECRET REASON" not in text


def test_below_threshold_jobs_show_their_titles(tmp_path):
    result = run(tmp_path, {"1": "Software Tester"}, score=40)
    assert "BELOW THRESHOLD 1  score 40  Software Tester" in "\n".join(result_lines(result))


def test_titles_cannot_add_log_lines_or_workflow_commands(tmp_path):
    result = run(tmp_path, {"1": "Accountant\n::error::fake\r\x1b[31m"}, score=80)
    lines = result_lines(result)
    assert not any(line.lstrip().startswith("::") for line in lines)
    assert all("\r" not in line and "\x1b" not in line for line in lines)
    assert "  TITLE REJECTED 1  Accountant ::error::fake [31m" in lines


def test_very_long_titles_are_cut(tmp_path):
    result = run(tmp_path, {"1": "Accountant " + "x" * 500}, score=80)
    assert max(len(line) for line in result_lines(result)) < 200
