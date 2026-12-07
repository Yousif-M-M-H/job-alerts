"""Core data types. All frozen: pipeline steps return new values."""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

DEFAULT_MIN_SCORE = 70


@dataclass(frozen=True)
class TitleLocationFilter:
    """Cheap filter settings. Empty locations means any location."""

    title_include: tuple[str, ...] = ()
    title_exclude: tuple[str, ...] = ()
    title_always: tuple[str, ...] = ()
    locations: tuple[str, ...] = ()


@dataclass(frozen=True)
class Company:
    id: str
    name: str
    ats: str
    ats_config: dict[str, str]
    filter: TitleLocationFilter = field(default_factory=TitleLocationFilter)
    is_paused: bool = False
    min_score: int = DEFAULT_MIN_SCORE
    check_every_minutes: int = 0  # 0 = every run
    alerts_on_first_run: bool = False  # skip the baseline: score and alert jobs already listed


@dataclass(frozen=True)
class JobSummary:
    """One row from an ATS list call: enough for dedupe and the title filter."""

    id: str
    title: str
    location: str
    detail_ref: str


@dataclass(frozen=True)
class Job:
    """A fully fetched posting."""

    id: str
    company_id: str
    title: str
    locations: tuple[str, ...]
    url: str
    description_text: str
    posted_on: str = ""
    employer: str = ""  # Real company, when one source covers many (new-grad lists).


# "opt_only": OPT/CPT accepted but no later H-1B, which rules the job out like "no".
Sponsorship = Literal["no", "opt_only", "yes", "unclear"]
GradEligibility = Literal["yes", "no", "unclear"]
RULED_OUT_SPONSORSHIP = frozenset({"no", "opt_only"})


@dataclass(frozen=True)
class JobScore:
    """The quotes are the posting's own sentence, or "" when it says nothing about it."""

    score: int
    reason: str
    is_dealbreaker: bool = False
    sponsorship: Sponsorship = "unclear"
    sponsorship_quote: str = ""
    grad_eligible: GradEligibility = "unclear"
    grad_quote: str = ""

    @property
    def is_ruled_out(self) -> bool:
        """Dropped before alerting: needs citizenship/clearance, won't sponsor H-1B, or graduation/start too early."""
        return self.is_dealbreaker or self.sponsorship in RULED_OUT_SPONSORSHIP or self.grad_eligible == "no"


@dataclass(frozen=True)
class DigestEntry:
    """A passing job waiting for the daily digest. `id` is "<company id>:<job id>"."""

    id: str
    employer: str
    title: str
    url: str
    score: int
    reason: str
    sponsorship: Sponsorship
    sponsorship_quote: str
    added_at: datetime
    sent_at: datetime | None = None


@dataclass(frozen=True)
class QueueEntry:
    """A job that may be worth applying to with Simplify Autopilot. `id` is "<company id>:<job id>".

    Stored in the public state.json, so it holds no reason or quote (those come from the CV).
    Being queued submits nothing: the user approves each batch (docs/AUTO_APPLY_PLAN.md).
    """

    id: str
    posting_id: str  # Simplify posting ID: newgrad_simplify job IDs are Simplify's own
    employer: str
    title: str
    score: int
    sponsorship: Sponsorship
    added_at: datetime


@dataclass(frozen=True)
class PollResult:
    company_id: str
    total_listed: int = 0
    is_baseline: bool = False
    new_count: int = 0
    rejected_title: tuple[str, ...] = ()
    rejected_location: tuple[str, ...] = ()
    rejected_dealbreaker: tuple[str, ...] = ()
    rejected_duplicate: tuple[str, ...] = ()  # same employer + title alerted from another source
    rejected_employer: tuple[str, ...] = ()  # staffing/training firm on filters.BLOCKED_EMPLOYERS
    rejected_grad: tuple[str, ...] = ()  # graduation or start date before about June 2027
    rejected_score: tuple[tuple[str, int], ...] = ()
    digest_queued: tuple[tuple[str, int], ...] = ()  # (job ID, score) saved for the daily digest
    candidates: tuple[Job, ...] = ()
    alerted_scores: tuple[int | None, ...] = ()
    baseline_title_matches: tuple[JobSummary, ...] = ()
    failed_ids: tuple[str, ...] = ()
    titles: tuple[tuple[str, str], ...] = ()  # (job ID, title) of each new job, for the run log
