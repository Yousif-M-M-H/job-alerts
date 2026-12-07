# Auto-apply: research and plan (2026-12-07)

Planning only. No code was changed.

## Short answer

The goal was: the bot submits matching jobs with no approval, using saved preferences as standing authorization.
**No route I checked supports that today.**

- Simplify's help page says the assistant never submits without asking you first.
- Simplify's terms forbid automated access, including AI agents and automated workflows, unless Simplify expressly
  provides or authorizes it. I found nothing authorizing an unattended script.
- The employer-side submit APIs (Greenhouse, Ashby) need the employer's API key.
- Filling the forms with our own browser robot runs into bot checks, which we don't bypass.

**Recommended:** the bot does everything up to submission and builds an apply queue. You send the whole queue with
one reply, and Simplify Autopilot submits it. Ask Simplify in writing whether unattended use is allowed; if they
say yes, only the approval step changes.

## Options

| Option | What it supports | Verdict |
|---|---|---|
| Simplify Autopilot through MCP, with one approval per batch | Documented. Used for 3 real submissions today | **Use this** |
| Bot (GitHub Actions) calls Simplify MCP unattended | MCP uses interactive OAuth sign-in. No API key or headless use documented | Only with Simplify's written permission |
| Simplify built-in hands-off mode | None found. Help says you choose the jobs | Not available |
| Greenhouse / Ashby submit API | Needs the employer's key. Lever's apply route not confirmed | Not usable |
| Own browser robot on employer forms | Third-party developers report invisible bot checks; one reports 17 of 17 Ashby submits blocked | Not recommended |

Would MCP help? Yes. It is the only documented way found for software to start an Autopilot application. It does not
remove the approval.

## What Simplify+ supports

Checked on your account:
- 100 Autopilot credits a week (87 left at the start of this session). One credit per successful submission.
- Required profile fields are all filled in.
- `get_job` returns the full description and whether Autopilot supports the job.
- Statuses seen: `EXECUTING`, `SUBMITTED`. Each run has a link, finish time and failure reason.
- Today's 3 applications all ended `SUBMITTED`; the slowest finished minutes after the others.
- Saved resume settings force all keywords and **add missing skills**. Change this before sending more.

From Simplify's help pages:
- Autopilot may stop instead of guessing an answer. Failed or cancelled runs cost nothing.
- It can enter emailed one-time codes on supported applications.
- There is no review step once a run starts. You are responsible for AI-written content.

## What we can reuse

| Existing piece | Use |
|---|---|
| Sources and adapters | Finding jobs |
| Title, US, blocked-employer and dealbreaker filters | First gate |
| Claude scorer (score, sponsorship, graduation, quotes) | Eligibility rules |
| H-1B approval lookup | Evidence when a posting says nothing about sponsorship |
| `alert_key` (employer + title) | Second duplicate check |
| Telegram notifier | Queue message |
| `newgrad_simplify` job IDs | These look like Simplify posting IDs: 2 of today's 3 submissions are in the bot's list. Verify on more |

## What needs to change

1. **Strict eligibility (new `eligibility.py`).** Alerts let doubtful jobs through. Applying must do the opposite.
2. **Remember whether the full posting was read.** List-only and Adzuna snippet jobs must not qualify on that text.
3. **Apply queue.** Jobs that pass go into a queue with posting ID, score and sponsorship evidence.
4. **Do not use `_alerted` as history.** It also holds rejected jobs and expires after 30 days.
5. **Keep application history out of the repo.** The repo is public. Simplify's tracker is the record.

## Eligibility rules (proposed)

All must be true:
- Scored, with score 75 or higher.
- Full posting text read, and no citizenship, clearance or no-sponsorship wording.
- Graduation date not ruled out.
- Autopilot supports it and it has a Simplify posting ID.
- Not already applied.
- At most 10 a day, and one per company per 30 days.

**Unknown sponsorship.** All 6 jobs in the current digest are "unclear", so requiring "yes" would queue very
little. Proposal: queue "unclear" only if the employer has at least 10 new H-1B approvals, and label it. No record
or a weak name match goes to you as a normal alert. A scoring failure never queues.

Jobs without a Simplify ID (company boards, other lists) stay as alerts for you to apply by hand. Matching them by
title could apply to the wrong posting.

## Avoiding duplicate applications

1. Before each submit, check the Simplify tracker by posting ID.
2. Also compare employer + title against tracker entries, which catches the same job under another ID.
3. Submit one at a time and keep the submission ID.
4. If the result is unknown (timeout, lost connection), check status and tracker first. Never blindly resubmit.

## Missing answers and failures

| Situation | Action |
|---|---|
| Autopilot cannot answer a question | Run fails. Send you the link to finish with Copilot. Never invent an answer |
| Pending consent or authorization | Show it to you. Never auto-confirm |
| Failed | Report the reason. No automatic retry |
| Still running after 1 hour | Mark "check this". Do not resubmit |
| Out of credits | Stop and keep the queue |

How Autopilot answers sponsorship questions on each form is **not documented**. Check your saved answers once.

## How you know it was submitted

A job counts as applied only when:
1. Autopilot status is `SUBMITTED` with a finish time, and
2. the tracker shows `APPLIED`.

The employer's confirmation email is the strongest proof, but the pages read do not promise one. After each batch
you get a list: submitted, failed (with reason), still running, each with its link.

## Implementation plan: the daily "ready to apply" list

Goal: once a day you get a short list, reply once, and Simplify submits what you approved.
Nothing is submitted without that reply. Expect about one new job a day (22 matches in Dec 4-7, 3 new and submittable).

This replaces the eligibility rules above where they differ: the cutoff is 60 (no match reached 75), and the posting
is checked from Simplify's full text when the list is made, so the bot needs no full-text flag.

### Who does what

- **Bot (GitHub Actions):** saves candidates. It cannot call Simplify.
- **Claude, with Simplify connected:** checks the candidates, shows the list, submits after your reply.

### Step 1: ship the pending bot fixes
Commit and push the four changed files. Done when tests pass and the next run is green.

### Step 2: the bot saves candidates (test first)
A job is a candidate when it is from `newgrad_simplify`, scored 60 or higher, and not ruled out.

| File | Change |
|---|---|
| `job_alerts/models.py` | `QueueEntry`: posting ID, employer, title, score, sponsorship, time added |
| `job_alerts/eligibility.py` (new) | `is_candidate(company, score)` |
| `job_alerts/store/base.py`, `json_store.py` | Add and read `_queue` in `state.json`; drop entries older than 7 days |
| `job_alerts/pipeline.py` | Save the candidate after an alert or digest entry |
| `job_alerts/filters.py` | Catch "Are a United States Citizen" (missed on TE Connectivity) |
| `tests/` | Candidate rules, expiry, ruled-out and unscored jobs never saved |

The repo is public, so `_queue` holds no reasons, quotes or application history.
Done when a live run adds a real candidate.

### Step 3: the list routine (`.claude/commands/apply-list.md`)
**Built 2026-12-07.** First dry run found an empty queue; not yet used on a real batch.
You type `/apply-list` in a new session. It:
1. Reads `_queue` from the latest `main`.
2. Drops jobs Simplify cannot submit or no longer lists.
3. Drops jobs already on your tracker, by posting ID and by company plus title.
4. Reads each posting and drops citizenship, clearance, no-sponsorship or too-early graduation dates.
5. Keeps unclear sponsorship only with 10 or more new H-1B approvals; others are shown as "check yourself".
6. Shows a numbered list with doubts, and waits.
7. On request, makes a tailored copy and shows the changed lines.
8. After your yes, submits with that resume and Autopilot tailoring off (original resume if no copy).
9. Reports submitted, failed or running. Never retries on its own.

Done when one real batch matches your tracker afterwards.

### Step 4 (optional, after a week of use)
- A daily scheduled task that prepares the list (never submits). Runs only while the computer and app are on.
- Changed resume lines sent to Telegram.
- Company-board jobs, only if they can be matched to the exact Simplify posting.

## Not confirmed

- Whether Simplify allows unattended MCP use, and whether its sign-in tokens can be refreshed from a server.
- How many of the bot's matches Autopilot supports.
- The full list of statuses, CAPTCHA and login handling, and success notifications.
- Employer systems' own terms on automated applications (no primary source found).
- Lever's application endpoint.

## Sources

- [Simplify in Claude, ChatGPT and Codex](https://help.simplify.jobs/articles/8107058-use-simplify-in-claude-chatgpt-and-codex-mcp)
- [Applying with Autopilot](https://help.simplify.jobs/en/help/articles/1787280-applying-to-a-job-with-autopilot)
- [Get started with Autopilot](https://help.simplify.jobs/en/help/articles/1784339-get-started-with-autopilot)
- [Credits and failed applications](https://help.simplify.jobs/articles/4455305-credits-and-failed-applications)
- [Simplify terms](https://simplify.jobs/terms)
- [Greenhouse application API docs](https://github.com/grnhse/greenhouse-api-docs/blob/4dab9c1b6465d0c4db795f275a21b2e428dd3643/source/includes/job-board/_applications.md)
- [Ashby application form API (third-party mirror)](https://apis.io/apis/ashby/ashby-application-form-api/)
- [Developer report on Ashby bot checks](https://github.com/ymuromcev/ai-job-searcher/pull/113)
