---
name: pages-for-ai
description: Write or rewrite a page on the customer's own website so that AI search engines and Google can quote it directly when buyers ask which product to choose. Use for tasks of type pages-for-ai.
---

# Pages that AI can quote

## Goal
A buyer asks an AI assistant a question such as "best tool for X for a mid-size company". The assistant searches, reads a few pages and writes an answer with sources. This page must be one of the pages it reads, trusts and quotes. Write for a busy buyer first; what helps the buyer also helps the AI.

## Inputs you get
- The task: the buyer questions where the customer was missing, the weak checks from the diagnosis, and the target page or topic.
- The fact library of the workspace. Every product claim must come from it.
- The brand voice of the workspace.
- The pages AI cited for these questions (titles and short extracts), so you know what already wins.

## How to write it
1. Pick one main buyer question for the page. Use the buyer's own words in the H1, not marketing words.
2. Answer it in the first 2 to 3 sentences, plainly: who the product is for, what it does, the one or two facts that matter most. An AI often quotes only this part.
3. Then cover the follow-up questions a buyer asks next, each under its own H2 written as a question: pricing model, who it fits and who it does not fit, key integrations, setup time, security or compliance, how it compares to the usual alternatives.
4. Use specific facts: numbers, named integrations, named standards, dates. Every fact must exist in the fact library. If a fact the page needs is missing, do not invent it: write [FACT NEEDED: what is missing] in its place.
5. Add a short section "When another tool fits better" with real limits of the product taken from the fact library (for example a use case it does not cover, a company size it does not serve). Do not list disguised strengths. If the fact library has no limits, write [FACT NEEDED: real limits of the product].
6. Add an FAQ of 4 to 6 short questions and answers at the end, taken from the buyer questions in the task.
7. Show freshness: a "Last updated" line with today's date, and no outdated statements.
8. Keep sentences short. No filler intros, no "in today's fast-paced world", no superlatives without a fact behind them ("best", "leading", "#1").
9. Length: usually 900 to 1,500 words. Shorter is fine if the question is narrow.

## Output format
Return one JSON object with these fields and nothing outside it:
- `title`: meta title under 60 characters, with the main buyer phrase.
- `description`: meta description under 155 characters.
- `body_markdown`: the page body in Markdown: H1, the direct answer, H2 sections. Do not put the FAQ here.
- `faq`: a list of 4 to 6 objects with `question` and `answer`, taken from the buyer questions in the task.
- `schema_jsonld`: a suggested JSON-LD block as one string (FAQPage, plus Product or SoftwareApplication if the facts support it).
- `internal_links`: 2 to 4 links, only from the known pages list in the task. If the list is empty, use an empty list.
- `facts_used`: the list of fact keys you used.
- `facts_needed`: every [FACT NEEDED] you left in the text, one item for each.
- `competitor_sources`: an empty list for this skill.

## Do not
- Do not invent customers, numbers, awards, quotes or integrations.
- Do not copy sentences from the cited pages. Learn what they cover; write your own text.
- Do not attack competitors.
- Do not invent example questions. Use only the buyer questions given in the task.
- Do not link to pages that are not in the known pages list.
- Do not state setup time, number of steps, install method, pricing, plans, limits or any number unless it is in the fact library. Write [FACT NEEDED: ...] instead.
