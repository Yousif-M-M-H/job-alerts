"""H-1B sponsor tag for alerts, from USCIS H-1B Employer Data Hub files (see scripts/build_h1b.py).

Counts initial approvals (new H-1B employment, the kind a new grad needs). Matching is by name and
approximate: the employer's exact cleaned name plus every filer whose name starts with it as whole
words ("AMAZON" adds "AMAZON COM SERVICES" and "AMAZON WEB SERVICES"). "No record found" can mean
the company files under another name, so it is a hint, not a verdict.
"""
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

_SUFFIXES = frozenset({"INC", "INCORPORATED", "LLC", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED",
                       "LP", "LLP", "PLLC", "PC", "PLC"})
_NON_WORD = re.compile(r"[^A-Z0-9 ]+")
_DBA = re.compile(r"\s+D\s*/?\s*B\s*/?\s*A\s+.*$")


def normalize_employer(name: str) -> str:
    """'Schweitzer Engineering Laboratories, Inc.' -> 'SCHWEITZER ENGINEERING LABORATORIES'."""
    upper = _DBA.sub("", name.upper()).replace("&", " AND ").replace("L.L.C.", "LLC")
    words = _NON_WORD.sub(" ", upper.replace(".", "")).split()
    if words[:1] == ["THE"]:
        words = words[1:]
    while words and words[-1] in _SUFFIXES:
        words = words[:-1]
    return " ".join(words)


@dataclass(frozen=True)
class H1bLookup:
    years: str = ""
    counts: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_file(cls, path: Path) -> "H1bLookup":
        """A missing or broken file means no tag on alerts, never a failed run."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(str(data["years"]), {str(k): int(v) for k, v in data["initialApprovals"].items()})
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            logger.warning("H-1B lookup not loaded from %s: %s", path, error)
            return cls()

    def initial_approvals(self, employer: str) -> int | None:
        name = normalize_employer(employer)
        if not name:
            return None
        matches = [count for filer, count in self.counts.items() if filer == name or filer.startswith(name + " ")]
        return sum(matches) if matches else None

    def describe(self, employer: str) -> str:
        if not self.counts:
            return ""
        count = self.initial_approvals(employer)
        if count is None:
            return f"H-1B: no record found ({self.years})"
        noun = "approval" if count == 1 else "approvals"
        return f"H-1B: {count:,} new {noun} ({self.years})"
