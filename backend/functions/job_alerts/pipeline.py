"""One poll of one company: list, dedupe, baseline, filter, score, then alert now or save for the daily digest."""
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from .adapters.base import Adapter, AdapterError
from .duplicates import alert_key, plain_title
from .eligibility import is_candidate
from .filters import has_dealbreaker, is_blocked_employer, is_us_job, passes_location, passes_title
from .models import RULED_OUT_SPONSORSHIP, Company, DigestEntry, Job, JobScore, JobSummary, PollResult, QueueEntry
from .notify.base import Notifier, NotifyError
from .store.base import Store

logger = logging.getLogger(__name__)

# Returns None when scoring fails. The job then alerts as "not scored", so an outage can't hide it.
Scorer = Callable[[Job], JobScore | None]

# Scores from here up alert at once (sponsorship "no"/"opt_only" are already dropped); passing jobs
# below it wait for the daily digest (since 2026-12-06: alerting every job from 50 up was too noisy).
INSTANT_ALERT_SCORE = 75

# What happened to one new job.
TITLE, LOCATION, EMPLOYER, DEALBREAKER, DUPLICATE, GRAD, LOW_SCORE, ALERTED, DIGEST, FAILED = (
    "title", "location", "employer", "dealbreaker", "duplicate", "grad", "low_score", "alerted", "digest", "failed"
)
# Saved as seen right away, so a crash later in the run can't alert or score them again.
_SEEN_AT_ONCE = frozenset({LOW_SCORE, ALERTED, DIGEST})


@dataclass(frozen=True)
class _Handled:
    job_id: str
    kind: str
    job: Job | None = None
    score: JobScore | None = None


def _unique_new(summaries: tuple[JobSummary, ...], seen: frozenset[str]) -> tuple[JobSummary, ...]:
    """Keep the first row per ID. A list can repeat a job while it shifts between pages."""
    by_id: dict[str, JobSummary] = {}
    for summary in summaries:
        if summary.id not in seen and summary.id not in by_id:
            by_id[summary.id] = summary
    return tuple(by_id.values())


def _run_baseline(company: Company, summaries: tuple[JobSummary, ...], store: Store) -> PollResult:
    """First poll: record everything as seen and report title matches. Nothing alerts."""
    store.mark_baselined(company.id, (summary.id for summary in summaries))
    return PollResult(
        company_id=company.id,
        total_listed=len(summaries),
        is_baseline=True,
        baseline_title_matches=tuple(
            summary for summary in summaries if passes_title(summary.title, company.filter)
        ),
    )


def _digest_entry(company: Company, job: Job, score: JobScore, now: datetime) -> DigestEntry:
    return DigestEntry(
        id=f"{company.id}:{job.id}",
        employer=job.employer or company.name,
        title=plain_title(job),
        url=job.url,
        score=score.score,
        reason=score.reason,
        sponsorship=score.sponsorship,
        sponsorship_quote=score.sponsorship_quote,
        added_at=now,
    )


def _ruled_out_kind(score: JobScore) -> str:
    """Graduation is logged on its own only when sponsorship and the dealbreaker check passed."""
    is_sponsorship_issue = score.is_dealbreaker or score.sponsorship in RULED_OUT_SPONSORSHIP
    return DEALBREAKER if is_sponsorship_issue else GRAD


def _queue_if_candidate(company: Company, job: Job, score: JobScore | None, store: Store, now: datetime) -> None:
    """Saves an apply candidate (eligibility.py). Nothing is submitted here."""
    if not is_candidate(company, score):
        return
    store.queue_for_apply(QueueEntry(
        id=f"{company.id}:{job.id}", posting_id=job.id, employer=job.employer or company.name,
        title=plain_title(job), score=score.score, sponsorship=score.sponsorship, added_at=now,
    ))


def _route_scored(company: Company, job: Job, key: str, score: JobScore | None, store: Store,
                  notify: Notifier) -> str:
    """Drop, alert now, or save for the digest. Every path but a low score counts for the duplicate check.
    Alerted and digest jobs may also go on the apply queue."""
    now = datetime.now(timezone.utc)
    if score is not None and score.is_ruled_out:
        store.record_alert(key, now)
        return _ruled_out_kind(score)
    if score is not None and score.score < company.min_score:
        return LOW_SCORE
    if score is None or score.score >= INSTANT_ALERT_SCORE:
        notify(company, job, score)
        kind = ALERTED
    else:
        store.queue_for_digest(_digest_entry(company, job, score, now))
        kind = DIGEST
    _queue_if_candidate(company, job, score, store, now)
    store.record_alert(key, now)
    return kind


def _handle(company: Company, adapter: Adapter, store: Store, score_job: Scorer, notify: Notifier,
            summary: JobSummary) -> _Handled:
    """Free checks first (title, location, blocklist, wording, duplicates), then one Claude call."""
    if not passes_title(summary.title, company.filter):
        return _Handled(summary.id, TITLE)
    job = adapter.get_job(summary)
    if not is_us_job(job.locations) or not passes_location(job.locations, company.filter):
        return _Handled(summary.id, LOCATION)
    if is_blocked_employer(job.employer or company.name):
        return _Handled(summary.id, EMPLOYER)
    # A job skipped for clearance/citizenship/sponsorship is remembered like a sent alert, so its
    # copy from a source without the posting text (Sparksoft, 2026-12-01) doesn't alert either.
    key = alert_key(company, job)
    if has_dealbreaker(job.description_text):
        store.record_alert(key, datetime.now(timezone.utc))
        return _Handled(summary.id, DEALBREAKER)
    if store.was_alerted(key, datetime.now(timezone.utc)):
        return _Handled(summary.id, DUPLICATE)
    score = score_job(job)
    return _Handled(summary.id, _route_scored(company, job, key, score, store, notify), job, score)


def _handle_safely(company: Company, adapter: Adapter, store: Store, score_job: Scorer, notify: Notifier,
                   summary: JobSummary) -> _Handled:
    """A failed detail fetch or alert leaves the job unseen, so it retries on the next poll."""
    try:
        handled = _handle(company, adapter, store, score_job, notify, summary)
    except (AdapterError, NotifyError) as error:
        logger.warning("%s: job %s failed, will retry: %s", company.id, summary.id, error)
        return _Handled(summary.id, FAILED)
    if handled.kind in _SEEN_AT_ONCE:
        store.mark_seen(company.id, (handled.job_id,))
    return handled


def _ids(handled: tuple[_Handled, ...], kind: str) -> tuple[str, ...]:
    return tuple(item.job_id for item in handled if item.kind == kind)


def _scored(handled: tuple[_Handled, ...], kind: str) -> tuple[tuple[str, int], ...]:
    return tuple((item.job_id, item.score.score) for item in handled if item.kind == kind and item.score)


def _result(company: Company, summaries: tuple[JobSummary, ...], new_jobs: tuple[JobSummary, ...],
            handled: tuple[_Handled, ...]) -> PollResult:
    alerted = tuple(item for item in handled if item.kind == ALERTED)
    return PollResult(
        company_id=company.id,
        total_listed=len(summaries),
        new_count=len(new_jobs),
        rejected_title=_ids(handled, TITLE),
        rejected_location=_ids(handled, LOCATION),
        rejected_dealbreaker=_ids(handled, DEALBREAKER),
        rejected_duplicate=_ids(handled, DUPLICATE),
        rejected_employer=_ids(handled, EMPLOYER),
        rejected_grad=_ids(handled, GRAD),
        rejected_score=_scored(handled, LOW_SCORE),
        digest_queued=_scored(handled, DIGEST),
        candidates=tuple(item.job for item in alerted if item.job),
        alerted_scores=tuple(item.score.score if item.score else None for item in alerted),
        failed_ids=_ids(handled, FAILED),
        titles=tuple((summary.id, summary.title) for summary in new_jobs),
    )


def poll_company(company: Company, adapter: Adapter, store: Store, score_job: Scorer, notify: Notifier) -> PollResult:
    """Raises AdapterError if the list call fails, leaving stored state untouched.

    A job is marked seen only once it is fully handled, so a failed detail fetch or
    alert retries on the next poll. Sent alerts and digest entries are saved one at a time,
    so a crash partway through can't send or score them again.
    """
    summaries = adapter.list_jobs()
    if not store.is_baselined(company.id) and not company.alerts_on_first_run:
        return _run_baseline(company, summaries, store)

    new_jobs = _unique_new(summaries, store.seen_ids(company.id))
    handled = tuple(_handle_safely(company, adapter, store, score_job, notify, summary) for summary in new_jobs)
    seen_later = tuple(item.job_id for item in handled if item.kind not in _SEEN_AT_ONCE | {FAILED})
    if seen_later:
        store.mark_seen(company.id, seen_later)
    return _result(company, summaries, new_jobs, handled)
