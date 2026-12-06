"""Poll once and alert: python -m job_alerts.cli [--company sel]

Needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in the environment.
"""
import argparse
import json
import logging
import os
import re
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from .adapters.base import AdapterError, RateLimitedError
from .adapters.registry import build_adapter
from .config import ConfigError, parse_companies
from .digest import send_daily_digest
from .h1b import H1bLookup
from .health import evaluate, is_daily_due, is_due, load_health, save_health, scoring_status
from .matching.rerank import ClaudeScorer
from .models import Company, PollResult
from .notify.base import NotifyError
from .notify.telegram import TelegramNotifier
from .pipeline import Scorer, poll_company
from .store.base import Store
from .store.json_store import JsonStore

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "companies.json"
DEFAULT_STATE = ROOT / "state.json"
DEFAULT_HEALTH = ROOT / "health.json"
H1B_SPONSORS = ROOT / "h1b_sponsors.json"  # built by scripts/build_h1b.py
# Workday boards are paced (5 s per request), so a run checks only a few of them. Ones not reached
# stay due and go first next run, so all 13 Workday boards are covered within their 2-hour interval.
MAX_BOARDS_PER_RUN = {"workday": 3}


MAX_LOGGED_TITLE = 120
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def _safe_title(title: str) -> str:
    """Titles come from outside (anyone can edit the community lists): one line, no control
    characters, so a title can't fake log lines or GitHub workflow commands ("::error::")."""
    one_line = " ".join(_CONTROL_CHARS.sub(" ", title).split())
    return one_line if len(one_line) <= MAX_LOGGED_TITLE else one_line[: MAX_LOGGED_TITLE - 3] + "..."


def result_lines(result: PollResult) -> tuple[str, ...]:
    """Workflow logs are public: IDs, scores and job titles, never the scorer's reason."""
    if result.is_baseline:
        return (f"  BASELINE: all marked seen, nothing alerted. {len(result.baseline_title_matches)} pass the title filter.",)
    title = dict(result.titles)
    named = lambda job_id: f"{job_id}  {_safe_title(title.get(job_id, ''))}".rstrip()
    summary = (
        f"  new {result.new_count}, alerted {len(result.candidates)}, digest {len(result.digest_queued)}, "
        f"rejected by title "
        f"{len(result.rejected_title)}, by location {len(result.rejected_location)}, "
        f"by clearance/sponsorship {len(result.rejected_dealbreaker)}, "
        f"duplicate {len(result.rejected_duplicate)}, blocked employer {len(result.rejected_employer)}, "
        f"by graduation date {len(result.rejected_grad)}, by score {len(result.rejected_score)}, "
        f"failed {len(result.failed_ids)}"
    )
    alerted = tuple(
        f"  ALERTED {job.id}  score {'none' if score is None else score}  {_safe_title(job.title)}"
        for job, score in zip(result.candidates, result.alerted_scores)
    )
    scored = tuple(
        f"  {label} {job_id}  score {score}  {_safe_title(title.get(job_id, ''))}".rstrip()
        for label, pairs in (("DIGEST", result.digest_queued), ("BELOW THRESHOLD", result.rejected_score))
        for job_id, score in pairs
    )
    rejected = tuple(
        f"  {label} {named(job_id)}"
        for label, ids in (
            ("DUPLICATE", result.rejected_duplicate),
            ("CLEARANCE/SPONSORSHIP", result.rejected_dealbreaker),
            ("GRAD DATE REJECTED", result.rejected_grad),
            ("EMPLOYER BLOCKED", result.rejected_employer),
            ("LOCATION REJECTED", result.rejected_location),
            ("TITLE REJECTED", result.rejected_title),
        )
        for job_id in ids
    )
    return (summary, *alerted, *scored, *rejected)


def _print_result(result: PollResult) -> None:
    print(f"\n{result.company_id}: {result.total_listed} open jobs")
    for line in result_lines(result):
        print(line)


def _build_scorer() -> Scorer:
    """Without credentials, alerts still go out, marked "not scored"."""
    cv_text = os.environ.get("CV_TEXT", "")
    if not cv_text.strip() or not os.environ.get("ANTHROPIC_API_KEY"):
        print("WARNING: CV_TEXT or ANTHROPIC_API_KEY missing, alerts will not be scored.", file=sys.stderr)
        return lambda job: None
    return ClaudeScorer(cv_text)


def main() -> int:
    parser = argparse.ArgumentParser(description="Poll company career pages once.")
    parser.add_argument("--company", help="only this company id")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--health", type=Path, default=DEFAULT_HEALTH)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    logging.getLogger("job_alerts.adapters.adzuna").setLevel(logging.INFO)  # per-query counts

    token, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set.", file=sys.stderr)
        return 2
    sponsors = H1bLookup.from_file(H1B_SPONSORS)
    notify = TelegramNotifier(token, chat_id, sponsors)

    try:
        companies = parse_companies(json.loads(args.config.read_text(encoding="utf-8")))
    except (OSError, ValueError, ConfigError) as error:
        print(f"Bad config {args.config}: {error}", file=sys.stderr)
        return 2

    selected = [c for c in companies if not c.is_paused and args.company in (None, c.id)]
    if not selected:
        print("No matching unpaused company.", file=sys.stderr)
        return 2

    # An explicit --company always runs; otherwise companies with checkEveryMinutes wait their turn.
    now = datetime.now(timezone.utc)
    health = load_health(args.health)
    due = [c for c in selected if args.company or is_due(c, health, now)]
    for company in selected:
        if company not in due:
            print(f"\n{company.id}: skipped, checked less than {company.check_every_minutes} min ago")
    if not args.company:
        due, deferred = cap_per_ats(due, MAX_BOARDS_PER_RUN)
        for company in deferred:
            print(f"\n{company.id}: waiting, at most {MAX_BOARDS_PER_RUN[company.ats]} {company.ats} boards per run")

    # The bot token seals the digest's reasons in the public state file (store/sealing.py).
    store = JsonStore(args.state, secret=token)
    score_job = _build_scorer()
    outcomes, results, rate_limited = poll_all(
        due, lambda company: poll_company(company, build_adapter(company), store, score_job, notify)
    )
    new_warned = report_health(
        args.health, health, outcomes, results, rate_limited, notify, len(selected), store, sponsors.describe
    )
    return exit_code(health.get("warned", []), new_warned)


def cap_per_ats(
    companies: list[Company], caps: dict[str, int]
) -> tuple[list[Company], list[Company]]:
    """Keep the first `caps[ats]` companies of each capped job system; the rest wait for a later run."""
    counts: dict[str, int] = {}
    kept: list[Company] = []
    deferred: list[Company] = []
    for company in companies:
        counts = {**counts, company.ats: counts.get(company.ats, 0) + 1}
        is_over = company.ats in caps and counts[company.ats] > caps[company.ats]
        (deferred if is_over else kept).append(company)
    return kept, deferred


def poll_all(
    companies: list[Company], poll_one: Callable[[Company], PollResult]
) -> tuple[dict[str, bool], tuple[PollResult, ...], frozenset[str]]:
    """Poll each company. One company failing must not stop the others.
    Returns outcomes, results, and the companies that got a 429 (health waits longer to warn about those).

    After a 429, the other boards on the same job system (e.g. every Workday board) are skipped
    for this run: they share the rate limit, so asking again only keeps us blocked longer.
    Skipped boards get no outcome: they weren't checked, so they stay due and go first next run
    (counting them as failures sent most of the 2026-12-01 warnings).
    """
    outcomes: dict[str, bool] = {}
    results: list[PollResult] = []
    rate_limited_ats: set[str] = set()
    rate_limited: set[str] = set()
    for company in companies:
        if company.ats in rate_limited_ats:
            print(f"\n{company.id}: RATE LIMITED, skipped: {company.ats} already returned 429 this run", file=sys.stderr)
            continue
        try:
            result = poll_one(company)
        except RateLimitedError as error:
            print(f"\n{company.id}: RATE LIMITED, will retry next run: {error}", file=sys.stderr)
            rate_limited_ats = rate_limited_ats | {company.ats}
            rate_limited = rate_limited | {company.id}
            outcomes[company.id] = False
            continue
        except AdapterError as error:
            print(f"\n{company.id}: FAILED: {error}", file=sys.stderr)
            outcomes[company.id] = False
            continue
        _print_result(result)
        results.append(result)
        outcomes[company.id] = not result.failed_ids
    return outcomes, tuple(results), frozenset(rate_limited)


def exit_code(old_warned: list[str], new_warned: list[str]) -> int:
    """1 only on a run that sends a new 'not working' warning, so red runs match Telegram.

    Boards blip often (timeouts, 5xx, rate limits); those stay green and are still logged.
    """
    return 1 if set(new_warned) - set(old_warned) else 0


def report_health(
    path: Path, health: dict, outcomes: dict[str, bool], results: tuple[PollResult, ...],
    rate_limited: frozenset[str], notify: TelegramNotifier, board_count: int,
    store: Store, describe_h1b: Callable[[str], str],
) -> list[str]:
    """Sends the daily digest (when the daily message is due), then the health messages.
    Saves new health only once its messages are sent, so a failed send retries next run.
    Returns the companies now warned about."""
    now = datetime.now(timezone.utc)
    new_health, messages = evaluate(health, outcomes, scoring_status(results), now, board_count, rate_limited)
    try:
        if is_daily_due(health.get("lastDailyMessage", ""), now):
            sent = send_daily_digest(store, notify.send_text, describe_h1b, now)
            print(f"\nDaily digest: {len(sent)} jobs sent")
        for message in messages:
            notify.send_text(message)
    except NotifyError as error:
        print(f"Daily digest or health message not sent, will retry: {error}", file=sys.stderr)
        return new_health["warned"]
    save_health(path, new_health)
    return new_health["warned"]


if __name__ == "__main__":
    sys.exit(main())
