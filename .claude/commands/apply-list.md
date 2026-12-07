---
description: Check the bot's apply queue with Simplify, list jobs ready to apply, and submit only the ones I approve
---

# /apply-list: the "ready to apply" list

Build a short list of jobs from the bot's apply queue, wait for my reply, and submit only what I approve
with Simplify Autopilot. Design: `docs/AUTO_APPLY_PLAN.md` (step 3).

## Hard rules

- **Never submit without my explicit yes in this conversation that names the jobs** (numbers or companies).
  "Apply all ready" (or "all ready") is also a yes: it means every job in the **Ready** section of the list
  you just showed, never the "check yourself" ones; restate them by number and company before submitting.
  "Looks good" about the list is not a yes to submit. Saving settings or tailoring a resume is not a yes either.
- **Never retry or resubmit on your own.** If a result is unknown, check status and tracker; never submit again.
- **Never confirm a pending Simplify action** (consent, authorization, question) for me: show it and wait.
- **Never invent answers** for application questions, and never add skills, tools, jobs or claims I don't have
  to a resume. Tailoring may only reorder and rephrase facts already in my resume.
- **The repo is public.** Do not write CV text, reasons, posting quotes or application history into any tracked
  file. Simplify's tracker is the record. Don't commit anything during this routine.
- I graduate in **May 2027** and will need **H-1B sponsorship** later.
- If the `simplify` MCP tools are not available, say so and stop.

## 1. Read the queue

```bash
git fetch -q origin && git show origin/main:backend/functions/state.json \
  | python3 -c "import json,sys; print(json.dumps(json.load(sys.stdin).get('_queue') or [], indent=1))"
```

Entries: `id` (`<company id>:<job id>`), `postingId` (Simplify posting ID), `employer`, `title`, `score`,
`sponsorship` (bucket from scoring), `addedAt`. If the list is empty, say "The apply queue is empty" and stop.
Skip entries older than 7 days (the bot drops them on its next save anyway).

## 2. Check each entry with Simplify

Do these per entry, and keep a short note of why each one is dropped (shown in the summary, not saved).

1. **Still open and supported:** `get_job` with the posting ID. Drop if not found, inactive/closed, or
   `auto_apply_enabled` is false (say "Autopilot not supported, apply by hand" and give the link).
2. **Not already applied**, two checks, both needed:
   - `get_job_tracker_status` with the posting ID. Drop if it is on the tracker as applied (or later).
   - `list_trackers` with `search_value` = the employer name. Compare titles: drop if a tracker entry is the
     same role (same title, or clearly the same job with a different suffix, location or req number). The same
     job can have a different posting ID (WGU on 2026-12-07 was missed by ID alone). If unsure, keep it and
     put it under doubts.
3. **Read the posting text** from `get_job`. Drop if it requires US citizenship or permanent residency, a
   security clearance (or eligibility for one), says it will not sponsor now or in the future, or requires a
   degree completed / a start date before about **June 2027**. Note the exact short phrase that decided it.

## 3. Sponsorship evidence

- Posting says it sponsors, or the bucket is `yes`: ready.
- Unclear (no wording either way): look up the employer's new H-1B approvals, from `backend/functions`:

  ```bash
  cd backend/functions && .venv/bin/python -c 'from pathlib import Path; from job_alerts.h1b import H1bLookup
  l = H1bLookup.from_file(Path("h1b_sponsors.json"))
  for n in ["Employer One", "Employer Two"]: print(n, "|", l.initial_approvals(n), "|", l.describe(n))'
  ```

  `from_file` needs a `Path`, not a string. Keep as **ready** only with **10 or more** new approvals.
  Fewer, no record, or a doubtful name match: list it under **check yourself**, not ready.

## 4. Show the list and STOP

Before the list, one line with credits left (`get_auto_apply_credits`) and the counts: queued, dropped, ready,
check yourself. Then:

```
Ready
1. <Company> — <Title> — score <n>
   <link> | Sponsorship: <posting wording, or "unclear, H-1B: 1,234 new approvals (FY…)">
   Doubts: <anything odd: location, level, start date, similar tracker entry; or "none">

Check yourself
2. ... (same fields, and why it is not "ready")

Dropped: <Company — Title: reason>, one line each
```

Then ask: "Reply with the numbers to apply to, `apply all ready`, or ask for a tailored resume preview first
(e.g. `preview 1`)."
**Stop here and wait for my reply.** Do not tailor or submit anything yet.

## 5. Tailored resume preview (only when I ask)

1. `list_resumes` to find my default resume; `copy_resume` from it with the job's posting ID.
2. `edit_resume` on the copy, truthfully: reorder bullets and skills, rephrase existing facts to match the
   posting's words. No new skills, tools, metrics, titles or experience.
3. Show only the changed lines as before/after pairs, plus the new resume's ID. Wait for my reply.
   If I reject it, use the default resume untailored.

## 6. Submit (only after my explicit yes naming the jobs)

1. `get_auto_apply_credits` and state the credits before and how many this batch uses. If too few, stop and
   say which jobs did not fit; keep the rest for later.
2. For each approved job, **one at a time**, restate: job, resume (tailored copy ID or default), and mode
   "original, Autopilot tailoring off". Then `auto_apply_to_job` with that `resume_id` and
   `settings: {"tailor": false}`. Keep the submission/application ID.
3. If Simplify returns a pending action (consent, question, authorization), show it to me and stop for that
   job. Never call `confirm_application_action` without my answer.
4. If the call errors or times out, check `get_application_status` and `get_job_tracker_status` before
   anything else. Never call `auto_apply_to_job` again for the same job in this run.

## 7. Report

Check `get_application_status` for each job, then `get_job_tracker_status`. For each job:

- **SUBMITTED** — only when status is `SUBMITTED` with a finish time **and** the tracker shows `APPLIED`.
- **FAILED** — the reason, and the link to finish it by hand (Simplify Copilot). No retry.
- **Still running** — "check later" with the link; run `/apply-list` again later or check the tracker.
  Do not resubmit. Still running after about an hour: flag it.

End with credits left.
