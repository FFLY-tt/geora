# Development plan

Written 2026-11-28. It replaces `03_progress.md` (that file is now a one line pointer; its full content is
in Appendix A at the end of this file). Update this file after every merged pull request (`CLAUDE.md`).

Labels: **[ASSUMPTION]** is a guess we have not measured. Sizes: S is under a day of work, M is one to two
days, L is three days or more, for the founder working with Claude Code [ASSUMPTION].

Phases and versions are different things. A **phase** is a stage of the business. A **version** is a
numbered release on the way. This plan is four weeks to a first launch: Phase 1 is weeks 1 and 2 (versions
0.2 and 0.3), Phase 2 is weeks 3 and 4 (versions 0.4 and 0.5). The current released state is version 0.1:
the free diagnosis on one machine.

Rules for every task (from `CLAUDE.md` and R26): one pull request does one thing, has tests including
the error cases, answers the production checklist, and is merged only when CI passes. Each task has a cost
estimate (R25). Cost has two parts: **build cost** (the founder's time, and Claude Code usage which is not
counted here) and **run cost** (the extra monthly bill). Run cost numbers are [ASSUMPTION] until the cost
records (`api_call_log`) exist. GitHub issues are not created yet.

## Honest warning about the size of the plan

Four weeks is tight for one person. Week 1 holds the foundation of the whole system. If week 1 slips, the
plan moves; do not cut tests or the approval rule to hold the date. Tasks marked **(stretch)** are the
first to move to Phase 3. Old plan items that this plan does not carry are listed in the mapping table
below so that nothing is lost silently.

## Week 1. Phase 1, version 0.2: foundation

Goal of the week: one `api` and one `worker` on PostgreSQL, every model call counted, every outside call
safe, jobs in a queue.

Order inside the week: T1.2, T1.3, T1.1, T1.4, T1.5. Reason: the providers module (T1.1) is built on top
of the safe call client (T1.2), and its cost records are written into a PostgreSQL table (T1.3), so the safe
calls and the database come first.

### T1.2 Safe outside calls and input checks (size M)
- **Goal.** One client for page fetches and provider requests: connect and read timeouts, a total time
  limit, retries with growing waits for timeouts, `429` and `5xx`, a limit per provider and per host, and
  the address safety check (public IPs only, redirect limit, body size limit). Checks of domain, company
  name and email format. Allowed origins from settings. (Old P1 and P2.)
- **Accept when.** With a fake server: a `429` then success is retried; a timeout is retried then reported;
  `localhost`, a private address and a redirect to a private address are refused; a very large body is cut
  off; 50 calls started at once stay under the limit; bad input gets a clear `422`; all existing tests
  still pass.
- **Cost.** Build: M. Run: none; it saves money by stopping lost questions and runaway calls.
- **Depends on.** None.

### T1.3 PostgreSQL and Alembic (size M)
- **Status.** Done, merged in pull request #30 (2026-11-28). The follow up fixes are in the pull requests of the
  task after it: secrets and ids, question sets in the database, and the providers module.
- **Goal.** SQLAlchemy 2 and Alembic. Tables `diagnosis_results`, `leads`, `api_call_log`, `workspaces`,
  `judgments`, `company_categories`. The result cache, the leads store and the judgment cache move from
  files to the database. CI gets a `postgres:16` service and a migration check. (Old P3 and P4.)
- **Accept when.** You start the stack on your Mac and a diagnosis result survives a restart; two processes
  see the same result; migrations apply to an empty database and roll back; CI runs against PostgreSQL; a
  database that is down gives a plain error and not a crash; a test shows that no code under the service
  writes to `state/` or `data/`.
- **Cost.** Build: L. Run: none locally; on the VPS the database is part of the VPS cost.
- **Depends on.** None for the code; the Mac database is ready.

### T1.1 Providers module and cost records (size M)
- **Goal.** One entry point for Perplexity, DeepSeek and Anthropic. Every call is written to
  `api_call_log` with workspace, provider, model, purpose, tokens, duration and estimated cost. A price
  table in git. A monthly cap per workspace. The place for a per workspace key, not used yet.
- **Accept when.** You run the existing diagnosis and `SELECT sum(cost_usd) FROM api_call_log` returns the
  cost of that run; a test with a fake provider shows the cap refusing a call and the refusal being
  logged; no module outside `providers` makes a model request (a test searches the source); results of
  the existing tests do not change.
- **Cost.** Build: M. Run: no new bill; one small table.
- **Depends on.** T1.2 (the providers module is built on the safe call client) and T1.3 (the cost records go into a table).

### T1.4 One api and one worker (size M)
- **Goal.** Merge `diagnose_service` and `agent_service` into one package with an `api` and a `worker` entry
  point (D16). Retire the Decide engine (D19). Remove the fact consistency check from the free diagnosis
  (D18) and keep it for later draft checks. Keep what the technical fix line may reuse (open question 7
  in `01_architecture.md`). The dashboard stays untouched (D17).
- **Accept when.** `uvicorn` and the worker start from one code base; the diagnosis response has the same
  shape as before except for the fact check; the retired code and its tests are gone and the rest of the
  tests pass in CI.
- **Also.** The answer capsule cache of `agent_service` (`_cache_store.py`, files under `agent_service/data/`)
  moves into the database in this task, when the two services are merged. Decided 2026-11-28.
- **Status.** Built in the pull request "Merge the two services into one api and one worker". It is marked done
  after it is merged.
- **Cost.** Build: M. Run: saves the fact check calls on every free diagnosis.
- **Depends on.** T1.3.

### T1.5 Job queue and polling API (size L)
- **Goal.** `diagnosis_jobs`, a worker that takes jobs with `FOR UPDATE SKIP LOCKED`, a heartbeat, retries,
  steps with stored output, the job key that shares running work. `POST /api/diagnoses` and
  `GET /api/diagnoses/{id}`. The front end polls and shows a plain progress line. (Old P6 and P7.)
- **Accept when.** Two identical requests at once make one job and one set of API calls; a worker killed
  in the middle is replaced and the job finishes without repeating finished steps; a job that fails 3
  times ends `failed` with a plain reason; a page reload picks the diagnosis up again from its id; the
  page text test covers the progress text.
- **Cost.** Build: L. Run: none.
- **Depends on.** T1.1 to T1.4.

## Week 2. Phase 1, version 0.3: the content line

Goal of the week: one full run of find a gap, write the page, approve it, publish it, measure again.

### T2.1 Agent runtime (size L)
- **Goal.** Tables `tasks`, `task_steps`, `approvals`, `task_log`. The status path from `proposed` to
  `measured`, with `rejected` and `failed`. The tool registry, the idempotent steps, the approval record
  with a copy of what was seen, the cost cap check.
- **Accept when.** A fake tool run shows the path in order; an acting tool refuses to run on an unapproved
  task; running a step twice makes one effect; a task that fails 3 times ends `failed`; every step is in
  the log with the task id; the workspace cap stops a task and says why.
- **Cost.** Build: L. Run: none by itself.
- **Depends on.** T1.1, T1.3, T1.5.

### T2.2 Fact library and brand voice (size M)
- **Goal.** `workspace_facts` and brand voice notes for a workspace, entered through a small form or file
  and stored in PostgreSQL. A fact has a source; a draft claim without a matching fact is flagged (R1).
- **Accept when.** You add the product facts of geora's own site; a draft test shows a claim that is not in
  the library being flagged; facts can be read back and edited.
- **Cost.** Build: M. Run: none.
- **Depends on.** T1.3.

### T2.3 Task planning from a diagnosis gap (size M)
- **Goal.** The `planning` module turns a diagnosis gap into proposed tasks, with a reason, an expected
  effect and a cost estimate each (D19).
- **Accept when.** On a saved real diagnosis the planner proposes a stable, explained list of tasks; the
  same input gives the same list (R4); a gap that has no task type gives none and says so.
- **Cost.** Build: M. Run: none. Planning is fixed rules with no model call.
- **Depends on.** T2.1.

### T2.4 Draft writer (size M)
- **Goal.** Write a full page from a task, the fact library and the brand voice, with Claude through the
  Batch API (D15). Then check the draft against the facts.
- **Accept when.** A task produces a draft with the facts checked and the unsupported claims listed; the
  call is recorded with its cost; a retry does not write a second draft; a test uses a fake provider.
- **Cost.** Build: M. Run: roughly 0.05 to 0.30 dollars a page through the Batch API [ASSUMPTION; check the
  price list at build time].
- **Depends on.** T1.1, T2.1, T2.2.

### T2.5 Approval page (size M)
- **Goal.** A front end page that lists tasks waiting for approval, shows the draft and the flagged claims,
  and lets the customer approve, edit or reject. The text follows the customer text rules.
- **Accept when.** You approve one draft and reject another and the statuses change; the page text test
  covers the new page; a task cannot be executed without this step.
- **Cost.** Build: M. Run: none.
- **Depends on.** T2.1, T2.4.

### T2.6 WordPress publish connector (size M)
- **Goal.** Publish an approved page to WordPress with its meta fields and return the public URL. Credentials
  stored encrypted per workspace. The CMS choice can change (open decision in `02_decisions.md`).
- **Accept when.** On a test WordPress site an approved page appears at the returned URL; running the step
  twice makes one page; wrong credentials give a plain error; a fake connector is used in the tests.
- **Cost.** Build: M. Run: none; a WordPress test site is free or a few dollars a month.
- **Depends on.** T2.1.

### T2.7 Re-measure after publishing (size S)
- **Goal.** After a page is live, schedule a new diagnosis and record the change against the first one,
  with the normal range of change so that noise is not claimed as an effect (positioning, point 2).
- **Accept when.** A published task moves to `measured` with a before and after and a plain sentence about
  whether the change is bigger than the normal wobble.
- **Cost.** Build: S. Run: one diagnosis per measurement, about 0.10 to 0.40 dollars [ASSUMPTION].
- **Depends on.** T1.5, T2.6.

## Week 3. Phase 2, version 0.4: links, PR and technical fixes

Goal of the week: the differentiating line exists in a first form, and a diagnosis can be shared.

### T3.1 Links and PR line, first version (size L)
- **Goal.** From stored AI answers, find the pages AI cites for the customer's category that do not mention
  the customer. Find the contact, with public work addresses only (R28). Write a pitch draft. No sending.
- **Accept when.** On geora's own diagnosis you get a ranked list of pages with the reason each was chosen,
  a contact with its public source, and a pitch draft that goes through approval; no email is sent
  anywhere in this version (a test checks that the email connector has no send path).
- **Cost.** Build: L. Run: page reads and drafts, about 0.5 to 2 dollars per workspace per week
  [ASSUMPTION].
- **First step of the skill.** The first step of the "get onto the list" skill reads the page and judges
  whether it is relevant to the customer. If it is not, the task stops and says why. Planning itself does not
  filter by relevance, so it stays fixed and free; an approver can also reject an unrelated task.
- **Depends on.** T1.5, T2.1, T2.4, and the stored answers of T3.4 for a cheap run.

### T3.2 Technical fix line, first version (size M)
- **Goal.** Produce change tickets for schema, meta tags, `llms.txt` and internal links, in plain words,
  through approval. Opening a GitHub pull request is not in this version.
- **Accept when.** For geora's own site the tickets list each file or page, the exact change and the
  reason; each ticket goes through approval; nothing is changed on the site automatically.
- **Also.** A very small WordPress plugin that registers the custom fields for the schema data and prints the
  JSON-LD in the page. The publish connector (T2.6) cannot put schema into a page by itself, so this plugin does
  it. Decided 2026-12-01.
- **Cost.** Build: M. Run: small; mostly code checks and DeepSeek, cents per site [ASSUMPTION].
- **Depends on.** T2.1.

### T3.3 Diagnosis share link (size S)
- **Goal.** A diagnosis result can be opened by a link that contains no personal data and can be turned off.
- **Accept when.** The link shows the result without the email gate for the details if the owner allows it;
  turning it off makes the link return a plain message; a result page test covers it.
- **Cost.** Build: S. Run: none.
- **Depends on.** T1.3.

### T3.4 Shared industry answers and page cache (size M, stretch)
- **Goal.** Store the 15 answers per category per day and the cited pages for 7 days, and recalculate a
  result from stored data. (Old P5.) This lowers Perplexity and fetch cost and makes T3.1 cheap.
- **Accept when.** Two companies in one category on one day make 15 Perplexity calls in total; a page cited
  for two companies is fetched once; recalculating from stored data gives the same result as the live
  run; raw tables cannot be updated.
- **Cost.** Build: M. Run: saves about 14 of every 15 Perplexity calls for a second company in a category
  on the same day.
- **Depends on.** T1.3, T1.5.

## Week 4. Phase 2, version 0.5: ready to meet customers

Goal of the week: a stranger can sign in, run the flow, and we can run it safely and bring it back from
a backup. It also holds the measurement tasks of `docs/08_value_and_measurement.md` (T4.7 to T4.14).

**Launch target changed (2026-12-01): 18 to 20 December.** The value and measurement work below must be done
before the first customer is onboarded, because a baseline can only be compared with tracking on the same engine
and model. If the date is at risk, tasks of Week 3 marked stretch move first. T4.7 to T4.14 do not move.

### T4.1 Login and workspaces (size M)
- **Status.** Done (pull requests 75 and fix/auth-hardening). Sign in with Google, a workspace check on every workspace route, owner only for
  every action that costs money, the name of the person who decides taken from the session (stored with the user id), the two open tools
  (technical package, answer capsules) behind owner sign in and daily places, and diagnosis ids that are random uuid4 only.
- **Goal.** Sign in with an email link or a standard provider (choice made when the task starts). Every
  row a customer sees is tied to a workspace.
- **Accept when.** Two users in two workspaces cannot see each other's tasks, drafts or facts (a test
  tries); a signed out request to a workspace route is refused.
- **Cost.** Build: M. Run: none, or a few dollars for an email sender [ASSUMPTION].
- **Depends on.** T1.3.

### T4.2 Abuse protection and daily caps (size M)
- **Goal.** Cloudflare Turnstile, limits per IP and per email, a daily cap on free diagnoses and caps per
  provider, all in `usage_counters`. A cost report per day and per diagnosis. (Old P8.)
- **Accept when.** A request without a valid token is refused with no job and no spend; the 11th request
  from one IP in a day is refused; at the daily cap nothing is queued; the cost report adds up to the
  `api_call_log` rows. The caps need your budget numbers (open question 4 in `01_architecture.md`).
- **Cost.** Build: M. Run: none; Turnstile is free.
- **Depends on.** T1.1, T1.3.

### T4.3 Privacy policy and terms (size S)
- **Goal.** A privacy policy and terms of use, linked from the site and the email form. They state what
  data we keep, how long, and how a person asks for deletion. CASL wording for the outreach is added when
  sending starts (Phase 3).
- **Accept when.** Both pages are live and linked; you have read them and believe they are true for what
  the product really does. This is not legal advice; ask a lawyer to check before the first paying
  customer.
- **Cost.** Build: S. Run: none; a lawyer's review is a separate cost [ASSUMPTION: a few hundred dollars].
- **Depends on.** None.

### T4.4 Docker and VPS deployment (size M)
- **Goal.** Dockerfiles for `api` and `worker`, a Compose file with `postgres` and `caddy`, a health
  endpoint that checks the database, settings documented in `.env.example`, a short runbook, a CI job that
  builds the images. Deploy to the VPS. (Old P10.)
- **Accept when.** `docker compose up` on a clean machine gives a working site over HTTPS; the health
  endpoint fails when the database is down; the runbook steps work as written.
- **Also.** After the deployment and the import on the VPS (`import_local_state.py`), delete the old files
  under `diagnose_service/state/` that were only kept as an import source (`company_categories.json`,
  `judgments/`, and `question_sets.json` once it is imported). Decided 2026-11-28.
- **Also.** The approval page `/admin` has no login until T4.1 is done (it only needs the admin token). It must not be
  deployed to the public internet before then. The deployment files leave `/admin` and the `/api/admin` routes out by
  default: the Caddy file passes through only the customer page and the diagnosis routes. Decided 2026-11-30.
  Update after T4.1 (2026-12-06): the Caddy file must also pass `/api/auth` (sign in and sign out) and the customer routes of the signed in
  pages. There is no Caddy file in the repository yet, so this is for the deployment pull request.
- **Also.** Before the first real visitor (decided 2026-12-04): create the Turnstile site in Cloudflare and put the real site key, secret key and
  IP_HASH_SALT in the production environment; set VITE_TURNSTILE_SITE_KEY for the frontend. Production refuses to start without them.
  Behind a proxy set TRUST_FORWARDED_FOR=true, or every visitor looks like the same IP and they use up each other's places.
- **Cost.** Build: M. Run: the VPS, about 5 to 10 euro a month [ASSUMPTION].
- **Depends on.** T1.4, T1.5.

### T4.5 Backups and the restore drill (size S)
- **Goal.** A daily `pg_dump` copied to Cloudflare R2 or Backblaze B2. A written restore procedure.
- **Accept when.** You restore last night's backup on a clean machine and a known result is back; the
  date of the drill is written in the runbook; a failed backup sends a visible alert.
- **Cost.** Build: S. Run: free tier or a few cents a month [ASSUMPTION].
- **Depends on.** T4.4.

### T4.6 Run geora's own site end to end (size M)
- **Goal.** Use geora's own site as customer zero: diagnosis, tasks, a published page, a pitch draft, a
  change ticket and a measurement, on the VPS.
- **Accept when.** One page of geora's own site is published through the approval flow and measured; the
  cost of the whole run is read from `api_call_log` and written in `05_dev_plan.md`, replacing the
  assumptions in this plan.
- **Also.** This is where the WordPress connector (T2.6) is tested against a real WordPress site: geora's own
  WordPress website. The test on WordPress Playground is not done. Decided 2026-12-01.
- **Cost.** Build: M. Run: the real number is the output of this task.
- **Depends on.** T4.1 to T4.5 and the tasks before.

### T4.7 Choose and fund the tracking engine (size S)
- **Goal.** Perplexity is the tracking engine (D23). Read its current official price, write the cost of one
  customer (baseline 2 rounds x 90 answers, then 90 answers a week) in this file, set a monthly cap for it in
  `usage_counters`, and write down the model name the provider returns.
- **Accept when.** The number is in this file with its date and source; a call over the cap is refused with no
  spend; the model name and version is stored with each answer.
- **Cost.** Build: S. Run: the engine bill. First estimate [ASSUMPTION]: about 270 answers in the first week and
  about 360 answers a month after that, per customer; the price per answer comes from the price page when the task
  starts.
- **Depends on.** T1.1, T1.3.

### T4.8 Tiered question sets and the names rule (size M)
- **Goal.** Question sets of 15 questions in three tiers of 5 for the free diagnosis, and a tier field on every
  question. The rule of D28: no own name anywhere, competitor names only in tier 3. A check refuses a set that
  breaks the rule.
- **Accept when.** A test builds a set with the own name, and one with a competitor name in tier 1, and both are
  refused; a valid set is stored read only with a version; the shared answers of D6 still work for tier 1 and 2.
- **Cost.** Build: M. Run: none beyond the free diagnosis calls, which stay at 15 questions.
- **Depends on.** T1.3.

### T4.9 Paid tracking spec and the locked baseline (size L)
- **Goal.** For a workspace: 15 tiered questions plus 15 questions about its own use cases, written by the
  employee, confirmed by the customer, then locked. Each weekly round asks the 30 questions 3 times. The baseline
  is two rounds in the first week with the same spec, combined, then locked and stored with the question set
  version, the engine, the model name and version, and the dates. The customer can open the raw data.
- **Accept when.** A locked set cannot be edited (a test tries); a round that is repeated by a retry does not add
  answers twice; a baseline stores all its metadata; the raw answers are readable through a customer route; a
  changed set runs next to the old one for 4 weeks (D27).
- **Cost.** Build: L. Run: the first week 180 answers for the baseline and 90 for the first tracking round, then
  90 answers a week per engine [ASSUMPTION], counted in `api_call_log` and held by the cap of T4.7.
- **Depends on.** T4.7, T4.8, T4.1.
- **Status (2026-12-02).** The part that works without login is built (pull request AH): the tracking set of a workspace
  (30 questions: the 15 approved category questions word for word, and 15 about the customer, a draft that is reviewed in
  `/admin` and then locked), the rounds (30 questions times 3 separate answers, stored one by one, the model version stored
  with each answer, cost from `api_call_log`), the two round baseline (the gap is `TRACKING_BASELINE_GAP_DAYS`, 2 by default),
  its lock and the difference between the rounds as the measured wobble. Not built yet: the customer's own confirmation and
  the customer route for the raw answers (both wait for T4.1 login), the weekly round after the baseline, and the 4 week
  parallel run of a changed set (D27). A tier 3 question of the category that names the customer is kept in the set and marked
  as not asked, so a set can have fewer than 30 asked questions.

### T4.10 The combined rate and its normal range (size M)
- **Goal.** Compute the combined mention rate over the 30 questions, the 4 week rolling line, and the normal range
  by cluster bootstrap over questions (D26). Per question rates are returned flagged "changes a lot".
- **Accept when.** A test with a known set gives a known range; a test where all 3 answers of a question agree gives
  a wider range than the same count treated as independent; the same data always gives the same range (fixed
  seed); the normal wobble from the two baseline rounds is returned.
- **Cost.** Build: M. Run: none; it is a calculation on stored data.
- **Depends on.** T4.9.

### T4.11 Two report states and the two step milestone (size M)
- **Goal.** A report with two states. Not yet mentioned (baseline near 0): certain delivery and process signals
  lead. Mentioned: the trend against the baseline leads. The first mention is a milestone in two steps: "first
  seen, watching" and, after two weeks in a row, "seen again".
- **Accept when.** Tests cover both states and both steps, including a mention that disappears after the first
  step; the report text passes the customer text rules and uses the words rules of `docs/08_value_and_measurement.md`
  section 4.
- **Cost.** Build: M. Run: none.
- **Depends on.** T4.10.

### T4.12 The delivery list page (size M)
- **Goal.** A page that lists what geora delivered in a month: published pages with title and link, technical
  fixes with before and after, facts made consistent, each item with its evidence. Built from the approvals that
  are already kept.
- **Accept when.** A published task appears with its link; an item without evidence is not listed as delivered; the
  count on top equals the rows; a customer sees only the rows of their own workspace.
- **Cost.** Build: M. Run: none.
- **Depends on.** T2.6, T4.1.

### T4.13 The words rules in CLAUDE.md and in the text test (size S)
- **Goal.** The "Words we never use" rules (R38) are checked by the existing text tests for customer text and for
  the backend text of reports, not only written down. The list of banned phrases is held in one place.
- **Accept when.** A test with a rank promise, a citation guarantee and "AI will recommend you" fails; the same
  test passes for the approved wording.
- **Cost.** Build: S. Run: none.
- **Depends on.** None.

### T4.14 The one snapshot line on the free diagnosis result (size S)
- **Goal.** The result page says it is one snapshot, with the final words approved by the owner. Draft: "This is one
  snapshot. Weekly tracking measures 90 answers to show the real trend."
- **Accept when.** The line is on the result page; `pageText.test.js` passes with it; the owner has approved the
  words.
- **Cost.** Build: S. Run: none.
- **Depends on.** None. The words need the owner's approval first.

### T4.15 Email the result of a check that waited for review (size S)
- **Goal.** A visitor who left an email while a check waited for the questions of a new kind of product gets the result
  by email when it is ready. Today the address is kept on the job (`notify_email`) and `jobs.pending_notifications()` lists
  who is waiting for a mail; nothing sends it (D29).
- **Accept when.** A finished job with an email sends one mail with the link to the result and sets `notified_at`;
  sending twice is impossible; a mail that fails is tried again a limited number of times; the text follows the rules in
  `CLAUDE.md`.
- **Cost.** Build: S. Run: the price of the mail service, a few cents per hundred mails [ASSUMPTION].
- **Depends on.** The mail service chosen in T4.4.

### T4.16 Guide a logged in paying customer from the free page to the weekly report (size S)
- **Goal.** A paying customer who is logged in and opens the free page sees a link to the weekly tracking report and not
  the free form (R45).
- **Accept when.** A test with a paying account shows the link; a visitor without an account sees the free page as before.
- **Cost.** Build: S. Run: none.
- **Depends on.** T4.1 and T4.9.

## Phase 3 and later (not scheduled)

- Send PR emails automatically: Gmail authorization, CASL checks, follow ups, an unsubscribe list.
- More CMS connectors (Webflow and others), and GitHub pull requests for technical fixes.
- Google Search Console (reading).
- More AI engines in the measurement.
- Automatic rewriting of existing pages.
- Customer own API keys, using the place the providers module keeps.
- Scripts and old agent cache (old P9): `batch_diagnose`, `stability_audit` through the repository
  interface, and the last file caches.
- Billing and plans.
- From `docs/08_value_and_measurement.md`: a ChatGPT engine for tracking, after its own cost estimate (30 questions
  x 3 samples x 4 weeks at its current official price), then Gemini.
- AI crawler data: check what Cloudflare already offers first, then a small WordPress plugin. Crawler visits by bot,
  pages crawled, time from publishing to pick up, and the list of pages crawlers ask for that do not exist.
- One tap approval on the phone, with a preview.
- The customer home page: certain delivery first, then process signals, then the trend.

## Known issues of the agent line (added 2026-12-01)

1. **A retry can overwrite a change the customer made.** Writing a draft again for the same task replaces the
   draft. The customer's edits are lost only in a retry of the same task. Accepted on 2026-12-01.
2. **`ToolRegistry` parameter names are not tidy.** They are left as they are until there is a second tool that is
   offered to the outside. Then they are made consistent.

## Mapping from the old plan P1 to P10

| Old | Where it goes now |
|---|---|
| P1 settings and input safety | T1.2 |
| P2 one client for outside calls | T1.2 (and T1.1 for the model calls) |
| P3 PostgreSQL, results and leads | T1.3 |
| P4 judgments, categories, question sets | T1.3 (judgments, categories). The rule that question sets are read only stays. |
| P5 raw data, shared answers, page cache | T3.4 (stretch) |
| P6 job queue and worker | T1.5 |
| P7 front end polling | T1.5 |
| P8 cost control and abuse protection | T1.1 (cost records) and T4.2 (limits, Turnstile) |
| P9 scripts and the agent service | T1.4 (merge) and Phase 3 (scripts) |
| P10 packaging and deployment files | T4.4 |

---

# Appendix A. Progress and the first plan (from `03_progress.md`)

Kept as it was on 2026-10-31. Updates since then:
- `docs/product_positioning.md` exists since 2026-11-28 (known issue 2).
- A local PostgreSQL 16 now also runs on the owner's Mac with the `geora` database and the `geora_app`
  user (known issue 4). The CI Python version is 3.13.13 and the Mac has 3.13.18 (changed from 3.12.16 on 2026-11-28).
- The first plan below (P1 to P10) is reorganized into the tasks above. Its acceptance texts still apply
  to the tasks that took them over.

Updated after every merged pull request. Last update: 2026-10-31, after pull request #24 was merged and
the architecture plan (this pull request) was written.

## Where we are

The free diagnostic tool works end to end on one machine. It is a prototype in how it runs, and a solid
product in what it measures. The architecture work in `01_architecture.md` is about the first part.

### Done

| Area | State |
|---|---|
| Question sets | 5 categories, 15 neutral buying questions each, frozen, version 4. No product, company or brand names. Created and refreshed by `scripts/question_sets.py`, checked by rules and an LLM review. |
| Citation visibility | 15 different questions asked once each (method v4). Mention rate with a Wilson interval. The shared mention rule is `classify_mention`, also used for the optional competitor counts. |
| Evidence density | Rule based, no LLM (v3.2). Known limits in `docs/evidence_rules_known_limits.md`. |
| Topic relevance, content recency, technical readability | Working. Judgments are cached by input hash. |
| Fact consistency | Five fixed fields, 3 runs and a vote, official text with spaces kept between elements. |
| Layered diagnosis | Sources grouped by kind of website (rules, no LLM), pages checked live. Known limits in `docs/source_layers_known_limits.md`. |
| Result page | Headline, range, optional competitor list, two bar blocks ("Where AI looked for answers", "Is your website ready for AI?"), "Show details" with an email box. |
| Customer text rules | In `CLAUDE.md`. Checked by `frontend/diagnose/src/pageText.test.js` on four saved real results. Backend written text is held to the same rules. |
| Reproducibility | Frozen question sets, versioned methods, stored judgments, provenance in every result, `scripts/compare_runs.py`. |
| Tests and CI | All existing backend and front end tests, all offline. CI runs them and builds both front ends. |

### Merged pull requests that shaped the current state

#21 fact consensus, #22 customer facing copy, #23 source layer diagnosis, #24 final diagnose (15 questions,
competitors, buying questions without product names, plain text rules, the two bar blocks).

## Known issues

1. **The service is not production ready.** 38 gaps are listed in `01_architecture.md`, section 14: 16 high,
   15 medium, 7 low. The most important are local state files, a request that waits minutes, no retries and
   no limits on external calls, a server side request forgery risk, and no cost cap.
2. **`docs/product_positioning.md` is missing.** It was not in the repository or in the working folders on
   2026-10-31. `CLAUDE.md` already tells everyone to read it before customer facing work. The owner needs to
   add the file.
3. **`docs/source_layers_known_limits.md` is out of date.** It says each question is asked three times and
   talks about five independent samples. The method now asks 15 different questions once.
4. **PostgreSQL 16 is installed on the owner's machine** (`psql (PostgreSQL) 16.15`, checked 2026-10-31). The
   geora database and user are not created yet; the owner does that by hand, and the connection string goes
   into `backend/.env`. CI has no PostgreSQL service yet; P3 adds `postgres:16`.
5. **A new category is created while a diagnosis runs.** This writes configuration at run time and will not
   be allowed in production. See `01_architecture.md`, open question 1.
6. **`topic_relevance` judges 15 questions one after another.** A fresh run takes a minute or more longer
   because of that.
7. **Unused code.** `frontend/diagnose/src/utils/provenance.js` has no user now.
8. **`KNOWN_PRODUCT_NAMES` is written by hand** and will miss names. It is our own judgment and easy to extend.
9. **Pages that could not be opened.** Some third party sites block our requests. These pages are left out of
   the bars, which is correct but means the bars can show fewer pages than AI read.
10. **A kill in the middle of the "answering the questions" step is paid for again.** That step stores its
    output only when all 15 answers are done. A worker that dies half way repeats the paid calls. Fix when real
    paid volume exists: store each answer on its own as it arrives.
11. **No daily budget and no limit per IP yet.** Both wait for T4.2. Until then the api must not be reachable
    from the public internet.
12. **A page reload loses the competitor list.** The list is kept only in the open page and sent with each
    status request. After a reload the result shows no competitor part until the form is filled in again.
13. **The planner does not know pages AI cites that the customer should try to get onto.** For example pages
    that appear only in answers about competitors. The planning rules do not cover them (T2.3).
14. **The planner counts "pages AI used" for the own website rule.** The diagnosis has no "mentions" number
    for the customer's own site, because every page of it counts as a mention, so the rule uses how many of
    its pages AI used (T2.3).
15. **Claims about competitors in a comparison page are not checked.** The fact check only covers claims about
    the customer's own product. The check of competitor claims against the competitor pages is planned for Phase 3.
    Until then a person must read what a comparison page says about the competitor before approving it.

### Waiting for the real engine

These need one real diagnosis with a paid answer engine. They are not done and must not be guessed.

- Step 0: one real diagnosis, with timing of every step.
- Cost calibration: replace the estimated cost per diagnosis with the measured one.
- Progress weight calibration: set the share of each step from the measured times.
- Whether the steps should run in parallel: decide from the measured times.

## Next steps

Nine small pull requests, in this order. Each one can be tested on its own and merged on its own, and each
leaves the product working. Every pull request description answers the production checklist from
`CLAUDE.md` and lists which gaps (G numbers in `01_architecture.md`, section 14) it closes.

Order reasons: P1 and P2 need no database and remove the biggest risks early. P3 to P5 move state into
PostgreSQL step by step, results first because they are the simplest. P6 and P7 change how a diagnosis runs
and how the page asks for it. P8 adds cost control. P9 brings the scripts and the agent service along. P10
packages it.

### P1. Settings and input safety

- **Does.** Settings per provider (timeouts, limits) read from environment variables. Checks for the domain
  (format, length), the company name (length) and the email (format). Allowed origins for CORS from settings.
  Update `docs/source_layers_known_limits.md`.
- **Does not.** No database, no new endpoints, no behavior change for valid input.
- **Closes.** G26, G35, G39.
- **Accept when.** Bad input gets a clear `422` with a plain message; valid input behaves as before; the
  allowed origins come from the environment and the defaults are safe; all existing tests pass; new tests
  for each input rule, including the empty and the very long case.

### P2. One client for external calls, and diagnosis logging

- **Does.** A module in `shared/` for Perplexity, DeepSeek and page fetches: a limit per provider,
  separate connect and read timeouts, a total time limit, retries with growing waits for timeouts, `429` and
  `5xx` (respecting `Retry-After`), a safety check for page addresses (public IPs only, redirect limit,
  body size limit), and a hook that records each call. A diagnosis id in a context variable and JSON logs.
  All nine places that call out use the client.
- **Does not.** No database (the call hook writes to the log only), no change to scores or text.
- **Closes.** G13, G14, G15, G24, and the hook of G17.
- **Accept when.** A fake server shows: a `429` then success is retried and returns the answer; a timeout is
  retried then reported; a private address, `localhost` and a redirect to a private address are refused;
  a huge body is cut off; the limit per provider holds when 50 calls are started at once; logs of one
  diagnosis can be found by its id; results of the existing tests do not change.

### P3. PostgreSQL foundation, results and leads

- **Does.** SQLAlchemy 2 and Alembic set up. Tables `diagnosis_results`, `leads`, `api_call_log`. The 24 hour
  result cache and the leads store move to PostgreSQL. The development database is the local PostgreSQL 16
  (an optional Docker Compose file may be added). CI gets a
  PostgreSQL 16 service (`postgres:16`) and a migration check. `DATABASE_URL` in settings. Remove `result_cache.py`,
  `leads_store.py` and their `data/` folder use.
- **Does not.** No queue, no new API shape, no change to judgments or question sets.
- **Closes.** G1, G4, G7, G9, G28, and the storage half of G17.
- **Accept when.** The same request gives the same response as before; a result survives a restart; two
  processes see the same result; saving the same result twice makes one row; invalid email is refused;
  migrations apply to an empty database and roll back; CI runs against PostgreSQL; tests cover a database that
  is down (a plain error, not a crash).

### P4. Judgments, categories and question sets

- **Does.** The judgment cache and the company to category assignments move to PostgreSQL. Question sets are
  read only from git; the service never writes them. A company with no known category ends with a plain
  status. `scripts/question_sets.py` stays the only way to add or change a set and gets a command to register a
  new category.
- **Does not.** No change to the questions or to any score. No raw data tables yet.
- **Closes.** G2, G3, G6, G21, G33.
- **Accept when.** No code under `diagnose_service` writes to `state/` (a test searches for it); two companies
  of one new category at the same moment cannot create two categories; a stored judgment is reused; a new
  judgment is written once; an unknown category gives the plain status and no API spend; all question set
  tests pass.

### P5. Raw data, shared industry answers, shared page cache

- **Does.** Tables `raw_ai_responses`, `raw_pages`, `industry_answers`, `page_cache`. The 15 answers of a
  category are fetched once per UTC day and shared. Cited pages are stored and shared for 7 days. Each
  company is checked against the stored data. Raw data is inserted only. Add a script that recalculates a
  result from stored data.
- **Does not.** No queue, no new API shape. The answer day bucket and the 7 days are settings.
- **Closes.** G16, G20, G30, and half of G29.
- **Accept when.** Two companies in one category on one day make 15 Perplexity calls in total; a page cited
  for two companies is fetched once; recalculating from stored data gives the same result as the live run
  (a test compares them); rows in the raw tables cannot be updated (a test tries); the numbers of a
  diagnosis do not change because of caching except where the cache time says so.

### P6. Job queue, worker and the new API

- **Does.** `diagnosis_jobs` and the worker with `FOR UPDATE SKIP LOCKED`, heartbeat and retry. Steps with
  stored output. The job key and sharing of a running job. `POST /api/diagnoses` returns an id and
  `GET /api/diagnoses/{id}` returns the status, a progress label and the result. Competitors are applied per
  request. The old synchronous `POST /api/diagnose` route was removed.
- **Does not.** No front end change, no abuse limits yet.
- **Closes.** G8, G10, G11, G19, G22, G23, G25, G38. (G37, the hand written product name list, stays as it is.)
- **Accept when.** Two identical requests at once make one job and one set of API calls; a worker killed in
  the middle of a job is replaced and the job finishes without repeating finished steps; a job that fails 3
  times ends as `failed` with a plain reason; 20 jobs started at once all finish and respect the provider
  limits; the web service answers while jobs run; tests for each of these.

### P7. Front end polling

- **Does.** The page starts the diagnosis, then asks for status every 2 to 3 seconds and shows a plain
  progress line. The API address comes from build settings. Errors and a lost connection get plain messages.
  Remove the unused `provenance.js`.
- **Does not.** No change to the result page, no change to the text rules.
- **Closes.** G12, G36.
- **Accept when.** A page reload during a diagnosis picks it up again from the id; progress text follows the
  customer text rules and the page text test covers it; a failed job and a network error show plain
  messages; polling stops when the page is closed; the front end tests and build pass.

### P8. Cost control and abuse protection

- **Does.** Cloudflare Turnstile on the form and verified by the service. Limits per IP and per email per
  day, a daily cap on diagnoses, caps per provider, all in `usage_counters`. A cost report from
  `api_call_log` (per diagnosis and per day). Plain "we are busy" message at the cap.
- **Does not.** No login, no payment.
- **Closes.** G17 (report), G18.
- **Accept when.** A request without a valid token is refused with no job and no spend; the 11th request from
  one IP in a day is refused; at the daily cap nothing is queued; the cost report adds up to the
  `api_call_log` rows; limits can be changed by settings without a deploy of code; tests for each limit.
  The values need the owner's budget (open question 4).

### P9. Scripts and the agent service

- **Does.** One shared function `run_diagnosis` used by the worker, `batch_diagnose.py` and
  `stability_audit.py`, with a switch for no database (an in memory repository). The audit bypasses the cache
  through the repository, not by patching names. The batch output has the same shape as the live result.
  `agent_service/_cache_store.py` moves to PostgreSQL.
- **Does not.** No change to what the scripts measure.
- **Closes.** G5, G31, G32, the rest of G29.
- **Accept when.** `batch_diagnose` output equals the live response for the same input; the stability audit
  runs without patching engine names; the agent service passes its tests on PostgreSQL; no file state is left
  in either service.

### P10. Packaging and deployment files

- **Does.** Dockerfiles for the web service and the worker, a health endpoint that checks the database,
  settings documented in `.env.example`, a short runbook (start, migrate, roll back, read the logs, read the
  cost report). A CI job that builds both images.
- **Does not.** No choice of hosting platform.
- **Closes.** The deployment part of `01_architecture.md`, section 12.
- **Accept when.** Both images build in CI; a container started from each image runs against a test
  PostgreSQL; the health endpoint fails when the database is down; the runbook steps work on a clean machine.

### Not planned yet

Billing, accounts, the paid Content agent and Monitor, and the sales material are outside this plan. Read
`docs/product_positioning.md` before planning them.
