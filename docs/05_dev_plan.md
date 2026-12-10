# Development plan

Rewritten after pull request #77, updated for #78 to #81. Update this file after every merged pull request (`CLAUDE.md`). The older long plan
(weeks, old P1 to P10, the first progress table) was removed: what it said is in the git history, and the pull
requests below hold the detail.

Rules for every task (from `CLAUDE.md` and R26): one pull request does one thing, has tests including the error cases,
answers the production checklist, and is merged only when CI passes. Each task has a cost estimate (R25). Numbers marked
**[ASSUMPTION]** are guesses we have not measured.

Launch target (changed 2026-12-07): 28 to 30 December 2026. On 2026-12-06 the founder decided that the launch includes the Stripe
subscription and the technical fix line. The links and PR line moves to after the launch. If the date is at risk, tasks marked
stretch move first.

## 1. Done

One line for each task. The numbers are pull requests. Work that is not a numbered task is listed after the tasks.

- T1.2 Safe outside calls and input checks: #28
- T1.3 PostgreSQL and Alembic: #30, #31, #32
- T1.1 Providers module and cost records: #33, #34
- T1.4 One api and one worker: #35
- T1.5 Job queue and polling API: #36, #39
- T2.1 Agent runtime: #40
- T2.2 Fact library and brand voice: #42, #52, #53
- T2.3 Task planning from a diagnosis gap: #44
- T2.4 Draft writer: #46, #47, #49
- T2.5 Approval page: #48, #53
- T2.6 WordPress publish connector: #50
- T3.2 Technical fix line, first version, with the WordPress plugin: #80, #81. Tickets for internal links moved to after the launch.
- T4.1 Login and workspaces: #75, #76
- T4.2 Abuse protection and daily caps: #66, #68, #70
- T4.8 Tiered question sets and the names rule: #54, #55, #56, #69, #71, #72
- T4.9 Paid tracking spec and the locked baseline: #59, #60, #73, #74
- T4.10 The combined rate and its normal range: #62, #63
- T4.11 Two report states and the two step milestone: #63
- T4.12 The delivery list page and the customer page: #77
- T4.13 The words rules in CLAUDE.md and in the text test: #22, #52
- T4.14 The one check on one day line on the result page, with the words the owner confirmed on 2026-12-07: #79
- T3.3 Diagnosis share link, built together with T4.18: #79
- T4.18 Prospect tool: a batch of up to 50 websites, the cost confirmed first, a share link for each result on the one result page, and the count of opens: #79

Other merged work:

- The free diagnosis method: 15 different questions, source layers, evidence rules, fact consistency, the result page: #4 to #24, #37, #38.
- The free diagnosis as a fixed yardstick, with its budget and limits: #57, #58, #68, #70.
- Weekly tracking, the trend and the verdict beyond normal wobble: #62, #63, #67.
- The /admin page in simple Chinese: #64. Competitor review with suggestions: #65.
- The brand check of a customer: #73, #74. Fact routes and admin contract tests: #61.
- Value and measurement spec: #51. Positioning, architecture and plan documents: #25, #26, #27, #45.
- The customer page at /workspace with approval, change requests and the delivery list: #77.
- Cleanup, facts from the customer and the promise words check: #78 (the dashboard front end is deleted, D17).
- The result page for everyone now has "What we would do first" and the contact button: #79.

## 2. Still to do

By task number. The detail of each task is below the list. Phase 3 and later is at the end of this section.

Needed for the launch:

- T3.4 Shared industry answers and page cache (stretch).
- T4.3 Privacy policy and terms.
- T4.4 Docker and VPS deployment.
- T4.5 Backups and the restore drill.
- T4.6 Run geora's own site end to end.
- T4.7 Choose and fund the tracking engine. The engine and the cost records are built. The real check with Perplexity is not done: it waits for the $10 top up.
- T4.15 Email the result of a check that waited for review.
- T4.16 Guide a logged in paying customer from the free page to the weekly report.
- T4.17 Stripe subscription: checkout, automatic renewal, the service stops when the term ends, invoices, and the price tiers (the founder decides them).

After the launch:

- T2.7 Re-measure after a page is live. The weekly tracking already measures the overall trend. A before and after for one page waits until
  there are 4 weeks of data after the launch. It may only say how much the overall rate changed since the page went live and whether that is
  more than the normal wobble. It must never say the page caused the change.
- Fix tickets for internal links (part of the first goal of T3.2, moved here on 2026-12-08).
- T3.1 Links and PR line, first version.
- Not numbered: the customer confirms the tracking questions (T4.9, waits for the customer page), the weekly round after the
  baseline for a customer, the 4 week parallel run of a changed question set (D27).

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

### T2.7 Re-measure after publishing (size S, after the launch)
- **Goal.** After a page is live, schedule a new diagnosis and record the change against the first one,
  with the normal range of change so that noise is not claimed as an effect (positioning, point 2).
- **Accept when.** A published task moves to `measured` with a before and after and a plain sentence about
  whether the change is bigger than the normal wobble.
- **Cost.** Build: S. Run: one diagnosis per measurement, about 0.10 to 0.40 dollars [ASSUMPTION].
- **Depends on.** T1.5, T2.6.

### T3.1 Links and PR line, first version (size L, after the launch)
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

### T3.4 Shared industry answers and page cache (size M, stretch)
- **Goal.** Store the 15 answers per category per day and the cited pages for 7 days, and recalculate a
  result from stored data. (Old P5.) This lowers Perplexity and fetch cost and makes T3.1 cheap.
- **Accept when.** Two companies in one category on one day make 15 Perplexity calls in total; a page cited
  for two companies is fetched once; recalculating from stored data gives the same result as the live
  run; raw tables cannot be updated.
- **Cost.** Build: M. Run: saves about 14 of every 15 Perplexity calls for a second company in a category
  on the same day.
- **Depends on.** T1.3, T1.5.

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
- **Status (2026-12-10).** In progress. The deployment files, the health check and the production start check are merged (#83). The first deploy
  to the Hetzner server is next (chore/first-deploy). The domain is getgeora.com: the main domain and www go to WordPress, app.getgeora.com goes to geora.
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
- **Also.** Before the first real visitor (decided 2026-12-07): set CONTACT_URL in the production environment to a contact address made for this
  or to a booking link, never a personal email, because the address is sent to every visitor with the result. The Caddy file must also pass
  `/api/reports` (the share link of a prospect report), and set ENABLED_WORK_LINES=content,technical on purpose (confirmed 2026-12-08).
- **Also.** geora's own website is WordPress, on the same Hetzner server as geora (decided 2026-12-08). Caddy splits by domain: the main
  domain goes to WordPress and the app subdomain goes to geora. WordPress installs security updates by itself, has only the plugins it
  needs, limits sign in to its admin pages and uses strong passwords.
- **Also.** The image of the api must contain the `wordpress-plugin/` folder, because the plugin download is built from it. The health
  check confirms that the plugin zip is not empty (decided 2026-12-08).
- **Cost.** Build: M. Run: the VPS, about 5 to 10 euro a month [ASSUMPTION].
- **Depends on.** T1.4, T1.5.

### T4.5 Backups and the restore drill (size S)
- **Status (2026-12-10).** The code is done and merged (#83). The restore drill passed on the Mac on 2026-12-09. The upload to Cloudflare R2 and the 14 day
  delete rule are not tested against a real bucket yet. That happens at the first deploy.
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
- **Also.** Customer zero runs the whole real flow on that WordPress website, including a fix ticket applied by the geora plugin
  (decided 2026-12-08). A local WordPress for development is in `dev/wordpress/`.
- **Cost.** Build: M. Run: the real number is the output of this task.
- **Depends on.** T4.1 to T4.5 and the tasks before.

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

### T4.17 Stripe subscription (size L)
- **Goal.** A customer pays by subscription: checkout, automatic renewal, the service stops when the term ends, invoices. The price tiers are
  decided by the founder before this starts.
- **Accept when.** A test with Stripe test mode shows a paid workspace and an ended one; a webhook that arrives twice changes nothing; a
  workspace whose term ended cannot start anything that costs money; no card data touches our server.
- **Cost.** Build: L. Run: the Stripe fee on each payment.
- **Depends on.** T4.1.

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

## 3. Known issues

Solved ones are removed. Each line says what is wrong and when to fix it.

1. **A retry can overwrite a change the customer made.** Writing a draft again for the same task replaces the draft. Accepted on 2026-12-01.
2. **`ToolRegistry` parameter names are not tidy.** Fix when there is a second tool offered to the outside.
3. **A new category is created while a diagnosis runs.** It now waits for review before its first diagnosis (#56). The open
   part is in `01_architecture.md`, open question 1.
4. **`topic_relevance` judges 15 questions one after another.** A fresh run takes a minute or more longer because of that.
5. **`KNOWN_PRODUCT_NAMES` is written by hand** and will miss names.
6. **Pages that could not be opened.** Some third party sites block our requests. These pages are left out of the bars, so the bars can show fewer pages than AI read.
7. **A kill in the middle of the "answering the questions" step is paid for again.** That step stores its output only when all 15 answers are done. Fix when real paid volume exists: store each answer on its own.
8. **A page reload loses the competitor list** of the free result page.
9. **The planner does not know pages AI cites that the customer should try to get onto**, for example pages that appear only in answers about competitors (T2.3, T3.1).
10. **The planner counts "pages AI used" for the own website rule**, because the diagnosis has no "mentions" number for the customer's own site.
11. **Claims about competitors in a comparison page are not checked.** A person must read them before approving. Planned for Phase 3.
12. **The /admin page and the /api/admin routes are for owners only now.** They still must not be open on the public internet before the deployment (T4.4) passes only the routes a visitor needs.
13. **The list of prospects reads the whole stored result of every row** to get its numbers, and the page asks again every 5 seconds while a job runs. With 100 rows this is heavy. A query for the numbers only would fix it.
14. **A customer who fills a fact twice for the same need replaces the first value.** The history of the old value is not kept.
15. **test_outbound_http failed now and then (11 calls at once, the limit is 10).** The cause was inferred, not reproduced: the listen queue of the test
    server was 5, so some of 50 connections were dropped and retried while the old request still counted. The queue is bigger now and the concurrency
    test fails on any retry. If it fails again, reopen this.
