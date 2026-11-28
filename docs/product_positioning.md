# Product positioning

Written 2026-11-28. Read this before building anything a customer can see. Requirements behind it are
R21 to R28 in `00_requirements.md`.

Labels: **[ASSUMPTION]** is a number or a belief we have not measured yet.

## One sentence

An AI employee that does SEO and GEO work for B2B SaaS: it finds where AI and Google miss you, fixes your
site, writes the pages, wins you placements on the pages AI cites, and proves it worked every week.

## Who it is for

B2B SaaS companies without an SEO team, or with one marketer who does everything. They want more
traffic and more mentions in AI answers, and they do not have the hours to do the work.

## What it does

The diagnosis is the eyes of the employee. It finds the work and, a week later, shows whether the work
changed anything. It is not the product that is sold.

The employee has three lines of work:

1. **Content.** Find a gap, write a full page that uses the customer's real facts and brand voice, get
   approval, publish it to the CMS, measure again.
2. **Technical fixes.** Schema, meta tags, `llms.txt`, internal links. Change the site directly where we
   are allowed to. Where we are not, hand over a change ticket or open a GitHub pull request.
3. **Links and digital PR.** Find the lists, reviews and articles that AI cites but that do not mention the
   customer. Find the right contact, write the pitch, send it after the customer approves, follow up.

Every action that publishes or sends something outside geora needs the customer's approval. Automatic
execution is opened up step by step as trust grows.

## The market today

- Writing articles automatically is cheap and crowded. For example RankAI at $49 a month for 8 articles,
  AgenticSEO at $49 to $249, and Frase and AirOps. Competing on price here is a race to the bottom.
- Links and PR are almost untouched by software. Nobody does the whole job of finding the pages AI cites,
  finding the person, and writing the pitch.

(Prices are from the vendors' public pages as noted by the owner on 2026-11-28 and may have changed.)

## How we are different

1. **Data driven links and PR.** We start from the pages AI really cites for the customer's category and
   target the ones that leave the customer out. This is the part competitors do not do.
2. **Proof every week.** We say what changed and whether the change is bigger than the normal wobble in AI
   answers (our diagnosis keeps ranges for this reason, see R3 and R4). We do not claim credit for noise.
3. **A person who knows SEO stands behind it.** The owner knows SEO and covers what the software cannot.

## What we do not build

- Ranking reports. There are many ranking trackers and the customer does not need another.
- Audit reports that only list problems. A list nobody acts on is not the product.

## Price direction [ASSUMPTION]

A monthly fee around $199. The model cost is estimated at $5 to $15 per customer per month. This is a
guess and will be checked against the real cost records (`api_call_log`) once there are customers.

## First customers

geora's own website first. Then startups in the owner's incubator network, as free pilots in exchange for
a case study. Cold emails open with the customer's own diagnosis result and follow CASL (R28).
