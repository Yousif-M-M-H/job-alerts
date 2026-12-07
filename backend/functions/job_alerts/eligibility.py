"""Which scored jobs go on the apply queue for Simplify Autopilot.

The bot only saves candidates. The /apply-list routine then checks each one with Simplify (still listed,
Autopilot supported, not already applied, posting wording) and submits only after the user's OK.
See docs/AUTO_APPLY_PLAN.md.
"""
from datetime import timedelta

from .models import Company, JobScore

# Only this source's job IDs are Simplify posting IDs (checked 2026-12-07 on 2 submitted jobs).
# Other sources would need a title match, which could apply to the wrong posting.
APPLY_SOURCES = frozenset({"newgrad_simplify"})
# None of the 22 matches from 2026-12-04..07 reached 75, so the instant-alert score would queue nothing.
APPLY_MIN_SCORE = 60
APPLY_QUEUE_KEEP = timedelta(days=7)  # postings close; older entries are dropped


def is_candidate(company: Company, score: JobScore | None) -> bool:
    """Unscored jobs never qualify: nothing about their fit or sponsorship is known."""
    return (
        company.id in APPLY_SOURCES
        and score is not None
        and not score.is_ruled_out
        and score.score >= APPLY_MIN_SCORE
    )
