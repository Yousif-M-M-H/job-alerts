"""Daily digest: passing jobs wait in state and go out once a day; strong ones still alert at once."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from job_alerts.cli import report_health, result_lines
from job_alerts.digest import (
    DIGEST_KEEP, NEEDS_VERIFICATION_LIMIT, TOP_MATCHES_LIMIT, format_digest, select_digest, send_daily_digest,
)
from job_alerts.duplicates import alert_key
from job_alerts.health import is_daily_due, scoring_status
from job_alerts.models import Company, DigestEntry, Job, JobScore, JobSummary, PollResult, TitleLocationFilter
from job_alerts.notify.base import NotifyError
from job_alerts.pipeline import INSTANT_ALERT_SCORE, poll_company
from job_alerts.store.json_store import JsonStore

NOW = datetime(2026, 12, 6, 14, tzinfo=timezone.utc)
SECRET = "test-digest-secret"
COMPANY = Company("sel", "SEL", "workday", {}, TitleLocationFilter(title_include=("software",)), min_score=50)


def entry(entry_id: str, score: int, sponsorship: str = "unclear", quote: str = "", **overrides) -> DigestEntry:
    fields = dict(
        id=entry_id, employer=f"Co{entry_id}", title=f"Software Engineer {entry_id}", url=f"https://x.test/{entry_id}",
        score=score, reason=f"Reason {entry_id}.", sponsorship=sponsorship, sponsorship_quote=quote, added_at=NOW,
    )
    return DigestEntry(**{**fields, **overrides})


# --- pipeline: what goes to the digest, what alerts at once ---------------------------------------

class Adapter:
    def __init__(self, ids):
        self.ids = ids

    def list_jobs(self):
        return tuple(JobSummary(job_id, "Software Engineer I", "", "") for job_id in self.ids)

    def get_job(self, summary):
        return Job(summary.id, "sel", summary.title, ("Boise, ID",), f"https://x.test/{summary.id}", "text")


def poll_with(tmp_path: Path, score: JobScore | None):
    store = JsonStore(tmp_path / "state.json", SECRET)
    sent = []
    notify = lambda company, job, s: sent.append(job.id)
    poll_company(COMPANY, Adapter(()), store, lambda job: score, notify)
    result = poll_company(COMPANY, Adapter(("1",)), store, lambda job: score, notify)
    return result, sent, store


def test_passing_job_below_instant_score_waits_for_the_digest(tmp_path):
    score = JobScore(60, "C# fit.", sponsorship="unclear", sponsorship_quote="")
    result, sent, store = poll_with(tmp_path, score)
    assert sent == [] and result.candidates == ()
    assert result.digest_queued == (("1", 60),)
    (queued,) = store.digest_entries()
    assert (queued.id, queued.employer, queued.title, queued.score, queued.reason) == (
        "sel:1", "SEL", "Software Engineer I", 60, "C# fit.")
    assert queued.sent_at is None
    assert "1" in store.seen_ids("sel")
    assert "  DIGEST 1  score 60  Software Engineer I" in result_lines(result)
    assert "C# fit." not in "\n".join(result_lines(result))


def test_digest_job_counts_for_the_duplicate_check(tmp_path):
    _, _, store = poll_with(tmp_path, JobScore(60, "fit", sponsorship="yes"))
    job = Job("1", "sel", "Software Engineer I", (), "", "")
    assert store.was_alerted(alert_key(COMPANY, job), datetime.now(timezone.utc))


@pytest.mark.parametrize("sponsorship", ["yes", "unclear"])
def test_strong_job_still_alerts_instantly(tmp_path, sponsorship):
    result, sent, store = poll_with(tmp_path, JobScore(INSTANT_ALERT_SCORE, "fit", sponsorship=sponsorship))
    assert sent == ["1"] and store.digest_entries() == ()
    assert result.digest_queued == ()


def test_job_just_below_instant_score_goes_to_the_digest(tmp_path):
    _, sent, store = poll_with(tmp_path, JobScore(INSTANT_ALERT_SCORE - 1, "fit", sponsorship="yes"))
    assert sent == [] and len(store.digest_entries()) == 1


def test_job_below_company_min_score_goes_nowhere(tmp_path):
    result, sent, store = poll_with(tmp_path, JobScore(COMPANY.min_score - 1, "weak", sponsorship="yes"))
    assert sent == [] and store.digest_entries() == ()
    assert result.rejected_score == (("1", COMPANY.min_score - 1),)


def test_unscored_job_still_alerts_instantly(tmp_path):
    _, sent, store = poll_with(tmp_path, None)
    assert sent == ["1"] and store.digest_entries() == ()


def test_digest_scores_count_as_scoring_working():
    assert scoring_status((PollResult("sel", digest_queued=(("1", 60),)),)).has_success


# --- store: kept a week, sealed text, marked sent ---------------------------------------------------

def test_reason_and_quote_are_sealed_in_the_public_state_file(tmp_path):
    store = JsonStore(tmp_path / "state.json", SECRET)
    store.queue_for_digest(entry("a", 60, "yes", quote="We sponsor H-1B.", reason="SECRET CV REASON"))
    text = (tmp_path / "state.json").read_text()
    assert "SECRET CV REASON" not in text and "We sponsor H-1B." not in text
    (stored,) = store.digest_entries()
    assert stored.reason == "SECRET CV REASON" and stored.sponsorship_quote == "We sponsor H-1B."


def test_without_a_secret_reason_and_quote_are_not_stored(tmp_path):
    store = JsonStore(tmp_path / "state.json")
    store.queue_for_digest(entry("a", 60, "yes", quote="We sponsor H-1B.", reason="SECRET CV REASON"))
    (stored,) = store.digest_entries()
    assert stored.reason == "" and stored.sponsorship_quote == ""
    assert "SECRET CV REASON" not in (tmp_path / "state.json").read_text()


def test_wrong_secret_reads_blank_text_instead_of_failing(tmp_path):
    JsonStore(tmp_path / "state.json", SECRET).queue_for_digest(entry("a", 60, reason="hidden"))
    (stored,) = JsonStore(tmp_path / "state.json", "rotated-token").digest_entries()
    assert stored.reason == "" and stored.score == 60


def test_entries_older_than_a_week_are_dropped(tmp_path):
    store = JsonStore(tmp_path / "state.json", SECRET)
    store.queue_for_digest(entry("old", 60, added_at=NOW - DIGEST_KEEP - timedelta(hours=1)))
    store.queue_for_digest(entry("new", 60))
    assert [e.id for e in store.digest_entries()] == ["new"]


def test_queueing_the_same_job_twice_keeps_one_entry(tmp_path):
    store = JsonStore(tmp_path / "state.json", SECRET)
    store.queue_for_digest(entry("a", 60))
    store.queue_for_digest(entry("a", 70))
    assert [(e.id, e.score) for e in store.digest_entries()] == [("a", 70)]


def test_mark_sent_records_the_time(tmp_path):
    store = JsonStore(tmp_path / "state.json", SECRET)
    store.queue_for_digest(entry("a", 60))
    store.queue_for_digest(entry("b", 60))
    store.mark_digest_sent(("a",), NOW)
    sent = {e.id: e.sent_at for e in store.digest_entries()}
    assert sent == {"a": NOW, "b": None}
    assert "_digest" in json.loads((tmp_path / "state.json").read_text())


# --- selection and message --------------------------------------------------------------------------

def test_top_matches_put_sponsorship_yes_first_then_score():
    entries = (entry("1", 90), entry("2", 60, "yes"), entry("3", 70, "yes"), entry("4", 80))
    selection = select_digest(entries, NOW)
    assert [e.id for e in selection.top] == ["3", "2", "1", "4"]
    assert selection.verify == ()


def test_lists_are_capped_and_never_overlap():
    entries = tuple(entry(str(i), 50 + i, "yes" if i < 3 else "unclear") for i in range(14))
    selection = select_digest(entries, NOW)
    assert len(selection.top) == TOP_MATCHES_LIMIT and len(selection.verify) == NEEDS_VERIFICATION_LIMIT
    assert [e.id for e in selection.top] == ["2", "1", "0", "13", "12"]
    assert [e.id for e in selection.verify] == ["11", "10", "9", "8", "7"]
    assert all(e.sponsorship == "unclear" for e in selection.verify)


def test_sent_and_expired_entries_are_not_selected():
    entries = (entry("sent", 90, sent_at=NOW - timedelta(days=1)),
               entry("old", 90, added_at=NOW - DIGEST_KEEP - timedelta(hours=1)), entry("fresh", 55))
    selection = select_digest(entries, NOW)
    assert [e.id for e in (*selection.top, *selection.verify)] == ["fresh"]


def test_message_lines_have_score_company_title_reason_sponsorship_h1b_and_link():
    selection = select_digest((entry("1", 72, "yes", quote="We sponsor H-1B visas."), entry("2", 61)), NOW)
    text = format_digest(selection, lambda employer: f"H-1B: tag for {employer}")
    assert "Top matches" in text
    assert "72 · Co1: Software Engineer 1" in text
    assert "Reason 1." in text and '"We sponsor H-1B visas."' in text
    assert "H-1B: tag for Co1" in text and "https://x.test/1" in text
    assert "61 · Co2: Software Engineer 2" in text and "Sponsorship not mentioned" in text


def test_needs_verification_section_lists_unclear_jobs():
    entries = tuple(entry(str(i), 60 + i, "unclear") for i in range(7))
    text = format_digest(select_digest(entries, NOW), lambda employer: "")
    assert "Needs verification" in text
    assert text.index("Top matches") < text.index("Needs verification")


def test_empty_digest_has_no_message():
    assert format_digest(select_digest((), NOW), lambda employer: "") == ""


def test_digest_is_sent_once_and_never_repeats(tmp_path):
    store = JsonStore(tmp_path / "state.json", SECRET)
    store.queue_for_digest(entry("a", 60, "yes"))
    sent: list[str] = []
    assert send_daily_digest(store, sent.append, lambda employer: "", NOW) == ("a",)
    assert send_daily_digest(store, sent.append, lambda employer: "", NOW + timedelta(days=1)) == ()
    assert len(sent) == 1 and "Coa: Software Engineer a" in sent[0]


def test_failed_send_leaves_entries_for_the_next_day(tmp_path):
    store = JsonStore(tmp_path / "state.json", SECRET)
    store.queue_for_digest(entry("a", 60, "yes"))

    def fail(text):
        raise NotifyError("down")

    with pytest.raises(NotifyError):
        send_daily_digest(store, fail, lambda employer: "", NOW)
    assert store.digest_entries()[0].sent_at is None


# --- timing: same moment as the daily "still running" message --------------------------------------

@pytest.mark.parametrize(
    "last_sent, now, expected",
    [
        ("", NOW.replace(hour=2), True),
        ("2026-12-05", NOW.replace(hour=12), False),
        ("2026-12-05", NOW.replace(hour=13), True),
        ("2026-12-06", NOW.replace(hour=20), False),
    ],
)
def test_daily_timing(last_sent, now, expected):
    assert is_daily_due(last_sent, now) is expected


class FakeNotifier:
    def __init__(self):
        self.texts: list[str] = []

    def send_text(self, text: str) -> None:
        self.texts.append(text)


def test_digest_goes_out_with_the_daily_message(tmp_path):
    store = JsonStore(tmp_path / "state.json", SECRET)
    store.queue_for_digest(entry("a", 60, "yes", added_at=datetime.now(timezone.utc)))
    notifier = FakeNotifier()
    health = {"lastDailyMessage": "2000-01-01"}
    report_health(tmp_path / "health.json", health, {}, (), frozenset(), notifier, 1, store, lambda e: "")
    assert any("Top matches" in text for text in notifier.texts)
    assert any("still running" in text for text in notifier.texts)


def test_no_digest_when_the_daily_message_is_not_due(tmp_path):
    store = JsonStore(tmp_path / "state.json", SECRET)
    store.queue_for_digest(entry("a", 60, "yes", added_at=datetime.now(timezone.utc)))
    notifier = FakeNotifier()
    health = {"lastDailyMessage": datetime.now(timezone.utc).date().isoformat()}
    report_health(tmp_path / "health.json", health, {}, (), frozenset(), notifier, 1, store, lambda e: "")
    assert notifier.texts == []
    assert store.digest_entries()[0].sent_at is None


def test_instant_alert_shows_the_sponsorship_wording():
    from job_alerts.notify.telegram import format_alert

    job = Job("1", "sel", "Firmware Engineer", ("Boise, ID",), "https://x.test/1", "text")
    quoted = format_alert(COMPANY, job, JobScore(88, "Strong C#.", sponsorship="yes", sponsorship_quote="We sponsor H-1B."))
    assert 'Sponsorship: "We sponsor H-1B."' in quoted
    assert "Sponsorship not mentioned" in format_alert(COMPANY, job, JobScore(80, "ok"))
    assert "Sponsorship" not in format_alert(COMPANY, job, None)


def test_failed_digest_send_retries_next_run_with_health_unsaved(tmp_path):
    store = JsonStore(tmp_path / "state.json", SECRET)
    store.queue_for_digest(entry("a", 60, "yes", added_at=datetime.now(timezone.utc)))

    class DownNotifier:
        def send_text(self, text):
            raise NotifyError("down")

    health = {"lastDailyMessage": "2000-01-01"}
    report_health(tmp_path / "health.json", health, {}, (), frozenset(), DownNotifier(), 1, store, lambda e: "")
    assert not (tmp_path / "health.json").exists()
    assert store.digest_entries()[0].sent_at is None
