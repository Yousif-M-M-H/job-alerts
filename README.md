# Job Alerts

A personal bot that watches company career pages and community new-grad job lists, and sends a **daily Telegram
digest** of the new jobs that match my CV (strong matches alert at once). Each job shows the posting's sponsorship
wording and how many new H-1B approvals the employer had. Alerts only: applying happens on the company's site. Design notes and decisions: [docs/PLAN.md](docs/PLAN.md).

## How it runs

```
cron-job.org (every 5 min) -> GitHub Actions (.github/workflows/poll.yml) -> python -m job_alerts.cli
  per company: list jobs -> skip seen IDs -> title filter -> details -> USA only -> blocked employer skip
  -> clearance/sponsorship wording skip -> duplicate skip
  -> Claude Haiku 5.5 (effort high): score 0-100 + sponsorship and graduation buckets with quotes
  -> drop if sponsorship no/opt_only, graduation too early, or dealbreaker
  -> score >= 75: Telegram alert now | score >= minScore (50): saved for the daily digest
  -> save seen IDs (state.json)
once a day (after 13:00 UTC, with the "still running" message): one digest message, then health messages
```

- **Daily digest (since 2026-12-06).** Alerting every job from 50 up was noisy (Adzuna's first run sent 18
  alerts, 9 of them 50-58). Now a passing job scoring below **75** (`INSTANT_ALERT_SCORE` in `pipeline.py`) is
  saved in `state.json` under `"_digest"` instead of being sent; jobs at 75+ still alert at once. Once a day the
  bot sends one message (`digest.py`): **Top matches** (up to 5: sponsorship `yes` first, then by score) and
  **Needs verification** (up to 5 more with sponsorship `unclear`). Each job: score, "Company: Title", the
  scorer's one-line reason, the posting's sponsorship sentence (or "Sponsorship not mentioned"), the H-1B tag and
  the link. A job appears in one digest only (`sentAt`); entries older than **7 days** are dropped, so jobs not
  shown within a week are gone. Instant alerts show the sponsorship sentence too. The digest goes out with the
  daily "still running" message (`is_daily_due` in `health.py`); if sending fails, both retry next run. The run
  log shows `DIGEST <id>  score 62  <title>` for saved jobs and `Daily digest: N jobs sent`.
- **Apply queue (since 2026-12-07, `eligibility.py`).** Jobs from Simplify's new-grad list (`newgrad_simplify`, whose
  job IDs are Simplify posting IDs) that score **60+** and aren't ruled out are also saved under `"_queue"` in
  `state.json` for 7 days: posting ID, employer, title, score and sponsorship bucket, no reason or quote. The bot
  submits nothing. A separate routine checks them with Simplify and applies only after the user's OK
  (`docs/AUTO_APPLY_PLAN.md`, step 3).
- **`/apply-list` (`.claude/commands/apply-list.md`).** Run it in Claude Code with the `simplify` MCP server
  connected. It reads `_queue` from `origin/main`, drops closed, unsupported, already-applied (by posting ID and
  by company + title) and ruled-out postings, checks H-1B counts for unclear sponsorship, shows a numbered list
  and waits. It submits only the jobs you name, one at a time, with Autopilot tailoring off, and never retries.
- **Digest text is encrypted in `state.json`** (the file is public, and the reason is written from the CV): the
  reason and the sponsorship quote are sealed with Fernet (`store/sealing.py`, `cryptography` package), with a key
  derived from `TELEGRAM_BOT_TOKEN`. Score, title, employer and link are stored plainly (they are public). If the
  bot token is replaced, saved entries lose their reason line (they still go out); without a token nothing is
  stored for those two fields.
- **Sponsorship and graduation buckets (since 2026-12-06, `matching/rerank.py`).** Besides the score and reason,
  the scorer returns `sponsorship` (`no` / `opt_only` / `yes` / `unclear`) and `grad_eligible` (`yes` / `no` /
  `unclear`), each with the posting's exact sentence (`""` if not mentioned). A job is dropped before alerting
  when sponsorship is `no` or `opt_only` (OPT only, no later H-1B), when `grad_eligible` is `no` (degree needed
  before Spring 2027 or a start date before about June 2027), or when `dealbreaker` is true (citizenship or
  clearance). `unclear` is kept and lands in "Needs verification". The prompt favours full-time new-grad, junior
  and associate SWE roles in the US and gives extra weight to C#/.NET, React, TypeScript and mobile work. Run log:
  sponsorship drops show as `CLEARANCE/SPONSORSHIP`, graduation drops as `GRAD DATE REJECTED`; the reason and the
  quotes are never logged.
- **Blocked employers (since 2026-12-06, `BLOCKED_EMPLOYERS` in `filters.py`).** Training firms that post "new
  grad" roles to recruit trainees (SynergisticIT, Revature) and staffing firms posting contract roles for unnamed
  clients (Actalent, Manpower, Mindlance, US Tech Solutions, Computer Merchant: 10 of the 81 Adzuna jobs past the
  title filter on 2026-12-06) are skipped for free, before scoring. Names match as a prefix ("Manpower
  Engineering"). Match is
  on the cleaned employer name with spaces dropped (`normalize_employer`, as for the H-1B tag), so "Synergistic
  IT, LLC" matches. Run log: `EMPLOYER BLOCKED <id> <title>`. Add a firm by adding its name to the tuple.

- **Workday requests go through curl (since 2026-11-19):** from GitHub's servers, Workday throttles Python HTTP
  clients but not curl. Test on 3 `ubuntu-latest` servers, 10 interleaved requests per client: curl (HTTP/1.1 and
  HTTP/2) 60 of 60 `200`; `requests` and `httpx` (HTTP/1.1 and HTTP/2) `429` on 77 of 90. Same headers and
  User-Agent (`job-alerts/0.1`) everywhere, so it is how the client connects, not the server address or headers.
  The Workday adapter calls curl (`fetch_json_curl` in `adapters/http.py`); the other adapters still use `requests`.
  Workday `429`s came back on 2026-12-01 evening even with curl (~37% of checks worked; see "History in short"). If
  they stay, rerun that comparison with a throwaway `workflow_dispatch` workflow (repeat each client 10+ times:
  single requests misled us once, see below) before changing anything else.

- **Trigger:** cron-job.org sends a POST to the workflow's `dispatches` API every 5 minutes. It uses a fine-grained
  token from the **Yousif-M-M-H** account (only `job-alerts`, Actions: read and write). The token **expires 2027-02-09**.
  To renew it, make a new token and set the `Authorization: Bearer <token>` header on cron-job.org. GitHub's own
  `schedule` stays on as a slow backup (it runs only every few hours).
- **State:** `backend/functions/state.json` (seen job IDs, recent alerts `_alerted`, digest entries `_digest`) and `health.json` (failure counts, last check times,
  daily message) are committed by the workflow after every run (`.github/scripts/save-state.sh` rebases and
  retries a rejected push). Runs check out the latest `main`.
- **Secrets (GitHub repo settings):** `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `ANTHROPIC_API_KEY`, `CV_TEXT`.
  The repo is public: never print the CV, scores' reasons or secrets to logs. `CV_TEXT` is the plain text of the
  résumé without phone, email or LinkedIn (last set 2026-12-01: SEL internship, TACA project, IEEE BigData paper). To
  replace it: `gh secret set CV_TEXT -R Yousif-M-M-H/job-alerts < cv.txt` (keep `cv.txt` out of the repo).
- **Health messages on Telegram:** "⚠️ Not working" once a company has failed 3 checks in a row **and** had no
  successful check for an hour (**24 hours** if its failures are `429` rate limits, since 2026-12-01); boards skipped
  because another board on the same job system just got a `429` don't count. "✅ Working again" only after 3 successes in a row; all changes in one run come as
  one message (`health.py`). A run is red only when it sends a new warning. Also a warning if scoring fails, and a
  daily "🟢 still running" message after 13:00 UTC. (Before 2026-11-19 a single success cleared a warning, so boards
  that got through now and then sent ~300 messages a day; replaying Nov 16-19 with the new rules gives 5-10.)

## Companies watched (71 companies + 2 new-grad lists + Adzuna search, 75 boards, `backend/functions/companies.json`)

| id | Company | ATS adapter | Notes |
|---|---|---|---|
| sel | Schweitzer Engineering Labs | workday | all Workday boards: `checkEveryMinutes: 120` (since 2026-12-01; see "History in short") |
| microsoft | Microsoft | eightfold | **paused 2026-11-30**: only 47% of checks succeeded (Nov 20-29) and it caused most ⚠️/✅ messages. Undo: `"paused": false` |
| mesa | Mesa | ukg_pro | |
| profisee | Profisee (the CBIZ20626 board) | ukg_ready | |
| landisgyr | Landis+Gyr | successfactors | HTML |
| bentley | Bentley Systems | workday | |
| itron, itron_early | Itron (main + Early Careers) | workday | a job on both boards alerts once (duplicate check) |
| bcbst | BlueCross BlueShield of Tennessee | workday | |
| caterpillar | Caterpillar | workday | `searchText: software` (full board is 1000+) |
| alaska | Alaska Airlines (+ Horizon, Hawaiian) | jobsyn | DirectEmployers API |
| asurion | Asurion | workday | |
| abb | ABB | workday | `searchText: software` (full board is 2000+) |
| schwab | Charles Schwab | icims | HTML (`career-schwab.icims.com`, full board ~300 jobs, 7 pages). Its Workday tenant needs a login |
| zebra | Zebra Technologies | workday | `wd501` host; `searchText: software`, `checkEveryMinutes: 120`. Its site rate-limits GitHub's servers (works from a home connection); if it still fails, pause it |
| trimble | Trimble | workday | |
| cognex | Cognex | workday | |
| adtran | ADTRAN | workday | |
| generac | Generac | workday | |
| newgrad_simplify | New-grad list (hundreds of companies) | newgrad_list | `SimplifyJobs/New-Grad-Positions` `listings.json`; `checkEveryMinutes: 15`; see below |
| newgrad_vanshb03 | New-grad list (hundreds of companies) | newgrad_list | `vanshb03/New-Grad-2027` `listings.json`, same format; `checkEveryMinutes: 15` |

All companies: USA locations only, digest threshold `minScore: 50` (instant alerts from 75) (was 60 until 2026-12-02: a filter audit of 19
runs found the 93 title rejects and 10 location rejects all correct, while good fits scored 55 and were dropped,
e.g. Emerson Firmware Engineer and Riverside Research Junior Software Engineer; jobs at 35 or below were real misfits).

**33 Greenhouse/Lever/Ashby boards (added 2026-12-01, `checkEveryMinutes: 30`, Simplify's title filter).** Picked
from the boards the Simplify list has ever linked to (1,293 companies known to hire new grads), keeping those with
10+ H-1B approvals (121), then ranked by open US jobs passing the title filter that neither list carries:
Palantir, OpenAI, Zoox, Axon, DoorDash, Verkada, Sierra, Point72, Jane Street, Sony Interactive Entertainment,
Cerebras, Snowflake, Scale AI, Pure Storage, Twitch, Robinhood, Affirm, SharkNinja, Aeva, SiTime, Aurora Innovation,
Torc Robotics, Nimble Robotics, Plaid, CLEAR, Appian, LG Electronics, HP Inc., Spotify, Virtu Financial, Akuna
Capital, Planet, Zscaler. All 33 list in ~11 s together. Left out: Accenture Federal (clearance; its H-1B count is
all of Accenture), ALTEN (consulting, layout roles), Prolific (freelance gigs), Harvey (legal), Radiant and Archer
(nuclear / aircraft, likely export control), Hearst, Brillio, Natera (few relevant jobs). The H-1B name match is
rough (short names like "Sierra" can match other filers), so counts were only used to shortlist.
Since boards also list them, **director and intern/internship titles are always skipped** (`SENIOR_TITLE_TERMS`).

**20 more boards from vanshb03's history (added 2026-12-01 night, same settings).** Its 2,380 past jobs (845
companies) were resolved with `redirect_location` (and the Greenhouse `gh_jid` lookup) to 282 Greenhouse/Lever/Ashby
boards; those with 5+ H-1B approvals not already watched were ranked the same way: Veeva (2027 new-grad starts),
Lucid Motors, Figma, Tower Research Capital, Woven by Toyota, Chime, Cohere, Sigma Computing, DRW, 2K Games, WHOOP
(embedded), Applied Intuition, SambaNova, Rubrik, Quora, Five Rings, StubHub, WeRide, PMG, Koddi. All 20 list in
~7 s. Left out: ALTEN, Harvey, Sparksoft (clearance), ASM and Glean (field-service / solutions roles), Clark, Pure,
D3, N1, Realm (H-1B count is probably another employer with that short name), and boards with 0-1 open matches
(Cloudflare, Klaviyo, Niantic, Marqeta, Rockstar...). Applied Intuition passes 148 titles and DRW 52: watch their
Haiku cost.

**Clearance, citizenship and sponsorship (free check, `has_dealbreaker` in `filters.py`).** A job is skipped
before scoring when its description says it won't sponsor, needs U.S. citizenship, permanent residency or "U.S.
person" status (ITAR), or needs **any** security clearance, including "ability to obtain" one: clearances need
citizenship, so none of these work on H-1B. The wording comes from real postings (Northrop Grumman, RTX, CAE, Booz
Allen...); a match is ignored when its sentence says "no"/"not" first ("No security clearance is required").
Northrop's "CLEARANCE REQUIRED FOR START: No" header, RTX's "U.S. Citizen, U.S. Person, or Immigration Status
Requirements:" heading and equal-opportunity lines ("citizenship status") don't trigger it. The scorer then
catches other wording (its `sponsorship` and `dealbreaker` answers, see "How it runs"). Skipped jobs show in the run
log as `CLEARANCE/SPONSORSHIP <id> <title>`.

**New-grad lists (added 2026-11-30).** The company boards above post very few US entry-level software jobs: from
Nov 20 to 29, SEL had 2 new jobs passing the title filter, Generac 3 and Trimble 4, and most of ABB's and
Caterpillar's were outside the US. Simplify's community list of new-grad roles (`newgrad_list.py`) adds about
**70 US new-grad software jobs a week** that pass the title and location filters (dry run on 2026-11-23..30).
- **vanshb03/New-Grad-2027** (same `listings.json` format, no category field) adds about **27 more a week**: of its
  404 jobs posted in the 30 days before 2026-11-30, 363 were not on Simplify. A job on both lists alerts once (below).
- The alert title carries the real company: "Garmin: Software Engineer 1".
- Kept: active rows in the Software, Software Engineering, Hardware or AI/ML/Data categories, or with no category
  (vanshb03; the title filter decides). Dropped: rows the list
  marks "Does Not Offer Sponsorship" or "U.S. Citizenship is Required" (almost all say "Other", i.e. unknown).
- The list has **no job descriptions**. Since 2026-12-01 the bot fetches the real posting when the link is on
  Workday, Greenhouse, Lever or Ashby (`adapters/posting_text.py`, about half the lists' software links; Workday
  through curl, 5 s apart). The free check and the scorer then read the full text. Other links (iCIMS, Oracle,
  applytojob.com, BambooHR...) or a failed fetch (Sierra Nevada's Workday answers `403`) keep the list-only
  description, so the job still goes through unchecked. Replay on 2026-12-01: of that morning's 5 list alerts, the 4
  on Workday would have been blocked (Boeing, RTX, Veradigm, BRG); of 35 recent list jobs with supported links, 33
  postings were fetched and 12 blocked, all correctly.
- **Links that need a lookup first (added 2026-12-01, `_real_link` in `posting_text.py`):** every vanshb03 link is
  a `go.vansh.nyc` short link, and some Greenhouse jobs sit on the company's own site (`gruve.ai/careers/?gh_jid=…`).
  The bot reads where the link redirects (one `HEAD`, not followed) and, for `gh_jid`, asks Greenhouse's
  `boards.greenhouse.io/embed/job_app?token=<id>`, which redirects to the board name (101 of 103 Simplify links;
  guessing it from the domain worked for only 25 of 51 domains). Live check: vanshb03 postings read for 21 of 60
  sampled jobs (was 0), 5 skipped, all correctly (Palantir clearance; Qumulo, Makai Labs, M&T Bank no sponsorship).
  Why: on 2026-12-01, Gruve (citizens only) and Sparksoft (Public Trust clearance) alerted because of these links.
- Each list's first run is a baseline (marks the listed jobs seen, sends nothing); only jobs added later alert.
- Also checked and not added: `speedyapply/2027-SWE-College-Jobs` (9.7k stars; Markdown tables only, no JSON, so
  parsing would break on layout changes: add it only if the two lists are not enough) and `jobright-ai` (2026 list
  only, no JSON).

**Adzuna job search (added 2026-12-06, `adzuna_us`, `adapters/adzuna.py`).** A job search engine covering
companies whose job systems we don't read (iCIMS, Taleo, Oracle, own sites). Five searches ("new grad software
engineer", "entry level software engineer", "junior software engineer", "embedded software engineer", "firmware
engineer"), newest 50 each from the last **day** (`maxDaysOld: 1`, was 3 until 2026-12-07: with checks every 12 h,
a 3-day window fetched each job up to 6 times and filled the 50 slots with jobs already seen), every **12 h**
(`checkEveryMinutes: 720`): 10 requests a day. `whatExclude: "clearance polygraph"` is sent as Adzuna's
`what_exclude`, so postings naming them anywhere don't take result slots (a "no clearance required" job is lost
too; acceptable). Each search logs `query '<text>': N rows, M not in earlier queries`: after a week, drop
searches whose M stays near 0 to save calls. Same title filter as the
lists; the title carries the real company. Adzuna's terms allow personal job search; the free tier's request
limits are only shown in the account (developer.adzuna.com), so check them before adding searches or running it
more often. Adzuna returns only a **snippet** of the description, so the clearance/sponsorship check and the
scorer see less than for list jobs with a fetched posting. Secrets: `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` (set with
`gh secret set`); without them the board fails and gets the usual "Not working" warning. Request errors are logged
without the URL, since it holds the key. **No baseline** (`alertsOnFirstRun: true`): its first run scores the
jobs already listed and alerts the good ones. **Started on the 25-call test key (2026-12-06), about 2 days of
checks:** buy API Access (500 calls/day, 5,000/month) or set `"paused": true` before the calls run out, or the
board fails and warns. With API Access, `checkEveryMinutes: 120` is ~60 calls a day.
Titles naming a clearance (clearance, TS/SCI, Top Secret, Secret, Polygraph) are skipped for every source
(`CLEARANCE_TITLE_TERMS` in `filters.py`), since Adzuna snippets often miss the requirement.

**H-1B tag on alerts (added 2026-11-30).** Every alert has a line like "H-1B: 409 new approvals (FY2021-23)":
initial (new-employment) H-1B approvals for the employer in USCIS H-1B Employer Data Hub files FY2021-2023
(`h1b_sponsors.json`, ~46k employers, ~1 MB, `job_alerts/h1b.py`). The employer is the list's company name, or the
company's `name` for boards. Matching is by cleaned name (INC/LLC/CORP and punctuation dropped) plus filers whose name
starts with it ("Amazon" adds AMAZON COM SERVICES and AMAZON WEB SERVICES: 8,617). It is a hint, not a verdict:
"no record found" can mean the company files under another name (Dell Technologies isn't found), and defense
contractors (Peraton, Wyetech) correctly show none. Tag only: nothing is skipped because of it.
- Rebuild when USCIS publishes newer files (FY2023 was the newest CSV in 2026-11, at
  https://www.uscis.gov/archive/h-1b-employer-data-hub-files): download the CSVs, then from `backend/functions`
  run `python scripts/build_h1b.py <csv> <csv> ...` and commit `h1b_sponsors.json`. A missing or broken file only
  removes the tag; runs keep going.

**Duplicate check (added 2026-12-01).** The same job from two sources (both lists, a list and a company board,
or both Itron boards) alerts once. Each source has its own job IDs, so the match is by employer and title
(`job_alerts/duplicates.py`): names cleaned as for the H-1B tag, plus text in parentheses dropped ("Itron (Early
Careers)" = "Itron"), and titles with case and punctuation dropped. Location is not compared (sources write it
differently), so one title at one employer in two cities alerts once. Sent alerts are kept for 30 days in
`state.json` under `"_alerted"`, which also skips reposts within a month. The check runs before scoring, so a
duplicate costs no Claude call; the run log counts them as `duplicate N`. Sent alerts and jobs skipped for
clearance/citizenship/sponsorship count (since 2026-12-01: Sparksoft was skipped from Simplify, which had the posting,
then alerted from vanshb03, which didn't). A copy that scored below the threshold doesn't block another source's copy. On 2026-12-01, 90 of vanshb03's 783 open jobs
matched a Simplify job. Different names for one company ("Micron" vs "Micron Technology") are not matched.

The last 5 (added 2026-11-15) were picked for size (similar to SEL) and an H-1B record of sponsoring software
roles (h1bdata.info filings, 2023-2026). Checked and left out for rare or no software sponsorship: Woodward,
nVent, Xylem/Sensus, Badger Meter (none). Lattice Semiconductor is borderline.

**Not watched, and why:** Tesla and HCA Healthcare (sites return 403 to automated requests; we don't bypass blocks),
S&C Electric (403, job system not found), FedEx (Paradox site, page data only has ~25 package-handler jobs),
Epic Systems (only ~15 permanent role pages, nothing new to alert on).

## Adding a company

1. Find its job system. The easiest are **Greenhouse, Lever and Ashby** (one public API call, no scraping):
   look at the apply link on the careers page and copy the board name from it, then use
   `"ats": "greenhouse"` / `"lever"` / `"ashby"` with `"atsConfig": {"board": "<name>"}`.

   | Apply link looks like | ats | board |
   |---|---|---|
   | `boards.greenhouse.io/stripe` or `?gh_jid=` | greenhouse | `stripe` |
   | `jobs.lever.co/palantir/...` | lever | `palantir` |
   | `jobs.ashbyhq.com/ramp/...` | ashby | `ramp` |

   Check a board name works: `curl -s https://boards-api.greenhouse.io/v1/boards/<name>/jobs | head -c 200`
   (Lever: `https://api.lever.co/v0/postings/<name>`, Ashby: `https://api.ashbyhq.com/posting-api/job-board/<name>`).

   Otherwise, it is often Workday: try
   `POST https://<host>/wday/cxs/<tenant>/<site>/jobs` with `{"appliedFacets":{},"limit":20,"offset":0,"searchText":""}`.
   The `<host>/<site>` usually shows up in the apply links on the careers page.
2. Add an entry to `companies.json` (copy the caterpillar entry for its software title filter). Add `searchText`
   for huge boards.
3. A new job system needs an adapter in `backend/functions/job_alerts/adapters/` plus a line in `registry.py`.
4. Run the tests, push, then trigger a run. A new company's first run is a **baseline**: it marks every current job
   as seen and sends nothing.

## Status and next steps (updated 2026-12-02, start a new session here)

Context: I graduate in **May 2027** and want new-grad software/firmware/embedded roles in the US, and need H-1B
sponsorship, so new-grad fit, sponsorship and speed matter most.

### History in short
- **2026-11-09..19: Workday blocked, warning flood.** Workday answered GitHub's servers with `429`; a single success
  cleared a warning, so flapping boards sent ~1,160 health messages in 10 days against 34 job alerts.
- **2026-11-19..20: fixed.** `d3e49ec` new-grad targeting (scorer knows May 2027; senior/sr/staff/principal/lead/
  manager titles skipped, `SENIOR_TITLE_TERMS` in `filters.py`). `505f0f7` Workday pacing (5 s between requests,
  3 Workday boards per run, every 30 min). `a7bd036` warnings need 3 failures + an hour down, clear after 3 successes,
  one message per run. `31f5d0c` Workday requests through curl (see "How it runs"). Dead ends, removed: HTTP/2
  (`bf06478`) and a self-hosted runner on the home Mac.
- **2026-11-29 diagnosis: few alerts because of the company list, not failures.** From Nov 20 to 29 every Workday
  board succeeded on 97-100% of checks, but the companies post very few US entry-level software jobs (SEL 2 new jobs
  past the title filter, Generac 3, Trimble 4; ABB's and Caterpillar's mostly outside the US). Microsoft succeeded on
  only 47% of checks and caused most of the 74 warning changes.
- **2026-11-30: new sources.** `21b5d12` Simplify new-grad list (~70 US software jobs a week past the free filters;
  baseline 2,842 jobs), `4ad748b` Microsoft paused, `b1fc60e` vanshb03 list (~27 more a week; baseline 764) and the
  H-1B tag on every alert.
- **2026-12-01: filtering and more boards.** `87906293` duplicate check, `7d6ed9b1` job titles in the run log,
  `7260f785` real postings for list jobs + clearance/citizenship/sponsorship check, then `d9015292` (link lookups),
  `5766e543` (33 boards) and `c602f3bd` (20 boards from vanshb03's history), all described below. New résumé put in
  `CV_TEXT` the same night (scores before it used the Nov 6 CV).
- **2026-12-01 evening: Workday `429`s back.** From ~18:00 UTC only ~37% of Workday checks worked (21 of 57 in 4 h),
  and 9 boards were warned about in two hours, though each still got through now and then. Fix: a rate-limited board
  is warned about only after **24 h** without a success (`RATE_LIMITED_HOURS_BEFORE_WARNING` in `health.py`; other
  failures still 1 h); boards skipped after another board's `429` are no longer counted as failures (they stay due
  and go first next run); all Workday boards every **2 h** (`checkEveryMinutes: 120`). The 9 boards already warned
  stay warned until 3 successes in a row. Commit `4588b019`.

- **2026-12-06: fewer, better alerts (phase 1).** Daily digest instead of an alert per job (instant alerts only
  from 75), scorer sponsorship (`no`/`opt_only`/`yes`/`unclear`) and graduation buckets with quotes, and a
  staffing/training-firm blocklist (see "How it runs").
- **2026-12-07: phase 2 dropped, phase 3 done.** Phase 2 (reading the company's own posting behind Adzuna's links)
  isn't possible: `www.adzuna.com/land/ad/<id>` answers automated requests with a CloudFront `403` "Request
  blocked", and we don't bypass blocks. Guessing the employer's Greenhouse/Lever/Ashby board by name instead found
  the posting for only 4 of the 81 Adzuna jobs past the title filter (most are on Workday/own sites, defense, or
  staffing firms), so it wasn't built. Phase 3: Adzuna `what_exclude`, a 1-day window, per-search counts in the
  log, and 6 more staffing/training firms blocked.

### First live results (2026-12-01, 46 runs that added jobs, 01:55-17:00 UTC; all runs green, no health warnings)
| Source | New | Alerted | Below 60 | Clearance/sponsorship | Duplicate | Title/location rejected |
|---|---|---|---|---|---|---|
| Simplify list | 53 | 3 | 12 | 3 | 0 | 34 |
| vanshb03 list | 4 | 2 | 1 | 0 | 1 | 0 |
| 18 old company boards | 51 | 0 | 0 | 1 (Schwab) | 0 | 49 |

- All 4 skips were correct (Sparksoft Public Trust, Amentum, RTX, Schwab "without employer sponsorship").
- 2 of the 5 alerts needed citizenship/clearance but their posting was never read: **Gruve** (Greenhouse job on
  `gruve.ai/careers/?gh_jid=`) and **Sparksoft** (vanshb03 `go.vansh.nyc` short link; Simplify's copy had been
  skipped). Fixed in `d9015292`.
- The old company boards gave no alerts at all, hence the 33 new boards in `5766e543`.

### Deployed 2026-12-01 evening/night, **not yet checked on live runs**
- `d9015292` **Postings behind short links and company-site Greenhouse links** (see "Links that need a lookup
  first") + **skipped jobs count for the duplicate check** (see "Duplicate check"). Live sample before pushing:
  vanshb03 postings read for 21 of 60 jobs (was 0), 5 skipped, all correctly.
- `5766e543` **33 Greenhouse/Lever/Ashby boards** (see that section) + **director and intern/internship titles
  always skipped**. Each board's first check is a baseline (marks jobs seen, sends nothing).
- `c602f3bd` **20 more boards from vanshb03's history** (see that section), same baseline behaviour.
- **New résumé in `CV_TEXT`** (2026-12-01 23:02 UTC). Jobs scored before then keep their old scores.
- `4588b019` **Quieter Workday rate-limit warnings** (see "History in short").

### Do first in a new session
1. **Check `d9015292`, `5766e543` and `c602f3bd` on real runs.** Don't download every run's log (see "Notes for
   analysis sessions"): find the `state.json` commits after `5766e543` that added job IDs
   (`git log --since=<push time> --numstat -- backend/functions/state.json`), then read those runs' logs:
   `gh run view <id> -R Yousif-M-M-H/job-alerts --log | grep -E "ALERTED|BELOW THRESHOLD|CLEARANCE/SPONSORSHIP|DUPLICATE|BASELINE|not fetched|FAILED"`.
   - vanshb03 jobs should now get `CLEARANCE/SPONSORSHIP` lines too. `not fetched` warnings naming `go.vansh.nyc` or
     `boards.greenhouse.io/embed` mean the link lookup broke (`_real_link` in `adapters/posting_text.py`).
   - The 33 + 20 boards: one `BASELINE` line each, then new jobs. After about a week, pause (`"paused": true`) boards
     that only produce `BELOW THRESHOLD` (likely the big ones: OpenAI, Palantir, Jane Street, Applied Intuition, DRW),
     and note which give alerts. Every new job past the title filter costs one Claude Haiku call.
   - Any alert that turns out to need citizenship/clearance: open the link. Either its job system isn't read
     (iCIMS, Workable, applytojob.com, BambooHR, TikTok/ByteDance sites...: see item 7), or the wording isn't in
     `_REQUIREMENT_PATTERNS` (`filters.py`): add it with a test in `tests/test_posting_text.py`, using the real sentence.
   - A good job wrongly skipped: find the sentence that matched and make the pattern narrower (there's a test list
     of harmless wording to extend).
2. **Alert volume and quality** over a few days:
   - `minScore` went from 60 to 50 on all sources on 2026-12-02; since 2026-12-06 jobs from 50 to 74 go to the
     daily digest instead of alerting. Watch how many jobs a day reach the digest and how many get dropped as
     `GRAD DATE REJECTED` or `CLEARANCE/SPONSORSHIP` by the scorer's buckets; if good jobs are dropped, read the
     posting and tighten the bucket rules in the prompt (`matching/rerank.py`). The title filter was audited on
     2026-12-02 and needs no change.
   - Known small issues: H-1B matching misses some names ("M&T Bank" likely files as Manufacturers and Traders Trust)
     and matches short names loosely ("Sierra"); a list title can hide seniority (AEP job ending in "-Senior").
3. **Health after `4588b019`.** Expected: no new ⚠️ for Workday unless a board goes a full day without a success;
   "✅ Working again" messages as the 9 warned boards (sel, bentley, itron, abb, trimble, generac, caterpillar, adtran,
   cognex) each get 3 successes in a row. Measure Workday's success rate from the logs (`RATE LIMITED` vs
   `open jobs` lines for Workday ids). If it stays near 37% for days: rerun the curl-vs-Python comparison, and
   consider pausing the Workday boards that never gave an alert (all of them so far): the lists and the
   Greenhouse/Lever/Ashby boards are where alerts come from.
4. **Timing:** most new-grad roles for May 2027 grads are posted from about August to October; late November is
   quiet, so judge volume against that.

### Remaining work, in priority order
5. **Garmin: declined by the user (2026-12-01), don't add unless asked.** For reference: its careers site (`careers.garmin.com`, Jibe/iCIMS) has a JSON API,
   `GET https://careers.garmin.com/api/jobs?keywords=software&page=1&limit=100` (`jobs[].data`: `title`, `country`,
   ...). 41 of its 53 non-senior US software jobs were on neither list, many embedded/C++ (levels: "Engineer 1" is
   entry). Needs a small Jibe adapter, which also fits AMD (`careers.amd.com`, little value: lists cover it).
6. **More boards the same way:** Simplify's (10+ H-1B) and vanshb03's (5+ H-1B) histories are done. Next pool:
   Simplify boards with 5-9 H-1B approvals; embedded/hardware companies first. **TI** (Oracle Recruiting):
   `https://edbz.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList&finder=findReqs;siteNumber=CX,keyword=software,limit=25`
   works (249 software jobs) but needs an Oracle adapter. **Micron** (`micron.wd1.myworkdayjobs.com/micron/External`)
   and **Analog Devices** (`analogdevices.wd1.../analogdevices/External`) are Workday config entries only, but each
   extra Workday board slows the 3-per-run rotation. Qualcomm's Eightfold API returns `403`: skip.
7. **Read postings for more list links:** plain-HTML pages (Workable, iCIMS, applytojob.com, BambooHR) and the big
   own-site systems in vanshb03's links (TikTok/ByteDance, JHU APL), so the free check covers more list jobs (now about
   a third of vanshb03's).
8. **H-1B as a filter, not just a tag:** optionally skip, or score lower, jobs whose employer has no H-1B record,
   once the tag has been checked on real alerts (name matching is approximate).
9. **Weekly near-miss list** (scores 45-59) to tune `minScore`.
10. **speedyapply/2027-SWE-College-Jobs** (Markdown tables) if the lists, boards and Adzuna are not enough. Adzuna
    is in (2026-12-06): after a week, check how many of its jobs alert vs. `BELOW THRESHOLD`, and tune its searches.
    Never LinkedIn/Indeed scraping.
11. **👍 / 👎 buttons** on Telegram alerts, read with `getUpdates` each run; feed 👎 reasons into scoring. Also
    `/status` and `/pause <company>` commands.
12. **Reminders before it stops:** Telegram reminder 2 weeks before the GitHub token expires (2027-02-09), and turn
    on cron-job.org's failure email.
13. **Small fixes:** every run warns that
    `actions/checkout@v4` and `actions/setup-python@v5` target Node.js 20: move to `checkout@v5` / `setup-python@v6`
    in `poll.yml`.

### Notes for analysis sessions
- Downloading logs for thousands of runs uses up the account's GitHub API limit (5,000 requests/hour), which the
  cron-job.org token shares. On 2026-11-19 this happened for about an hour; runs kept going, but fetch only the runs
  you need (for example, only runs whose `state.json` commit added new job IDs).
- Keep sessions short and fetch little: the 2026-12-01 session that did the work above cost about $80, mostly
  from reading code and logs. Start from this README, not from old logs.
- `health.json` and `state.json` are committed after every run, so `git log` of those files is a full history of
  checks, failures and new jobs without using the API.

## Developing

```bash
cd backend/functions
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
```

Useful commands:

```bash
gh run list -R Yousif-M-M-H/job-alerts --workflow poll.yml --limit 10
gh workflow run poll.yml -R Yousif-M-M-H/job-alerts
```

Runs: https://github.com/Yousif-M-M-H/job-alerts/actions/workflows/poll.yml

Each new job gets a log line with its ID and title (`result_lines` in `cli.py`): `ALERTED <id>  score 80  <title>`,
`DIGEST <id>  score 62  <title>`, `BELOW THRESHOLD`, `DUPLICATE`, `CLEARANCE/SPONSORSHIP`, `GRAD DATE REJECTED`,
`EMPLOYER BLOCKED`, `LOCATION REJECTED` and `TITLE REJECTED`. The scorer's reasons and quotes
are never logged (the repo is public). Titles are cut to one line of at most 120 characters with control characters
removed, so a list entry can't fake log lines or GitHub `::workflow commands::`. To judge quality over a few days:
`gh run view <id> --log | grep -E "ALERTED|DIGEST|BELOW THRESHOLD"`.

A run is red only when it sends a new Telegram "Not working" warning, so each real incident gives one red run. Single blips (timeouts, 5xx, a `429` rate
limit) stay green but are still logged as `<company>: FAILED: ...` or `<company>: RATE LIMITED ...`.
While a board stays down, later runs are green again; the Telegram "working again" message and the
daily "Problems: ..." line tell you when it is fixed. Example: on 2026-11-13/14 Workday returned
521 errors for about 22 hours (SEL, Bentley, Itron, BCBST, Caterpillar) and recovered on its own.
