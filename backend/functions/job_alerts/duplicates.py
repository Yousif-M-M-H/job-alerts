"""Spot the same job coming from more than one source, so it alerts once.

Two new-grad lists often carry the same posting, and a list can repeat a job from a company
board we watch. Each source has its own job IDs, so the match is by employer and title instead:
cleaned names ("Garmin Ltd." = "Garmin") and titles with case and punctuation dropped.
Location is left out because the sources write it differently ("Olathe, KS" / "Olathe, Kansas");
so the same title at one employer in two cities alerts once, which is fine for applying.
"""
import re
from datetime import timedelta

from .h1b import normalize_employer
from .models import Company, Job

DUPLICATE_WINDOW = timedelta(days=30)  # also skips reposts of a job alerted in the last month
_PARENTHESES = re.compile(r"\([^)]*\)")
_NON_WORD = re.compile(r"[^a-z0-9]+")


def _plain_title(job: Job) -> str:
    """List titles carry the employer ("Garmin: Software Engineer 1"); board titles don't."""
    prefix = f"{job.employer}: "
    return job.title[len(prefix):] if job.employer and job.title.startswith(prefix) else job.title


def alert_key(company: Company, job: Job) -> str:
    employer = normalize_employer(_PARENTHESES.sub(" ", job.employer or company.name))
    title = " ".join(_NON_WORD.sub(" ", _plain_title(job).lower()).split())
    return f"{employer.lower()}|{title}"
