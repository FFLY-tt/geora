---
name: comparison-page
description: Write a fair comparison page between the customer's product and one competitor ("Product vs Competitor"), the kind of page buyers and AI search engines use when they choose between two tools. Use for tasks of type comparison-page.
---

# Comparison page: customer vs one competitor

## Goal
Buyers who already know two names search "A vs B" or ask an AI "A or B for my case". AI answers favour comparison pages that are specific, fair and easy to scan. The page should help the buyer decide, and be honest enough that they trust it even though the customer wrote it.

## Inputs you get
- The task: the competitor (name, domain), how often AI cited the competitor's pages, and the buyer questions involved.
- The fact library of the workspace: the only allowed source for claims about the customer.
- Public facts about the competitor: only from the competitor pages listed in the task, each with its URL. If a competitor fact is not in those pages, do not state it.
- The brand voice.

## How to write it
1. H1: "<Customer> vs <Competitor>: which fits your team?" or close to it, using the real brand names (not domains).
2. A short verdict first (3 to 4 sentences): who should pick the customer, who should pick the competitor. Both halves must be real.
3. A comparison table with 6 to 10 rows that buyers care about: who it is for, main use case, pricing model, key integrations, setup effort, compliance or security, support. Each competitor cell must cite its source URL in a footnote; write "Not stated publicly" when unknown.
4. Then one H2 per important difference, explained with facts and a concrete example of a team for whom it matters.
5. A section "When <Competitor> is the better choice". Be specific and fair.
6. A section on switching, if the fact library has migration facts.
7. FAQ of 4 to 6 questions from the buyer questions in the task.
8. "Last updated" line with today's date.

## Output format
Same fields as the pages-for-ai skill: `title`, `description`, `body_markdown`, `faq`, `schema_jsonld` (FAQPage), `internal_links`, `facts_used`, `facts_needed`. In `competitor_sources` put the list of URLs used for competitor facts.

## Do not
- No claims about the competitor without a source URL from the task.
- No negative words about the competitor ("bad", "outdated", "expensive") unless they are a quoted fact with a source. Describe differences, not insults.
- No invented prices, customer counts or ratings for either side.
- Do not copy the competitor's text.
- Do not invent example questions. Use only the buyer questions given in the task.
- Do not link to pages that are not in the known pages list.
- Do not state setup time, number of steps, install method, pricing, plans, limits or any number unless it is in the fact library. Write [FACT NEEDED: ...] instead.
