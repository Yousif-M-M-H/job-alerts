"""Daily digest: one Telegram message a day with the best passing jobs, instead of one alert per job.

Jobs scoring INSTANT_ALERT_SCORE (pipeline.py) or more still alert at once. Each job appears in one
digest only; entries are kept DIGEST_KEEP, so a job not shown within a week is dropped.
"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .models import DigestEntry

if TYPE_CHECKING:
    from .store.base import Store

DIGEST_KEEP = timedelta(days=7)
TOP_MATCHES_LIMIT = 5
NEEDS_VERIFICATION_LIMIT = 5
MAX_QUOTE_CHARS = 200  # one sentence; keeps ten jobs well under Telegram's 4,096-character limit


@dataclass(frozen=True)
class DigestSelection:
    top: tuple[DigestEntry, ...] = ()
    verify: tuple[DigestEntry, ...] = ()

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(entry.id for entry in (*self.top, *self.verify))


def _is_pending(entry: DigestEntry, now: datetime) -> bool:
    return entry.sent_at is None and now - entry.added_at <= DIGEST_KEEP


def select_digest(entries: tuple[DigestEntry, ...], now: datetime) -> DigestSelection:
    """Top matches: sponsorship "yes" first, then by score. Needs verification: the next "unclear" ones."""
    pending = tuple(entry for entry in entries if _is_pending(entry, now))
    ranked = sorted(pending, key=lambda entry: (entry.sponsorship != "yes", -entry.score))
    top = tuple(ranked[:TOP_MATCHES_LIMIT])
    rest = sorted((e for e in ranked[TOP_MATCHES_LIMIT:] if e.sponsorship == "unclear"), key=lambda e: -e.score)
    return DigestSelection(top=top, verify=tuple(rest[:NEEDS_VERIFICATION_LIMIT]))


def sponsorship_line(sponsorship: str, quote: str) -> str:
    """The posting's own sentence when there is one; used by instant alerts too."""
    one_line = " ".join(quote.split())
    if one_line:
        cut = one_line if len(one_line) <= MAX_QUOTE_CHARS else one_line[: MAX_QUOTE_CHARS - 3] + "..."
        return f'Sponsorship: "{cut}"'
    return "Sponsorship not mentioned" if sponsorship == "unclear" else f"Sponsorship: {sponsorship}"


def _format_entry(entry: DigestEntry, describe_h1b: Callable[[str], str]) -> str:
    lines = (
        f"{entry.score} · {entry.employer}: {entry.title}",
        entry.reason,
        sponsorship_line(entry.sponsorship, entry.sponsorship_quote),
        describe_h1b(entry.employer),
        entry.url,
    )
    return "\n".join(line for line in lines if line)


def _section(heading: str, entries: tuple[DigestEntry, ...], describe_h1b: Callable[[str], str]) -> str:
    return "\n\n".join((heading, *(_format_entry(entry, describe_h1b) for entry in entries)))


def format_digest(selection: DigestSelection, describe_h1b: Callable[[str], str]) -> str:
    """Plain text (no Telegram parse mode, so titles need no escaping). "" when there is nothing to send."""
    sections = tuple(
        _section(heading, entries, describe_h1b)
        for heading, entries in (("⭐ Top matches", selection.top), ("🔎 Needs verification", selection.verify))
        if entries
    )
    return "\n\n".join(("📬 Daily job digest", *sections)) if sections else ""


def send_daily_digest(store: "Store", send_text: Callable[[str], None], describe_h1b: Callable[[str], str],
                      now: datetime) -> tuple[str, ...]:
    """Sends one message and marks its jobs sent. A failed send raises NotifyError and marks nothing."""
    selection = select_digest(store.digest_entries(), now)
    text = format_digest(selection, describe_h1b)
    if not text:
        return ()
    send_text(text)
    store.mark_digest_sent(selection.ids, now)
    return selection.ids
