"""Local state file for the CLI. Writes are atomic, so a crash can't corrupt it."""
import json
import os
from dataclasses import replace
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..digest import DIGEST_KEEP
from ..duplicates import DUPLICATE_WINDOW
from ..eligibility import APPLY_QUEUE_KEEP
from ..models import DigestEntry, QueueEntry
from .sealing import Sealer

EMPTY_COMPANY: dict[str, Any] = {"baselined": False, "seen": []}
ALERTED_KEY = "_alerted"  # {alert_key: ISO time sent}; company IDs never start with "_"
DIGEST_KEY = "_digest"  # [entry]; reason and quote sealed (sealing.py), since the file is public
QUEUE_KEY = "_queue"  # [entry]; apply candidates (eligibility.py), no CV-derived text


def _queue_to_json(entry: QueueEntry) -> dict[str, Any]:
    return {
        "id": entry.id, "postingId": entry.posting_id, "employer": entry.employer, "title": entry.title,
        "score": entry.score, "sponsorship": entry.sponsorship, "addedAt": entry.added_at.isoformat(),
    }


def _queue_from_json(raw: dict[str, Any]) -> QueueEntry:
    return QueueEntry(
        id=raw["id"], posting_id=raw["postingId"], employer=raw["employer"], title=raw["title"],
        score=int(raw["score"]), sponsorship=raw["sponsorship"], added_at=datetime.fromisoformat(raw["addedAt"]),
    )


def _entry_to_json(entry: DigestEntry, sealer: Sealer) -> dict[str, Any]:
    return {
        "id": entry.id, "employer": entry.employer, "title": entry.title, "url": entry.url, "score": entry.score,
        "reason": sealer.seal(entry.reason), "sponsorship": entry.sponsorship,
        "sponsorshipQuote": sealer.seal(entry.sponsorship_quote), "addedAt": entry.added_at.isoformat(),
        "sentAt": entry.sent_at.isoformat() if entry.sent_at else None,
    }


def _entry_from_json(raw: dict[str, Any], sealer: Sealer) -> DigestEntry:
    return DigestEntry(
        id=raw["id"], employer=raw["employer"], title=raw["title"], url=raw["url"], score=int(raw["score"]),
        reason=sealer.open(raw.get("reason", "")), sponsorship=raw["sponsorship"],
        sponsorship_quote=sealer.open(raw.get("sponsorshipQuote", "")),
        added_at=datetime.fromisoformat(raw["addedAt"]),
        sent_at=datetime.fromisoformat(raw["sentAt"]) if raw.get("sentAt") else None,
    )


class JsonStore:
    def __init__(self, path: Path, secret: str = "") -> None:
        """`secret` seals digest text; without it the reason and quote are not stored."""
        self._path = path
        self._sealer = Sealer(secret)

    def _load(self) -> dict[str, Any]:
        if not self._path.exists():
            return {}
        with self._path.open(encoding="utf-8") as file:
            return json.load(file)

    def _company(self, company_id: str) -> dict[str, Any]:
        return self._load().get(company_id, EMPTY_COMPANY)

    def _save_entry(self, key: str, value: Any) -> None:
        state = {**self._load(), key: value}
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._path.with_suffix(".tmp")
        with temp_path.open("w", encoding="utf-8") as file:
            json.dump(state, file, indent=1, sort_keys=True)
        os.replace(temp_path, self._path)

    def is_baselined(self, company_id: str) -> bool:
        return bool(self._company(company_id)["baselined"])

    def seen_ids(self, company_id: str) -> frozenset[str]:
        return frozenset(self._company(company_id)["seen"])

    def mark_seen(self, company_id: str, job_ids: Iterable[str]) -> None:
        company = self._company(company_id)
        seen = sorted({*company["seen"], *job_ids})
        self._save_entry(company_id, {**company, "seen": seen})

    def mark_baselined(self, company_id: str, job_ids: Iterable[str]) -> None:
        self._save_entry(company_id, {"baselined": True, "seen": sorted(set(job_ids))})

    def alerted_keys(self) -> dict[str, datetime]:
        return {key: datetime.fromisoformat(at) for key, at in self._load().get(ALERTED_KEY, {}).items()}

    def was_alerted(self, key: str, now: datetime) -> bool:
        sent_at = self.alerted_keys().get(key)
        return sent_at is not None and now - sent_at <= DUPLICATE_WINDOW

    def record_alert(self, key: str, at: datetime) -> None:
        """Keys older than the window are dropped here, so the file stays small."""
        kept = {k: t.isoformat() for k, t in self.alerted_keys().items() if at - t <= DUPLICATE_WINDOW}
        self._save_entry(ALERTED_KEY, {**kept, key: at.isoformat()})

    def digest_entries(self) -> tuple[DigestEntry, ...]:
        return tuple(_entry_from_json(raw, self._sealer) for raw in self._load().get(DIGEST_KEY, []))

    def _save_digest(self, entries: tuple[DigestEntry, ...], now: datetime) -> None:
        """Entries older than DIGEST_KEEP are dropped here, so the file stays small."""
        kept = tuple(entry for entry in entries if now - entry.added_at <= DIGEST_KEEP)
        self._save_entry(DIGEST_KEY, [_entry_to_json(entry, self._sealer) for entry in kept])

    def queue_for_digest(self, entry: DigestEntry) -> None:
        others = tuple(old for old in self.digest_entries() if old.id != entry.id)
        self._save_digest((*others, entry), entry.added_at)

    def mark_digest_sent(self, entry_ids: Iterable[str], at: datetime) -> None:
        ids = frozenset(entry_ids)
        updated = tuple(replace(entry, sent_at=at) if entry.id in ids else entry for entry in self.digest_entries())
        self._save_digest(updated, at)

    def apply_queue(self) -> tuple[QueueEntry, ...]:
        return tuple(_queue_from_json(raw) for raw in self._load().get(QUEUE_KEY, []))

    def queue_for_apply(self, entry: QueueEntry) -> None:
        """Entries older than APPLY_QUEUE_KEEP are dropped here, so the file stays small."""
        kept = tuple(
            old for old in self.apply_queue()
            if old.id != entry.id and entry.added_at - old.added_at <= APPLY_QUEUE_KEEP
        )
        self._save_entry(QUEUE_KEY, [_queue_to_json(item) for item in (*kept, entry)])
