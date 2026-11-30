"""What the pipeline needs from storage. Local JSON now, Firestore in phase 2."""
from collections.abc import Iterable
from datetime import datetime
from typing import Protocol


class Store(Protocol):
    def is_baselined(self, company_id: str) -> bool:
        ...

    def seen_ids(self, company_id: str) -> frozenset[str]:
        ...

    def mark_seen(self, company_id: str, job_ids: Iterable[str]) -> None:
        ...

    def mark_baselined(self, company_id: str, job_ids: Iterable[str]) -> None:
        """Save the first poll's IDs and the baselined flag together."""
        ...

    def was_alerted(self, key: str, now: datetime) -> bool:
        """True if a job with this duplicates.alert_key alerted within DUPLICATE_WINDOW."""
        ...

    def record_alert(self, key: str, at: datetime) -> None:
        ...
