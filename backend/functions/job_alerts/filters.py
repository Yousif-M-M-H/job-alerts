"""Stage 1 of matching: free checks on title and location."""
import re
from collections.abc import Iterable

from .h1b import normalize_employer
from .models import TitleLocationFilter

# Looking for new-grad roles: skip senior titles for every company before scoring (fewer useless
# alerts, lower API cost). Checked before titleAlways, which would otherwise let in
# "Senior Software Engineer". Whole words, so "Leadership Program" still passes.
# Directors and internships too (since 2026-12-01): company boards list them, and only full-time
# entry-level roles are wanted (internships for summer 2027 start after the May 2027 graduation).
SENIOR_TITLE_TERMS = ("senior", "sr", "staff", "principal", "lead", "manager", "mgr", "director", "intern", "internship")
# Clearances need US citizenship, so a title naming one is out before any Claude call (since 2026-12-06:
# Adzuna sends only a description snippet). Whole words, so "Secrets Management" still passes.
CLEARANCE_TITLE_TERMS = ("clearance", "ts/sci", "top secret", "secret", "polygraph")

# Staffing and training firms (since 2026-12-06): training firms post "new grad" roles to recruit trainees,
# staffing firms post contract roles for unnamed clients. The staffing ones had 10 of the 81 Adzuna jobs that
# passed the title filter on 2026-12-06. Matched on the cleaned name with spaces dropped, as a prefix, so
# "Synergistic IT, LLC" = "SynergisticIT" and "Manpower Engineering" = "Manpower".
BLOCKED_EMPLOYERS = (
    "SynergisticIT", "Revature",  # training
    "Actalent", "Manpower", "Mindlance", "US Tech Solutions", "Computer Merchant",  # staffing
)


def _compact_name(name: str) -> str:
    return normalize_employer(name).replace(" ", "")


_BLOCKED_NAMES = tuple(_compact_name(name) for name in BLOCKED_EMPLOYERS)


def is_blocked_employer(name: str) -> bool:
    compact = _compact_name(name)
    return bool(compact) and any(compact.startswith(blocked) for blocked in _BLOCKED_NAMES)


# Clear statements that a job needs an active clearance or won't sponsor. Free, and works
# when scoring is down. Claude catches other wording (see matching/rerank.py).
# "Ability to obtain a clearance" is deliberately not matched here.
_DEALBREAKER_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\b(?:active|current)\s+(?:[\w/-]+\s+){0,4}?clearance\b",
        r"\b(?:not|n['’]t|unable to|cannot|no)\s+(?:[\w-]+\s+){0,4}?sponsor",
        r"\bwithout\s+(?:[\w-]+\s+){0,3}?sponsor",
        r"\bsponsorship\s+(?:[\w-]+\s+){0,3}?(?:not|unavailable)\b",
    )
)


_US_STATES = (
    "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|"
    "Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|"
    "Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|"
    "Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|"
    "Virginia|Washington|West Virginia|Wisconsin|Wyoming|District of Columbia"
)
_US_STATE_CODES = (
    "AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|"
    "OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC"
)
_US_NAME = re.compile(rf"\b(?:United States|{_US_STATES})\b", re.IGNORECASE)
_US_CODE = re.compile(rf"\b(?:USA|US|U\.S\.)(?:\b|$)|(?:^|,\s*)(?:{_US_STATE_CODES})(?:\s*,|\s+\d{{5}}|\s*\(|\s*$)")
_REGION_AND_COUNTRY = re.compile(r",\s*[A-Z]{2},\s*([A-Z]{2})\s*$")
_NOT_THE_US_STATE = re.compile(r"\brep(?:ublic)?\.?\s+of\s+georgia\b", re.IGNORECASE)
_COUNTRY_ONLY_REMOTE = re.compile(r"^\s*remote\s*$", re.IGNORECASE)


def _is_us_location(location: str) -> bool:
    cleaned = _NOT_THE_US_STATE.sub("", location)
    # "City, ST, CC": the last code is the country, so "Noida, UP, IN" is India, not Indiana.
    region_and_country = _REGION_AND_COUNTRY.search(cleaned)
    if region_and_country:
        return region_and_country.group(1) == "US"
    return bool(_US_NAME.search(cleaned) or _US_CODE.search(cleaned) or _COUNTRY_ONLY_REMOTE.match(cleaned))


def is_us_job(locations: Iterable[str]) -> bool:
    """True if any location is in the US. A job with no stated location passes, so it can't be silently lost."""
    known = [location for location in locations if location.strip()]
    return not known or any(_is_us_location(location) for location in known)


# Requirements an H-1B holder can't meet: citizenship, "U.S. person" status, or any clearance (even one
# obtained later: clearances need citizenship). Wording from real postings, 2026-12-01. A match is
# ignored when its sentence says "no"/"not" before it ("No security clearance is required").
_US = r"(?:u\.?\s?s\.?|united\s+states)"
_REQUIREMENT_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bcitizenship\s+(?:is\s+)?(?:a\s+)?(?:required|pre-?requisite|mandatory)",
        rf"\bonly\s+{_US}\s+citizens\b",
        rf"\bmust\s+be\s+(?:a\s+)?{_US}\s+citizen",
        # A line of a "you're who we want if you:" list (TE Connectivity, 2026-12-07). Line start only,
        # so the form question "Are you a U.S. citizen?" and "who are U.S. citizens" don't match.
        rf"(?m)^[^\w\n]*are\s+(?:a\s+)?{_US}\s+citizen",
        rf"\brequires?\s+(?:a\s+|an\s+)?{_US}\s+(?:citizen|person)\b",
        r"\b(?:obtain|maintain|eligible\s+for|eligibility\s+for)\s+(?:and\s+maintain\s+)?(?:an?\s+|the\s+)?"
        r"(?:[\w./()-]+\s+){0,5}?clearance\b",
        r"\bclearance\s+is\s+required\b",
    )
)
_SENTENCE_START = re.compile(r"[.;:!?\n](?=[^.;:!?\n]*$)")
_NEGATION = re.compile(r"\b(?:no|not|n['’]t)\b", re.IGNORECASE)


def _is_negated(text: str, match_start: int) -> bool:
    before = text[:match_start]
    sentence_start = _SENTENCE_START.search(before)
    return bool(_NEGATION.search(before[sentence_start.end() if sentence_start else 0:]))


def has_dealbreaker(description: str) -> bool:
    if any(pattern.search(description) for pattern in _DEALBREAKER_PATTERNS):
        return True
    return any(
        not _is_negated(description, match.start())
        for pattern in _REQUIREMENT_PATTERNS
        for match in pattern.finditer(description)
    )


def _has_term(text: str, terms: Iterable[str]) -> bool:
    """Whole-word match, so 'engineer' does not match 'Engineering Support'."""
    return any(re.search(rf"\b{re.escape(term)}\b", text, re.IGNORECASE) for term in terms)


def passes_title(title: str, rules: TitleLocationFilter) -> bool:
    """Senior titles are always out. Then titleAlways beats titleExclude, which beats titleInclude."""
    if _has_term(title, SENIOR_TITLE_TERMS) or _has_term(title, CLEARANCE_TITLE_TERMS):
        return False
    if _has_term(title, rules.title_always):
        return True
    if _has_term(title, rules.title_exclude):
        return False
    return not rules.title_include or _has_term(title, rules.title_include)


def passes_location(locations: Iterable[str], rules: TitleLocationFilter) -> bool:
    """True if any job location contains any wanted location."""
    if not rules.locations:
        return True
    wanted = [place.lower() for place in rules.locations]
    return any(place in location.lower() for location in locations for place in wanted)
