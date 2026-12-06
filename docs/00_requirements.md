# Requirements from the repo owner

This file records every requirement the repo owner has given for this project.

Rules for this file:
- Append only. Never delete or rewrite an entry. If a requirement changes, add a new entry that says
  which earlier entry it replaces.
- Every entry has the date it was recorded. Requirements the owner gave before this file existed were
  written down on 2026-10-31, the date this file was created; the owner is the source of all of them.
- Entries are short. Details and reasons belong in `01_architecture.md` and `02_decisions.md`.

Product positioning is in `docs/product_positioning.md`. Read it before building anything a customer
can see (see `CLAUDE.md`).

## Truth and evidence

| # | Date | Requirement |
|---|---|---|
| R1 | 2026-10-31 | Never make up data. Content that has not been verified is not a fact. Judgments and research conclusions are labeled as such and kept apart from facts. |
| R2 | 2026-10-31 | When a rule, a list or a threshold is our own judgment, the code comment and the docs say so (for example the lines between Good and Needs work, the list of known product names). |
| R3 | 2026-10-31 | Report results as they are. Do not tune questions, rules or numbers to make a result look better. |

## Reproducibility

| # | Date | Requirement |
|---|---|---|
| R4 | 2026-10-31 | The same input, run on any computer at any time, must give the same result. Frozen question sets, versioned methods and stored judgments exist for this reason. |
| R5 | 2026-10-31 | A result says what it was made from: method versions and question set version. Results are only compared when those match. |

## Language and communication

| # | Date | Requirement |
|---|---|---|
| R6 | 2026-10-31 | Code, comments, commit messages, branch names, docs and anything else written into the repo are in English. Replies to the owner are in Simplified Chinese. |
| R7 | 2026-10-31 | Every prompt that is written for the owner ends with a section "What you should understand this time": the key idea behind the task and an interview question with its answer. |
| R8 | 2026-10-31 | Final reports to the owner give the pull request link, branch, each commit hash and message, files per commit, and the CI result. |

## Git and review

| # | Date | Requirement |
|---|---|---|
| R9 | 2026-10-31 | Claude Code may commit, push and open pull requests. It never merges, never pushes to main, never force pushes and never rewrites history. The owner merges every pull request. |
| R10 | 2026-10-31 | One task is one branch. One commit per logical change. Stage files by name. If tests fail, do not commit or push. |
| R11 | 2026-10-31 | Only touch the files a task allows. Things noticed along the way are listed in the report, not fixed. |

## Secrets

| # | Date | Requirement |
|---|---|---|
| R12 | 2026-10-31 | Never print the contents of `.env`. Never commit `.env`. Real keys and passwords never appear in the repo, in logs or in chat. `.env.example` holds fake values only. |

## Customer-facing UI

| # | Date | Requirement |
|---|---|---|
| R13 | 2026-10-31 | The front end is for customers. Plain English, short sentences. No brackets, no dashes, no vertical bars, no internal words. The rules are in `CLAUDE.md` and are checked by an automatic test. |
| R14 | 2026-10-31 | Never show internal details (method versions, cache, engine names, debug notes) on the page. They stay in the API response or in logs. |

## Production quality

| # | Date | Requirement |
|---|---|---|
| R15 | 2026-10-31 | Build every feature to production level. Think about many users at the same time. Do not build a demo that only works for one person. |
| R16 | 2026-10-31 | The database is PostgreSQL. |
| R17 | 2026-10-31 | Solve the problem at the design level every time. Do not patch the same problem again and again. |
| R18 | 2026-10-31 | Every pull request is checked against the production checklist in `CLAUDE.md`, and the result is written in the pull request description. |

## Method

| # | Date | Requirement |
|---|---|---|
| R19 | 2026-10-31 | Write a plan before the work. Every task list has verification steps. Done means the tests pass. |
| R20 | 2026-10-31 | Do not add features that were not asked for. When asked for "only this change", change only that. |

## Product direction (recorded 2026-11-28)

| # | Date | Requirement |
|---|---|---|
| R21 | 2026-11-28 | Positioning: geora is a digital employee that does the real SEO and GEO work for B2B SaaS companies. The diagnosis is only the tool that finds the work and proves the effect. It is not the product. The text is in `docs/product_positioning.md`. |
| R22 | 2026-11-28 | The employee has three lines of work. (1) Write content and publish it to the customer's CMS. (2) Technical fixes: schema, meta tags, `llms.txt`, internal links. Change it directly where we can, and where we cannot, hand over a change ticket or open a GitHub pull request. (3) Links and digital PR: find the lists, reviews and articles that AI cites but that do not mention the customer, find the contact, write the pitch, send it after the customer approves, and follow up. Links and PR are the point of difference and get the most care. |
| R23 | 2026-11-28 | Every action that publishes or sends something outside geora needs the customer's approval. Automatic execution is opened up step by step as the customer's trust grows, never by default. |
| R24 | 2026-11-28 | SEO is part of the employee's work. We do not build a ranking tracker. Google Search Console is connected later. |

## Cost and quality (recorded 2026-11-28)

| # | Date | Requirement |
|---|---|---|
| R25 | 2026-11-28 | Keep cost as low as possible. Every design decision and every development task carries a cost estimate. geora pays the model bill by default, with a monthly cap per workspace. Customer own API keys are not offered yet, but every model call goes through one "providers" module, so that supporting own keys later only needs configuration. |
| R26 | 2026-11-28 | Production quality, no throwaway code. Clear module boundaries. Simple does not mean messy. One pull request does one thing, has tests, and is merged only when CI passes. This adds to R15 and R17 and does not replace them. |

## Working together (recorded 2026-11-28)

| # | Date | Requirement |
|---|---|---|
| R27 | 2026-11-28 | The planner writes each task into `.handoff/prompts`. Claude Code writes its report into `.handoff/reports`. The owner only passes the word between them. The planner, not Claude Code, writes the key ideas and the interview questions. This replaces R7. |

## Getting the first customers (recorded 2026-11-28)

| # | Date | Requirement |
|---|---|---|
| R28 | 2026-11-28 | Use geora's own website as the first customer. Use diagnosis results as the opening of cold emails, and follow CASL: only public work addresses, only people whose role relates to the message, and always an unsubscribe link. A diagnosis report can be shared by a link. Startups in the owner's incubator network get a free pilot in exchange for a case study. |

## Explaining finished work (recorded 2026-11-28)

| # | Date | Requirement |
|---|---|---|
| R29 | 2026-11-28 | After every pull request is finished, the planner explains it to the owner in plain words: what changed, what it is good for, and what the owner has to do. No technical language. |

## How the employee's skills are built (recorded 2026-11-29)

| # | Date | Requirement |
|---|---|---|
| R30 | 2026-11-29 | The professional ability of the digital employee is built as skills. A skill is a folder in the repository: a `SKILL.md` and optional templates and scripts. It says when to use it and how to do it. It is versioned in git. The owner can improve how the employee works by editing the text, without changing code. |
| R31 | 2026-11-29 | Use a fixed flow plus skills. Code decides the steps, the approvals, the publishing, the measuring and the spending cap. A step that needs AI judgment or writing loads the matching skill. The agent never decides the flow by itself. |
| R32 | 2026-11-29 | SEO and GEO both use skills. Each row of the diagnosis result has a skill that closes its gap. Best tools lists: get into the list. Guides and articles: get into the article. Review sites and news: improve the profile on review sites. Community discussions: draft answers, a person posts them. Your own website: pages written for AI to read, comparison pages and alternative pages. Site readiness: fix what AI cannot read. Two skills cut across all rows: brand fact consistency and brand voice. `answer_capsule_engine` becomes the "pages written for AI to read" skill later. |
| R33 | 2026-11-29 | Later, skills plus an MCP interface to geora data can be packaged as a plugin and sold to teams and agencies that use Claude (Phase 3 and later). |


## Value and measurement (recorded 2026-12-01)

| # | Date | Requirement |
|---|---|---|
| R34 | 2026-12-01 | geora sells two kinds of value and never mixes them. Certain delivery is work that is true once done and can be checked item by item, each with evidence. Probable results are the trend of how often AI mentions the customer, shown against a locked baseline with its normal range. geora never promises a rank, a number of citations, or that AI will recommend the customer. Details in `docs/08_value_and_measurement.md`, section 1. |
| R35 | 2026-12-01 | Paid tracking asks 30 questions, 3 times each, every week, on one engine (Perplexity first). The 30 are the 15 tiered category questions and 15 questions about the customer's own use cases, confirmed by the customer and then locked. A locked set is never edited. A changed set runs next to the old one for 4 weeks. Details in `docs/08_value_and_measurement.md`, section 3.1 and 3.2. |
| R36 | 2026-12-01 | The baseline is measured before any work starts, with the same spec as tracking, in two rounds in the first week. It is stored with the question set version, the engine, the model name and version, and the dates. The customer can see the raw data at any time. Details in `docs/08_value_and_measurement.md`, section 3.3. |
| R37 | 2026-12-01 | Reports show only the combined mention rate over all 30 questions, as a 4 week rolling line against the baseline, with a normal range from a cluster bootstrap by question. Per question rates are only diagnosis help and are marked "changes a lot". Engines are shown apart. The model version is stored with every answer. There are two report states: not yet mentioned, and mentioned. Details in `docs/08_value_and_measurement.md`, section 3.4 and 3.5. |
| R38 | 2026-12-01 | We never say: a rank promise, a citation guarantee, "AI will recommend you", or that our numbers are what users of an AI tool exactly see. We say "what we measured". The free diagnosis says it is one snapshot. Details in `docs/08_value_and_measurement.md`, section 4. |
| R39 | 2026-12-01 | Nothing is published or sent outside without the customer's approval, and every approval is kept as part of the delivery record. The customer home page shows certain delivery first, then process signals, then the trend. Details in `docs/08_value_and_measurement.md`, section 5 and 6. |
| R40 | 2026-12-01 | The customer's own name never appears in a question. A competitor name may appear only in tier 3 questions. Tiers 1 and 2 contain no product or company names. This replaces the earlier rule that no question may contain any product or company name. Details in `docs/08_value_and_measurement.md`, section 3.1. |


## The free diagnosis as a fixed yardstick (recorded 2026-12-01)

| # | Date | Requirement |
|---|---|---|
| R41 | 2026-12-01 | The free diagnosis is a fixed yardstick. Its 15 questions are locked before launch and are the 15 category questions of paid tracking, word for word. A change of version must be shown on the page and the two versions run side by side for 4 weeks. Details in `docs/08_value_and_measurement.md`, section 3.6. |
| R42 | 2026-12-01 | The free diagnosis and paid tracking use the same engine and model version (Perplexity after launch). Results of the development engine are never shown outside. |
| R43 | 2026-12-01 | The result of one domain is saved for 7 days. Asking again inside 7 days returns the same result and the page names the date of the next fresh check. |
| R44 | 2026-12-01 | The free result shows a normal range of the mention count, from a bootstrap by question, and no counts per tier. |
| R45 | 2026-12-01 | A paying customer who is logged in is guided from the free page to the weekly tracking report (after T4.1). |


## The admin page (recorded 2026-12-04)

| # | Date | Requirement |
|---|---|---|
| R46 | 2026-12-04 | /admin is only for the founder. Its interface text is simple Chinese: short spoken sentences, each block says only what it is and what to do, buttons are verbs, nothing explains how the system works inside. Pages that customers see stay in English. |
| R47 | 2026-12-04 | The planning assistant's summaries and explanations for the founder are also simple and easy to understand, with no technical tone. |
| R48 | 2026-12-04 | The question rules (replace the earlier description of the tiers). Every question is written the way a real person talks to an AI, a whole sentence and never a search term. Tier 1: 5 category questions from 5 different angles, no product names. Tier 2: 5 questions, one buyer situation each, 2 of them how to questions, the most common buyers, no product names. Tier 3: 5 questions that ask for an alternative to one competitor of the saved list, 5 different competitors, never "X vs Y". The customer's own name and years never appear. Details in `docs/08_value_and_measurement.md`, section 3.1. |
| R49 | 2026-12-04 | A draft of a question set is made in the background, one question at a time. A question that fails is asked for again alone, and what passed is kept. After 2 minutes the questions that passed are saved as a draft and the empty places are filled by hand with "another one". The founder can also paste 15 questions of their own. Only /admin can change a question set. |
