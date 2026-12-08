# Value delivery and measurement

Status: decided 2026-12-01 by the owner. Source: an outside review of the product, then three rounds of changes with the planner. This file is the rule for every feature, report and customer text that talks about results.

## 1. Two layers of value

geora sells two different things and never mixes them up.

1. **Certain delivery.** Work that is true once it is done, and that the customer can check item by item: technical fixes, published pages, placements won, facts made consistent. Each item keeps its evidence: before and after, a link, a screenshot.
2. **Probable results.** Whether AI mentions the customer more often. geora shows the trend against a locked baseline, with its normal range. geora never promises a rank, a number of citations or "AI will recommend you".

Every report, dashboard and sales text follows this split.

## 2. Certain delivery

### 2.1 Technical fixes, each with evidence
- AI crawler access: robots.txt, firewall rules, pages that need JavaScript to show content.
- llms.txt: generated and placed.
- Structured data (Schema.org): Organization, Product or SoftwareApplication, FAQPage.
- Pages that AI crawlers ask for and that do not exist (404 from crawler requests): a list and a fix plan. These are measured content gaps. Needs crawler data (section 2.3).
- Consistent company facts across the web. For B2B SaaS this means the website, G2, Capterra, LinkedIn and Crunchbase: name, short description, category, pricing model, integrations. (Maps and local listings do not apply to our customers.)

### 2.2 Content delivered
- A monthly list of what was published: where, title, link.
- Content uses only the customer's real material (fact library, cases, FAQ). No bulk generation from nothing. (Already enforced: fact library, at least 5 facts before writing, fact check, approval.)

### 2.3 Process signals
Fast, controllable signals. Shown as early signs, never sold as the result: a crawler visit does not mean AI will recommend the customer.
- AI crawler visits by bot (GPTBot, ClaudeBot, PerplexityBot and others).
- Pages crawled and how often.
- Time from publishing to being picked up.
- Number of trusted sources that mention the customer.
Before building our own log reader, check what Cloudflare already offers for AI crawler data (many North American SaaS sites sit behind Cloudflare). Then a small WordPress plugin. Phase 3.

## 3. Probable results: how we measure

### 3.1 Question sets
- **Free diagnosis:** 15 questions in three tiers of 5, asked once each. It is one snapshot.
- **Paid tracking:** 30 questions per customer: the 15 tiered category questions plus 15 questions written for the customer's own use cases, confirmed by the customer, then locked.
- **How a question is written:** the way a real person talks to an AI assistant. A whole sentence, sometimes with a little background. Never a short search term. No year in a question.
- **Tiers** (rules decided 2026-12-04):
  1. Category questions. 5 questions, no product names, no kind of company and no industry. Each one looks at the category from a different angle: the best, the price and the free version, the easiest to learn, what people in the field recommend, the main pain. Small brands are expected to be absent. Shows the gap.
  2. Specific situations. 5 questions, no product names, one buyer situation in each. 2 of them are how to questions, for example "How do I connect customer feedback to my roadmap?". The situations are the most common buyers of the kind of product (small teams, remote teams, non technical founders, agencies with many clients), never rare ones like healthcare, banking or a very large company. The 15 questions of a paying customer take the situations from the customer profile in the fact library. Main target.
  3. Alternatives. 5 questions that ask for an alternative to one competitor, like "What is a good alternative to X for ..." or "X is too expensive for us, what are the best alternatives?". Never "X vs Y" and never "which is better, X or Y". Each question names one competitor and the five questions use five different competitors. The names come only from the saved list of competitors (the main name that was ticked), the most mentioned in AI answers first. Easiest to win.
- **Names in questions:** the customer's own name never appears in any question. Competitor names may appear only in tier 3. Tiers 1 and 2 contain no product or company names. A name on the saved list is never taken for a website address, and it is written without an ending like ".com" in a question.
- **Repeats:** in tier 1 two questions repeat only when meaning and angle are almost the same. Questions from different angles are all fine.
- **Versions:** a question set is never edited after it is locked. When it must change (the product or the market changed), the new set runs next to the old one for 4 weeks so the trend can be joined.

### 3.2 Samples
- Paid tracking asks each of the 30 questions 3 times per weekly round: 90 answers a week per engine.
- More different questions help more than more repeats of the same question; that is why 30 x 3 and not 50 x 5.

### 3.3 Baseline
- Measured before any work starts, with exactly the same spec as tracking: the same 30 questions, 3 samples each, the same engine and model.
- Two rounds in the first week (for example Monday and Thursday), combined. The difference between the two rounds is the measured normal wobble: it is the base for "the change is larger than normal wobble".
- Locked and stored with its metadata: question set version, engine, the model name and version returned by the provider, dates. The customer can see the raw baseline data at any time.
- The engine for tracking must be chosen before the first customer is onboarded. A baseline is only comparable with tracking on the same engine and model.

### 3.4 What reports show
- The trend chart shows only the combined mention rate over all 30 questions (90 answers a week), as a 4 week rolling line, against the baseline, with its normal range.
- The normal range is computed with a cluster bootstrap: resample the 30 questions, keep the 3 answers of each question together. Never treat the 90 answers as independent.
- Per question rates (only 0, 33, 67 or 100 percent with 3 samples) are shown only as diagnosis help, marked "changes a lot".
- Engines are shown separately, never mixed. Planned: Perplexity first, then ChatGPT, then Gemini. Each new engine gets its own cost estimate first with the formula 30 questions x 3 samples x 4 weeks at its current official price; if it is too expensive it runs less often or only in a higher plan.
- The model version is part of every stored answer, so a sudden jump can be told apart from a provider changing its model.

**Built in the first version (2026-12-02).** Rounds and the baseline are in `/admin` under Tracking. A tier 3 question of the category that names the customer stays in the set and is not asked. The rate of a round is the mentions divided by the answers that could be judged. The normal range of a round and of the baseline is the wider of two intervals (`diagnosis/tracking_stats.py`): the cluster bootstrap by question described above, and the Wilson interval at 90 percent of the same mentions and answers. The lower end is the smaller of the two lows and the upper end the larger of the two highs. This keeps the edges honest: when nothing is mentioned the draw by question gives "0 to 0", and the Wilson interval does not. Every round and the baseline also give the rate of the same 15 questions as the free check, and of the 15 questions written for the customer, each with its own range, so a customer can compare the tracking with the free page on one yardstick. The difference between the two rounds of a baseline is stored with it.

**The verdict interval is 95 percent (decided 2026-12-04).** A customer is told that an effect is beyond normal wobble only when it is clear, so the verdict errs towards "within normal wobble". Simulated with made up data (30 questions, a baseline of 2 rounds, the 4 week rolling rate, 600 runs per case, fixed seeds): data that did not change was called a change in 4% to 8% of the runs (the 90 percent interval gave 9% to 13%). A rise of 45 points on 8 questions was found in 75% of the runs, a rise of 25 points in 37%, and a fall to a fifth on 10 questions in 56%. The normal range drawn on the chart stays at 90 percent. Cost of the choice: small real changes need more weeks to show.

**Built in the second version (2026-12-03).** Weekly rounds: see D32. The worker makes one round per set and week at the slot of the workspace, makes up at most the newest missed week, skips a week over the monthly limit with the reason, marks a round whose model is not one of the baseline models, and runs the old question set next to a new one for four weeks (the cost is doubled in that time). The new set then gets its baseline from its two earliest finished rounds.

### 3.5 Two report states
- **Not yet mentioned** (baseline near 0): certain delivery and process signals lead the report. The first mention is a milestone, shown in two steps: "first seen, watching" the first time, "seen again" when it holds for two weeks in a row.
- **Mentioned:** the trend against the baseline leads, with certain delivery below it.

### 3.6 The free diagnosis is a fixed yardstick
Customers will run the free diagnosis again and again to check whether the digital employee works. So the free page must be stable and agree with paid tracking. Decided 2026-12-01.
1. **Locked questions.** The 15 questions of the free diagnosis are fixed before launch and locked. After launch, a new version is allowed only if the page says that the version changed, and the old and new versions run side by side for 4 weeks (D27).
2. **One engine and one model version.** The free diagnosis and paid tracking use the same engine and the same model version. After launch this is Perplexity. Results made with the development engine (vertex_gemini) are never shown outside: with `GEORA_ENV=production` the service refuses to start with that engine.
3. **Same questions as paid tracking.** The 15 questions of the free diagnosis are the 15 category questions among the 30 of paid tracking, word for word.
4. **Saved for 7 days.** The result of one domain is saved for 7 days (`FREE_RESULT_TTL_DAYS`, 7 by default). Asking again inside 7 days returns the same result, and the page says on which date a fresh check can be run. A saved result is returned only for the engine, the method version and the question set version that made it: a new approved question set gives a new diagnosis at once.
5. **A normal range, no groups.** The result shows the normal range of the count. It does not show counts per tier: with 5 questions per tier they change too much. Tiers are an aid inside the paid report only.
6. **Paying customers.** After login (T4.1), a paying customer who opens the free page is guided to the weekly tracking report. This is planned and not built.

How the normal range is computed (method v2, first version): the Wilson score interval at 90 percent (z = 1.645) of the mentions out of the answers, multiplied by the number of answers and rounded to whole counts. It is the same method for every result. The free diagnosis asks each question once, so a bootstrap by question would be the same as a plain bootstrap, and it would give "0 to 0" for a result of 0 of 15, which is misleading. The Wilson interval stays sensible at the edges: 0 of 15 gives 0 to 2. It uses no random numbers, so the same answers always give the same range, and a result saved earlier gets the current range when it is read. The cluster bootstrap by question is for paid tracking, where each question is asked three times (3.4). The first version will be calibrated later with the real wobble measured by the two baseline rounds (3.3).

## 4. Words we never use
- Allowed to promise: the list of deliveries, the process signals.
- Allowed to show: the visibility trend against the baseline.
- Never: a rank promise, a citation guarantee, "AI will recommend you", or anything that says our numbers are exactly what ChatGPT users see. Our measurements are a stable, repeatable proxy; say "what we measured".
- The free diagnosis result says it is one check on one day. The words the owner confirmed on 2026-12-07: "AI answers change from day to day. This is one check on one day. Weekly tracking checks again every week, so you see the real trend."

## 5. Human approval
- The agent does on its own: diagnosis, tracking, crawler data reading, report drafting.
- The customer must approve before anything is published or sent outside. Later: one tap approval on the phone with a preview.
- Every approval is kept as part of the delivery record. (Already built: approvals keep a copy of what was seen.)

## 6. Customer home page order
1. Certain delivery this month: count and list.
2. Process signals.
3. Visibility trend against the baseline, with its normal range.
Even in a month where visibility does not move, the customer sees clear delivered value.

## 7. Before launch (added to the plan)
1. Choose the tracking engine (Perplexity) and fund it.
2. Tiered question sets and the names rule.
3. Paid tracking spec: 30 x 3, two round baseline, locked, raw data visible.
4. Combined rate with cluster bootstrap range; per question data marked as changing a lot.
5. Two report states and the two step milestone.
6. Delivery list page.
7. The words rules in CLAUDE.md UI rules.
8. The one snapshot line on the free diagnosis result.

Phase 3: ChatGPT engine (after its own cost estimate), crawler data (Cloudflare first), phone approval, customer home page.
