"""H-1B sponsor tag on alerts, from USCIS H-1B Employer Data Hub files."""
import json

from job_alerts.h1b import H1bLookup, normalize_employer
from job_alerts.models import Company, Job, JobScore, TitleLocationFilter
from job_alerts.notify.telegram import format_alert

COUNTS = {"SCHWEITZER ENGINEERING LABORATORIES": 12, "AMAZON COM SERVICES": 900, "AMAZON WEB SERVICES": 300,
          "GARMIN INTERNATIONAL": 40, "META PLATFORMS": 50}
LOOKUP = H1bLookup("FY2021-23", COUNTS)


def test_normalize_drops_suffixes_punctuation_and_dba():
    assert normalize_employer("Schweitzer Engineering Laboratories, Inc.") == "SCHWEITZER ENGINEERING LABORATORIES"
    assert normalize_employer("0965688 BC LTD DBA PROCOGIA") == "0965688 BC"
    assert normalize_employer("The Boeing Company") == "BOEING"
    assert normalize_employer("AT&T Services, L.L.C.") == "AT AND T SERVICES"
    assert normalize_employer("  ") == ""


def test_exact_match():
    assert LOOKUP.initial_approvals("Schweitzer Engineering Laboratories") == 12


def test_subsidiaries_starting_with_the_name_are_added_up():
    assert LOOKUP.initial_approvals("Amazon") == 1200
    assert LOOKUP.initial_approvals("Garmin") == 40


def test_prefix_must_end_on_a_word():
    assert LOOKUP.initial_approvals("Meta") == 50
    assert LOOKUP.initial_approvals("Met") is None


def test_unknown_or_blank_employer_is_none():
    assert LOOKUP.initial_approvals("Tiny Startup") is None
    assert LOOKUP.initial_approvals("") is None


def test_describe_lines():
    assert LOOKUP.describe("Amazon") == "H-1B: 1,200 new approvals (FY2021-23)"
    assert LOOKUP.describe("Tiny Startup") == "H-1B: no record found (FY2021-23)"


def test_missing_file_gives_an_empty_lookup_without_a_tag(tmp_path):
    lookup = H1bLookup.from_file(tmp_path / "missing.json")
    assert lookup.describe("Amazon") == ""


def test_from_file_reads_the_built_lookup(tmp_path):
    path = tmp_path / "h1b.json"
    path.write_text(json.dumps({"years": "FY2021-23", "initialApprovals": {"GARMIN INTERNATIONAL": 40}}))
    assert H1bLookup.from_file(path).describe("Garmin") == "H-1B: 40 new approvals (FY2021-23)"


def test_alert_shows_the_h1b_line_after_the_place():
    company = Company("newgrad", "New-grad list", "newgrad_list", {}, TitleLocationFilter())
    job = Job("1", "newgrad", "Garmin: Software Engineer 1", ("Chandler, AZ",), "https://x.test/1", "", employer="Garmin")
    text = format_alert(company, job, JobScore(80, "Good fit."), h1b="H-1B: 40 new approvals (FY2021-23)")
    assert text.splitlines() == [
        "Garmin: Software Engineer 1 · 80%",
        "New-grad list · Chandler, AZ",
        "H-1B: 40 new approvals (FY2021-23)",
        "Good fit.",
        "Sponsorship not mentioned",
        "https://x.test/1",
    ]


def test_alert_without_h1b_line_is_unchanged():
    company = Company("sel", "SEL", "workday", {}, TitleLocationFilter())
    job = Job("1", "sel", "Firmware Engineer", ("Pullman, WA",), "https://x.test/1", "")
    assert format_alert(company, job, None).splitlines() == ["Firmware Engineer · not scored", "SEL · Pullman, WA", "https://x.test/1"]


def test_one_approval_is_singular():
    assert H1bLookup("FY2021-23", {"GHD": 1}).describe("GHD") == "H-1B: 1 new approval (FY2021-23)"
