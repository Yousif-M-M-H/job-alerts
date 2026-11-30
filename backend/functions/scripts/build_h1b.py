"""Build h1b_sponsors.json from USCIS H-1B Employer Data Hub CSV files.

Usage (from backend/functions):
  python scripts/build_h1b.py h1b_datahubexport-2021.csv h1b_datahubexport-2022.csv h1b_datahubexport-2023.csv

Files: https://www.uscis.gov/archive/h-1b-employer-data-hub-files (FY2023 is the newest CSV there as of 2026-11).
Sums "Initial Approval" (new H-1B employment) per cleaned employer name; only employers with at least one.
"""
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from job_alerts.h1b import normalize_employer  # noqa: E402

OUTPUT = Path(__file__).resolve().parent.parent / "h1b_sponsors.json"


def _count(value: str) -> int:
    cleaned = (value or "").replace(",", "").strip()
    return int(cleaned) if cleaned.isdigit() else 0


def main(paths: list[str]) -> int:
    if not paths:
        print(__doc__, file=sys.stderr)
        return 2
    totals: Counter[str] = Counter()
    years: set[int] = set()
    for path in paths:
        with open(path, newline="", encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                name = normalize_employer(row.get("Employer") or "")
                approvals = _count(row.get("Initial Approval", ""))
                if name and approvals:
                    totals[name] += approvals
                if (row.get("Fiscal Year") or "").strip().isdigit():
                    years.add(int(row["Fiscal Year"]))
    if not years or not totals:
        print("No rows read; are these USCIS H-1B data hub CSVs?", file=sys.stderr)
        return 1
    label = f"FY{min(years)}-{str(max(years))[-2:]}" if len(years) > 1 else f"FY{min(years)}"
    data = {"years": label, "initialApprovals": dict(sorted(totals.items()))}
    OUTPUT.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    print(f"{OUTPUT.name}: {len(totals)} employers, {label}, {OUTPUT.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
