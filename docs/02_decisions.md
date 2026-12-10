# Technical decisions

One entry per decision. Each entry has: the decision, the reason, what was considered and not chosen,
and when to think again. Decisions are written on 2026-10-31 unless another date is given. New decisions
are added at the end. A decision that is replaced is not deleted: a new entry says which one it replaces.

Labels: **[ASSUMPTION]** is something we guessed and have not measured.

## D1. PostgreSQL for all state, instead of DuckDB or local JSON files

**Decision.** All state lives in PostgreSQL: jobs, results, caches, raw data, emails, usage counts.
The servers keep no state on disk.

**Reason.**
- Many requests write at the same time. PostgreSQL handles concurrent writers, transactions and unique
  constraints. These are what remove the problems G1, G4, G19 and G21 in `01_architecture.md`.
- Managed PostgreSQL has backups, which personal data (emails) and paid raw data need.
- The owner requires PostgreSQL (`00_requirements.md`, R16).
- The queue, the results and the caches can change in one transaction.

**Considered and not chosen.**
- Local JSON files (today): no safe concurrent writes, lost when a container restarts, the whole file is
  read for each lookup.
- DuckDB: very good for analysis of a file by one process. It is not built for many writers from several
  processes, and managed hosting for it is limited.
- SQLite: the same one writer limit, and the file lives on one machine.
- A document database: our data is relational (jobs, results, raw data, counters) and needs constraints.

**Think again when.** Writes per second or data size are beyond what one managed PostgreSQL handles
comfortably (not expected at the sizes in `01_architecture.md`, section 2 [ASSUMPTION]).

## D2. A PostgreSQL queue, instead of Redis and Celery

**Decision.** Jobs are rows in `diagnosis_jobs`. Workers take them with
`SELECT ... FOR UPDATE SKIP LOCKED`.

**Reason.**
- At 300 jobs a day the load is tiny for PostgreSQL.
- One service fewer to run, pay for, secure and monitor.
- A job and its data change in one transaction, so a job is never "done" without its result.
- Easy to inspect with SQL.

**Considered and not chosen.**
- Redis with a queue library: needs another service and a second place where state can be lost or
  disagree with the database.
- Celery: a large tool with its own broker, serialization and retry model. We need about 100 lines of
  queue code, and we need our own step and heartbeat rules anyway.
- A cloud queue service: ties us to one platform.

**Think again when.** Jobs per second grow into the dozens, we need delays and priorities across many
queues, or workers spend noticeable time waiting on the lock. Then move the queue to Redis. The job table
stays as the record.

## D3. Polling instead of WebSocket

**Decision.** The browser asks `GET /api/diagnoses/{id}` every 2 to 3 seconds.

**Reason.**
- A diagnosis takes 1 to 3 minutes. A 2 to 3 second delay in showing progress does not matter.
- Polling is stateless: any web process can answer, a reload of the page just asks again, and it works
  through every proxy.
- WebSocket needs sticky connections or a message bus between processes, and reconnect logic.

**Considered and not chosen.** WebSocket, server sent events: more moving parts for no real gain at this
duration.

**Think again when.** We show live detailed progress (for example every page as it is read), or polling
load becomes a real cost. At 20 users polling every 2.5 seconds that is 8 cheap reads a second.

## D4. Keep FastAPI and React

**Decision.** The web service stays FastAPI with Pydantic. The front end stays React with Vite.

**Reason.** They work, they have tests, and the owner knows them. Nothing in the target design needs a
different framework. Replacing them would cost time and add no value to the goals in section 1.

**Considered and not chosen.** Django (more than we need, and a rewrite), Next.js (server rendering is not
needed for a tool behind a form).

**Think again when.** We need server side rendering for search engine traffic on the result pages.

## D5. SQLAlchemy 2 and Alembic

**Decision.** Database code uses SQLAlchemy 2 (Core and typed ORM models) with the `psycopg` 3 driver.
Schema changes are Alembic migrations kept in git and run as a separate deploy step.

**Reason.**
- Schema changes are reviewed in pull requests and are repeatable on every machine and in CI.
- SQLAlchemy 2 is the standard tool, with good typing and PostgreSQL features (`FOR UPDATE SKIP LOCKED`,
  upserts, JSONB).
- The same models serve the web service, the worker and the scripts.

**Considered and not chosen.** Hand written SQL files and a migration script (we would rebuild Alembic
badly), an ORM with its own migrations tied to a framework we do not use, raw `psycopg` everywhere (no
shared models).

**Think again when.** The ORM gets in the way of a hot query. Then use Core or plain SQL for that query.

## D6. Industry answers are shared between companies

**Decision.** The 15 Perplexity answers for one category on one UTC day are fetched once and stored. Every
company in that category is checked against the same stored answers.

**Reason.**
- The question sets contain no company name (see the product name rule in `04_interview_qa.md`), so the answers do
  not depend on the company. Fetching them again for each company wastes money.
- It cuts Perplexity calls from 15 per diagnosis to 15 per category per day. This is the main saving,
  because the API cost is the bottleneck.
- Two companies in one category are then measured on identical answers, which makes a comparison fair.
- It gives reproducibility: the answers are stored, so the numbers can be recalculated.

**Considered and not chosen.**
- Fetch for every company (today): costs more and gives two companies different samples of a noisy source.
- A longer sharing time than a day: answers would age and hide real change in how AI answers.

**Think again when.** A category has many companies with one company asking for a fresh run. Or if the
questions start to contain company specific words (they must not, see the product name rule).
Also if the owner prefers a rolling 24 hours instead of a UTC day (question 3 in section 15, "Open questions for the owner", of `01_architecture.md`).

## D7. Cloudflare Turnstile against abuse

**Decision.** A Turnstile token is required to start a diagnosis and is verified by the web service.
It comes together with limits per IP and a daily cap.

**Reason.** The free diagnosis spends real money for anyone who calls it. A human check stops simple scripts
at no cost to honest users and without a login. Turnstile is free and is mostly invisible to the user.

**Considered and not chosen.**
- Only an IP limit: easy to get around, and many honest users share an IP.
- A login before the first diagnosis: loses users at the most important step.
- reCAPTCHA: more intrusive for users and has data privacy concerns.
- An email check first: later, as an extra limit (open question 5).

**Think again when.** Bots get through Turnstile, or we add accounts. Then a stricter plan or login.

## D8. A managed database

**Decision.** Use a managed PostgreSQL service. The platform is chosen later.

**Reason.** Backups, security updates, failover and monitoring are the job of the service, not of a team of
one. Personal data and raw data must not be lost. The cost of a small managed instance is small next to
the API cost.

**Considered and not chosen.** Running PostgreSQL ourselves on a server or in a container: cheaper on paper
and costs time and risk the first time a disk fills or a backup is missing.

**Think again when.** Cost of the managed service grows beyond the cost of running it ourselves, or a data
location rule requires it.

## D9. Question sets and rule lists stay in git, read only at run time

**Decision.** Question sets and the lists of rules are versioned files in git. The services read them and
never write them. Companies' categories are data and go to PostgreSQL.

**Reason.** A question set is the test itself. It must be reviewed, versioned and the same everywhere
(R4, R5). A change goes through a pull request. Writing it at run time (today) made two machines able to
have different tests.

**Considered and not chosen.** Question sets in the database: easy to change at run time and hard to
review, and two environments could drift. Generating at run time: see G3.

**Think again when.** We have so many categories that a pull request for each is too slow. Then an admin
tool that writes a reviewed draft into git.

## D10. One shared client for external calls

**Decision.** Every call to Perplexity, DeepSeek and web pages goes through one module in `shared/` with
limits per provider, timeouts, retries, a page safety check and a call log.

**Reason.** Fixing timeouts, retries and limits separately in nine places is how problems come back
(R17). One place gives one set of tests and one place to count cost.

**Considered and not chosen.** A retry decorator on each function (the limits would still be per request);
an HTTP library with its own retry only (no limits, no log).

**Think again when.** We use several workers and need a limiter shared between processes (then it moves
to PostgreSQL).

## D11. Raw data is kept, append only

**Decision.** Raw AI replies and raw page bodies are stored compressed in PostgreSQL and never updated.

**Reason.** A result can be recalculated and explained later, and a rule change can be tested against real
stored data without new API calls. It is the base for R4.

**Considered and not chosen.** Keep only the final result (today): the cost of an API call is lost and the
result cannot be checked later. Store raw data as files: state on a server disk.

**Think again when.** Raw data size becomes a cost [ASSUMPTION]. Then move bodies to object storage and
keep the pointer.

# Decisions added on 2026-11-28 (digital employee direction)

The positioning changed (`product_positioning.md`, requirements R21 to R28). These entries follow the same
format. Where one replaces an earlier decision, it says so; the earlier entry stays as it is.

## D12. The product is a digital employee, not a diagnosis tool

**Decision.** geora does the SEO and GEO work for B2B SaaS companies in three lines: content, technical
fixes, and links and digital PR. The free diagnosis finds the work and measures the effect. It is the
way in, not the product.

**Reason.**
- Automatic article writing is cheap and crowded, and a diagnosis alone is a list nobody acts on. The
  work itself is what a customer pays for.
- Links and PR are almost untouched by software, and our data (which pages AI cites) is exactly what
  that work starts from.

**Considered and not chosen.**
- A diagnosis and monitoring product: easy to copy, and the customer still has to do the work.
- A content writer only: the most crowded part of the market.

**Think again when.** Customers use the diagnosis but do not approve tasks, which would say the work is
not what they want to buy.

## D13. One VPS with Docker Compose, self hosted PostgreSQL and tested backups (replaces D8)

**Decision.** Run `api`, `worker`, `postgres` and `caddy` with Docker Compose on one small VPS (for
example Hetzner). Caddy provides HTTPS. A daily `pg_dump` goes to Cloudflare R2 or Backblaze B2. Once a
month the backup is restored on a clean machine. A managed PostgreSQL is the upgrade path and needs only a
new `DATABASE_URL`.

**Reason.**
- Cost: the founder works alone with no customers yet, and the fixed cost should be small [ASSUMPTION: a
  small VPS is about 5 to 10 euro a month, against a managed database plus a container platform that
  costs several times more].
- With a daily dump and a monthly restore drill, the data loss risk is limited to one day and is tested,
  not hoped for.
- Nothing in the code depends on the database being on the same machine, so the move later is a settings
  change.

**Considered and not chosen.**
- Managed PostgreSQL from day one (D8): safer operations, higher fixed cost before the first customer.
- A container platform: convenient, and costs more than a VPS at this size.

**Risks accepted.** The founder is the administrator. One machine is one point of failure. Operating
system updates are the founder's job.

**Think again when.** The first paying customers arrive, a data location rule requires it, or a lost day of
data would hurt a customer. Then move to a managed PostgreSQL first.

## D14. No customer own API keys yet, but the providers interface keeps the place

**Decision.** geora pays for model calls by default, with a monthly cap per workspace. Customer own keys
are not offered now. Every model call goes through the `providers` module, which has a place for an
encrypted key per workspace and shows only the last four characters in logs.

**Reason.**
- Own keys add support work (invalid keys, limits, billing questions) before we know that customers ask
  for them.
- Building the single entry point now costs little and also gives us cost counting and caps, which we need
  anyway (R25).
- Offering own keys later is then settings work, not a rewrite.

**Considered and not chosen.** Own keys now (more surface and risk, no demand yet). Calling providers
directly from each module (the cost and the cap would be counted in many places, and own keys would
be a rewrite).

**Think again when.** A customer will not buy without using their own key, or the model bill per
customer is higher than the price allows.

## D15. Claude for text the customer sees, DeepSeek for internal judgments

**Decision.** Pages and other text that a customer reads or that is published use Anthropic Claude, sent
through the Batch API because drafting is not urgent. Internal judgments (relevance, classification,
checks) use DeepSeek. The free diagnosis keeps Perplexity for the AI answers it must measure.

**Reason.**
- Quality of customer visible writing is the product, and it is worth the higher price per token.
- The Batch API is cheaper for work that can wait (the saving is about half [ASSUMPTION], check the
  price list when building).
- Internal judgments are many and small, where the lower DeepSeek price matters and the customer never
  sees the text.

**Considered and not chosen.** One model for everything (either too expensive for judgments or too weak
for writing). Claude for judgments (price). DeepSeek for drafts (quality risk on the customer facing part).

**Think again when.** Real cost records (`api_call_log`) show the split is wrong, or a model gets
noticeably better or cheaper.

## D16. Merge `diagnose_service` and `agent_service` into one api and one worker

**Decision.** One code base with an `api` process and a `worker` process, built from the same image.

**Reason.** Two services share the same database, providers and rules and would duplicate settings, clients
and deploys. One owner can run two processes, not two products. It also matches the queue design in
`01_architecture.md`.

**Considered and not chosen.** Keep two services (more to deploy and keep in step). Many small services
(far more than one person can run).

**Think again when.** A part needs to scale or fail on its own, or a second team works on it.

## D17. The dashboard front end is deleted

**Decision.** Deleted. `frontend/dashboard` is gone from the repository and from CI. The customer page lives in
`frontend/diagnose/workspace`. It was paused before; the customer page made its future clear.

**Reason.** The first customers need the diagnosis page and an approval page. A second front end is cost
without a user.

**Think again when.** The approval page and the weekly proof need a place to live that the diagnosis page
should not hold.

## D18. Fact consistency leaves the free diagnosis

**Decision.** The fact consistency check (five fixed fields, three runs and a vote) is not run in the free
diagnosis. It is used where it matters: as the check on drafts against the workspace's fact library.

**Reason.** It is the most expensive part of the free path in calls, and a visitor gets little from it
before they are a customer. As a check on what we write for a customer it protects the customer (R1).

**Considered and not chosen.** Keep it in the free diagnosis (cost on every visitor). Drop the check
completely (the part that guards against wrong claims in our own writing).

**Think again when.** The free diagnosis needs it to explain a result, or the cost records show it is cheap.

## D19. Retire the Decide engine and replace it with a task planning module

**Decision.** The old Decide engine in `agent_service` is retired. A new `planning` module turns a diagnosis
gap into proposed tasks for the runtime.

**Reason.** Decide ranks fixes as advice. The employee needs tasks with a type, an input, an approval and a
measurement, which is a different shape. Bending the old engine to this would be the patching that R17
rules out.

**Considered and not chosen.** Extend Decide (wrong shape, tied to the old service).

**Think again when.** Planning needs a ranking idea from the old engine. Take the idea, not the code.

## D20. Daily budget of the free diagnosis

**Decision.** All free diagnoses together may spend 5 US dollars a day. One IP address may start 3 free
diagnoses a day. The owner confirmed both numbers on 2026-11-28.

**Reason.** The free diagnosis spends real money for anyone who can reach it (D7). A fixed daily total
means the worst day has a known cost. The numbers come from the cost estimates in `05_dev_plan.md`,
which are not measured yet.

**Considered and not chosen.**
- 10 diagnoses per IP (the first starting value in `01_architecture.md`, section 9): too much money for one visitor.
- No total cap and only the IP limit: many IP addresses together could still spend the whole budget.

**Think again when.** The cost records (`api_call_log`) show the real cost of one diagnosis, or honest
visitors often hit the limit. Both numbers are settings (`FREE_DIAGNOSIS_DAILY_BUDGET_USD` and
`FREE_DIAGNOSIS_PER_IP_PER_DAY`), so changing them needs no code change. The limit logic is built in T4.2.

## D21. The monthly cap of a workspace is a soft cap

**Decision.** The monthly cost cap of a workspace is checked before each model call, against what the earlier
calls of the month cost. Calls that run at the same moment can pass the check together, so the month can end a
little above the cap, by at most the calls that were in flight. The cap is not made exact. Decided 2026-11-28.

**Reason.** An exact cap needs the calls of one workspace to wait for each other. That costs speed for an amount
of money that is very small. The cap exists to stop a runaway bill, and a soft cap does that.

**Considered and not chosen.** Take a lock per workspace around every call (exact, but slow). Reserve the money
before the call and give back what was not used (exact, but more tables and more cases to handle).

**Think again when.** A customer's calls run in large parallel groups and the overshoot becomes a real amount.
Calls with an unknown cost count as zero, so keep the price table complete.

## D22. A fixed flow plus skills, not a free agent

**Decision.** Code decides the steps, the approvals, the publishing, the measuring and the spending cap. A step that
needs AI judgment or writing loads one skill, a folder with a `SKILL.md` in the repository. The agent does not choose
the flow. Decided 2026-11-29.

**Reason.** The same task runs the same way each time, so it can be tested and repeated. Only the skill a step needs is
read, which saves tokens. The owner keeps the professional know how as text in git and can improve it without a code
change. Each step records the skill name and a hash of its content, so it is clear afterwards which version was used.

**Considered and not chosen.** A free agent that picks its own tools and order (hard to test, hard to cap, and
the cost can grow without limit). Writing the know how into the code (every improvement needs a developer).

**Think again when.** A task type appears that cannot be written as fixed steps.

## D23. Paid tracking starts with Perplexity as the first engine

**Decision.** The first engine for paid tracking is Perplexity. ChatGPT and Gemini come later, each after its own
cost estimate (30 questions x 3 samples x 4 weeks at its current official price). Engines are shown apart and
never mixed. Decided 2026-12-01.

**Reason.** Perplexity is already in the code and in the free diagnosis, so there is no new connector to build before
launch. It returns its sources, which the diagnosis needs. A baseline is only comparable with tracking on the same
engine and model, so the engine must be chosen before the first customer is onboarded.

**Considered and not chosen.** Starting with three engines (three times the cost before any customer pays).

**Think again when.** Perplexity changes its price or its answers in a way that breaks the baseline, or customers ask
for another engine first.

## D24. Tracking asks 30 questions, 3 times each

**Decision.** Each weekly round asks 30 questions 3 times: 90 answers per engine per week. Not 50 questions x 5.
Decided 2026-12-01.

**Reason.** More different questions tell more than more repeats of one question, because the answers to one
question are not independent. 90 answers cost less than 250 and still give a usable trend.

**Think again when.** The measured normal range is too wide to show a real change after the first customers.

## D25. Two baseline rounds in the first week

**Decision.** The baseline is two rounds with the exact tracking spec (for example Monday and Thursday), combined,
then locked. Decided 2026-12-01.

**Reason.** The difference between the two rounds is the measured normal wobble. It is the base for saying that a
change is larger than normal wobble. One round gives no such base. The cost is one extra round of 90 answers.

## D26. The normal range comes from a cluster bootstrap by question

**Decision.** The normal range of the combined mention rate is computed by resampling the 30 questions and keeping
the 3 answers of each question together. Decided 2026-12-01.

**Reason.** The 3 answers to one question are not independent, so treating 90 answers as independent would make the
range too narrow and show changes that are noise. The earlier Wilson interval assumes independence.

**Considered and not chosen.** The Wilson interval over 90 answers (too narrow here).

## D27. A new question set runs next to the old one for 4 weeks

**Decision.** A locked question set is never edited. If it must change, the new set runs in parallel with the old one
for 4 weeks, so the two trends can be joined. Decided 2026-12-01.

**Reason.** Editing a set in place breaks the trend and the baseline without a trace. Four weeks is the length of the
rolling line, so the new set has a full line before the old one stops. The cost is a second set of calls for 4 weeks.

## D28. Competitor names are allowed in tier 3 questions only

**Decision.** The customer's own name never appears in a question. A competitor name may appear only in tier 3
(long tail and comparison, such as "alternative to X"). Tiers 1 and 2 contain no names. This replaces the earlier
rule that no question contains any product or company name. Decided 2026-12-01.

**Reason.** Tier 3 questions are the ones real buyers ask with a name in them, and they are the easiest to win, so
leaving names out would remove the most useful questions. The own name stays out, otherwise the answer would mention
the customer only because we asked for it. Tiers 1 and 2 stay free of names so their answers do not depend on the
company, which keeps the shared answers of D6 valid for them.

**Effect on D6.** Only tier 1 and 2 answers can be shared between companies. Tier 3 answers with a competitor name
depend on that name.

## D29. A new kind of product waits for approved questions

**Decision.** The free diagnosis uses only question sets that a person approved and locked. When the first company of
a new kind of product asks, the worker makes a draft of the question set and the diagnosis waits (status
`waiting_review`). The visitor sees one sentence and can leave an email. When the founder approves the draft, every
diagnosis that waited goes back in the queue by itself, in the same database transaction as the approval. Until an email
can be sent (T4.15), the addresses are kept on the jobs and listed for the founder. Decided 2026-12-02.

**Reason.** Generating a set on the spot and using it at once broke the rule that the free diagnosis is measured with a
reviewed set. The cost for the visitor is a wait of up to 2 working days for a kind of product that is new to us. The
cost for us is one review per new kind. A waiting job makes no paid answer call.

## D30. The free diagnosis is a fixed yardstick, saved for 7 days

**Decision.** The free result of a domain is saved for 7 days and not 24 hours. The result shows a normal range of the
mention count. The cache key keeps the engine, the method version and the question set version. Decided 2026-12-01.
Changed 2026-12-02: the range is the Wilson interval at 90 percent (see Range method below).

**Reason.** Customers use the free page again and again to check the work. A result that changes every day because of
the wobble of the answers would look like progress or damage that is not real. Seven days is about the weekly rhythm of
paid tracking, and it stops the free page from being used as a daily meter, which would also raise the bill.

**Considered and not chosen.** Keeping 24 hours (the page would show a different number each day). A longer time (a
customer who fixed something would wait too long).

**Range method.** First written as a bootstrap by question. Changed on 2026-12-02 to the Wilson interval at 90 percent
(z = 1.645), rounded to whole counts, for every result. The free diagnosis asks each question once, so a bootstrap by
question equals a plain bootstrap, and it gave "0 to 0" for 0 of 15, which is misleading. Wilson gives 0 to 2. The
cluster bootstrap by question stays for paid tracking (D26), where each question is asked three times. A result saved
with the older method gets the new range when it is read. The method is still a first version, to be calibrated with the
real wobble of the two baseline rounds.

## D31. How paid tracking stores its questions, rounds and baseline

**Decision.** The 30 questions of a workspace are a locked version (a database trigger refuses any change after approval).
The 15 category questions are copied word for word at approval time, so a later change of the category set never changes
a tracking set. Every answer is its own row with the model version the provider sent back, and a row is never changed or
deleted. A round stores its answers one by one and asks only for what is missing when it starts again. The baseline is two
rounds of the same set on the same engine, locked once; the difference between the two rounds is stored as the measured
wobble. The normal range of tracking is a cluster bootstrap by question (2000 draws, seed fixed, 90 percent); the free page
uses the Wilson interval (D30). Decided 2026-12-02.

**Reason.** A trend is only worth something if the questions, the engine and the raw answers behind the baseline cannot
change afterwards. Copying the 15 questions makes the set self contained. One row per answer makes the raw data readable and
a retry cheap and safe.

**Not chosen.** A shared answer cache between the 3 answers of a question (they must be independent). Pointing to the
category set instead of copying it (a later change would move the baseline).

## D32. Weekly tracking: one round per set and week, and the old set runs on for four weeks

**Decision.** When a baseline is locked the workspace is tracked. The worker looks at the schedules once a minute and makes one
round per question set and week (the week is the ISO year and week of the slot, in the time zone of the workspace; the default
slot is Monday 09:00 America/Toronto). A unique index on set and week is what keeps it to one round, so two workers, a restart or a
double click make one. After a stop the newest missed slot is made up and no older one; a slot before the start or the resume of the
tracking is never made up. Before a round is made the monthly limit of the workspace is looked at, with the cost of the last round as
the guess for the next: a week over the limit is recorded as skipped with the reason and is not tried again. A round runs on the engine
of its baseline; with another engine the week is skipped. A round whose provider model is not one of the baseline models still runs and
is marked "model changed". When a new question set is approved in a tracked workspace, the old set keeps running for 28 days next to
it (the schedule row holds the old set and the end time; the cost is doubled and the page says so). After that the old set is retired
and the new set gets its baseline from its two earliest finished rounds, the same rule as before. If the new set has fewer than two
finished rounds at that time, the old set keeps running until it has. The normal range of tracking is the wider of the draw by
question and the Wilson interval (90 percent), so it is never "0 to 0". Decided 2026-12-03.

**Reason.** A weekly job must not double the cost when something repeats, and a trend must not be cut by a stop of the worker or by
a change of questions. The wider range keeps the edges honest.

**Not chosen.** Making up every missed week after a long stop (cost, and the old weeks cannot be asked again as they were). Retiring the
old set after four weeks even without a baseline of the new set (the trend would lose its yardstick).

## D33. No call stands still

**Decision.** Every call to another service has a limit for all of it (waiting for a place, every try, every wait, the reading):
240 seconds for Gemini, 300 for DeepSeek, 150 for the others (`OUTBOUND_*_CALL_LIMIT_SECONDS`). Looking up an address has a limit of 5
seconds and getting the Google token has 30, and a token that is late is a lost answer, not a refused login. The links of one Gemini
answer get 45 seconds in all. A watchdog (`worker/watchdog.py`) calls a diagnosis (10 minutes) or a round (30 minutes) stalled when no
call or answer has finished for that long; it is put back in the queue like any failed try, keeps what it has stored, and the log says
what it was waiting for. Decided 2026-12-04.

**Reason.** In the real run of 2026-12-03 a round went 15 minutes and more with no log line and no new answer. The limits were per
try, so three tries plus the waits for a place could take about 25 minutes, the lookup of an address had no limit at all, and the
heartbeat kept the round looking alive for ever.

**Not chosen.** Killing a stuck thread (it cannot be done safely in Python). Raising the number of tries (every try is paid).

## D34. How the free diagnosis is protected

**Decision.** A new free diagnosis passes four checks, in this order, before any job or spend: the Turnstile token (checked with Cloudflare;
when Cloudflare cannot be asked the answer is no), the budget of the UTC day (the free diagnoses together, summed from `api_call_log` over the
calls that belong to a diagnosis job; at 5 dollars nothing new is queued), and the places of the IP (3 a day; a counter row per day with the
IP as a salted hash, taken by one atomic statement and given back when the request only joins a job that exists). A stored result is returned
without any of them: it costs nothing. Emails and review requests have their own per IP limit. As the last guard each provider has a number
of calls per day (`usage_counters`); over it the call is not made and an ALERT is logged. Production refuses to start without real Turnstile
keys and an IP salt. Decided 2026-12-04, with the numbers of D20.

**Reason.** The free page spends money for anyone who can reach it. Each check closes a different way to waste it: a script (token), many
visitors together (budget), one visitor (IP), and a bug in our own code (provider limit).

**Not chosen.** Keeping the IP itself (a privacy cost for no gain). Counting a job that only joins another (an honest double click would use up
a place). Letting a request through when Cloudflare is down (the bots would just wait for the outage).

## D35. A draft of questions is made in the background, one question at a time

**Decision.** Making the draft of a question set is a job in its own table (`question_draft_jobs`), taken by the worker like the other queues.
The page asks how far it is every two seconds, and shows "N of 15 questions kept". One job is queued or running per category (a unique index),
so a double click shares it. The worker asks tier 1 and tier 2 as a batch of five, checks every question on its own (rules, then the model
review), keeps the ones that pass and asks again, alone and with the kept questions in front of the model, for each one that fails. Tier 3
is made one question at a time, each for the next competitor of the saved list, most mentioned first, so the five questions use five
different competitors. After 2 minutes the questions that passed are stored as the draft and the places left are empty. A refused key stops
the job at once. A failure of the service is tried once more. A name on the saved list (main name or alias) is never taken for a website.
A person can also paste 15 questions on the page: they are saved as a draft and checked like any other. Decided 2026-12-04.

**Reason.** One request that waits for two minutes breaks in the browser, repeats its cost when it is clicked again, and loses everything when
one question out of fifteen fails. A question that fails alone should cost one more call, not fifteen.

**Not chosen.** Asking the whole set again when one question fails (the cost and the time of the first design). A longer limit for the request
(the browser still waits). Keeping the empty places out of the draft (the checks would not say what is missing).

## D36. One server, docker compose, and /admin behind an SSH tunnel

**Decision.** geora runs on one Hetzner cloud server (Ubuntu 24.04, 2 vCPU and 4 GB, in Ashburn or Hillsboro). Docker compose runs caddy, the api,
the worker, postgres 16, and WordPress with MariaDB for geora's own website. The api and the worker are one image with two start commands, run as
a user that is not root. Containers never migrate when they start: `deploy/deploy.sh` backs up, then runs `alembic upgrade head` as its own step.
Caddy splits by name: the main domain and www go to WordPress, the app subdomain goes to geora, and only a list of routes is open there (the free
diagnosis, share links, sign in, `/api/me`, the customer pages). Cloudflare is in front (orange cloud, SSL Full strict). Caddy believes
`CF-Connecting-IP` only from Cloudflare's address ranges and gives the api one clean `X-Forwarded-For`, so `TRUST_FORWARDED_FOR=true` is safe.
`/admin`, `/api/admin`, the queue and the agent tools answer only to a connection that comes from one address: the gateway `172.30.0.1` of the
fixed `edge` network, where caddy alone lives and where a connection from the server itself (an SSH tunnel to port 443) arrives. The check is on
the address of the connection, so a visitor cannot write it. There are three networks: `edge` (caddy), `app` (caddy, api, worker, postgres,
backup) and `wp` (caddy, WordPress, MariaDB, backup), so a hacked WordPress reaches neither the api nor postgres and cannot look like the tunnel.
Every container gets only its own settings, written out in the compose file. `/api/health` shows the names of failed checks only through the tunnel
address. Production answers and writes with Vertex Gemini, the same as on the owner's Mac, so the free diagnosis and the weekly tracking keep the
yardstick of the baselines and use the Google credit that ends on 2027-02-28. It signs in with a service account that has only the Vertex AI User
role. Its key file lives on the server outside the repository and is mounted read only into the api and the worker. Perplexity stays as an optional
second engine. The key is renewed every 90 days. The production start check
(`shared/config.py`, `production_problems`) lists every missing setting at once. The backup is a nightly dump of both databases and the files of
WordPress, encrypted with an age public key (the private key never sits on the server), sent to Cloudflare R2 and kept 14 days. Every run writes a
row in `backup_runs`, and `/api/health` fails with "backup is too old" after 36 hours without a good one. Decided 2026-12-09.

**Reason.** One small server is enough for the first customers and costs about 5 to 10 euro a month. Separate containers keep a bug in one part from
taking down the others. The first plan was a second caddy port on 127.0.0.1 for `/admin`, but the sign in cookie belongs to the app address and the
admin token is off in production, so nobody could sign in there. Serving `/admin` on the app address for the tunnel address only keeps one login and
needs no change in the api. "Any private address" was too wide (every container is private), so one fixed address is used. An encrypted backup with a public key means a stolen server cannot read the old backups.

**Not chosen.** Migrating when a container starts (two containers could migrate at once, and a bad migration would run before any backup). A second
admin port on localhost (no login possible there). The admin token in production (it is a password that can leak). Backups with a key kept on the
server (one theft would give both). Kubernetes or a managed database (cost and work are far above what the first customers need).

## D37. The server is in Nuremberg, on Ubuntu 24.04

**Decided 2026-12-10 by the founder.** One Hetzner CX23 (2 vCPU, 4 GB, x86) in Nuremberg, Germany, with Ubuntu 24.04 LTS.

**Why.** The United States regions have no CX23, and the CPX type with the same size costs about three times as much. That is not worth it before there
is a customer. Cloudflare in front of the site covers most of the delay for visitors in North America. Ubuntu 24.04 is the version the deploy files were
written and tested on. 26.04 is too new for the Docker packages and the other tools.

**What follows.** Customer data is stored in Germany, and the privacy page must say so before the first customer (task for the privacy page, T1.x).
When a customer asks in words for data in the United States, we move the server then: a new server, `bootstrap.sh`, a restore from the backup.

**Not chosen.** Ashburn or Hillsboro now (three times the cost for a small gain). Ubuntu 26.04 (not tested).

## Open decisions

These are not decided. They have a default so that work can start.

1. **The first CMS.** WordPress or Webflow. It follows the first pilot customer. Default: WordPress.
2. **When PR emails are sent automatically.** In the first month the email connector only creates drafts.
   The time to start automatic sending needs Gmail authorization, CASL checks and the founder's view of
   the customer's trust. Default: no automatic sending until a task type has a record of approved drafts.
3. **Daily budget of the free diagnosis.** Resolved on 2026-11-28: see D20.
