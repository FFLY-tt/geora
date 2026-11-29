# geora

GEO (Generative Engine Optimization) visibility diagnostic and agent platform.

## Layout

One backend (an api and a worker) and two frontends.

```
backend/
  api/         # the one api: routes of the free diagnosis and of the agent features
  worker/      # the worker process (the job queue arrives in T1.5)
  diagnosis/   # the free diagnosis engines and their helpers
  agent/       # the future digital employee: technical package, answer capsules, fact check for drafts
  shared/      # config, database, providers (model APIs), safe outside requests, text rules
  migrations/  # Alembic migrations
  scripts/     # one off and research scripts
  tests/       # all backend tests
frontend/
  diagnose/    # the free diagnostic tool's UI — live
  dashboard/   # agent product UI — paused (decision D17)
```

## Running locally

```
python3.13 -m venv backend/venv && backend/venv/bin/pip install -r backend/requirements.txt && backend/venv/bin/pip install -e backend
cd backend && venv/bin/alembic upgrade head           # create the tables
uvicorn api.main:app --reload --port 8000             # the api
python -m worker                                      # the worker
cd frontend/diagnose && npm install && npm run dev    # http://localhost:5173
```

The paused dashboard (`frontend/dashboard`, http://localhost:5174) expects the api on port 8001.
See `CLAUDE.md`, section "Mac setup", for the database, the tests and the import script.

## Data

Everything a diagnosis stores lives in PostgreSQL: results, leads, judgments, company categories, question sets,
the agent cache and the record of every model call. Question sets keep every version and a stored version never
changes. `backend/diagnosis/state/` and `backend/diagnosis/data/` are only the source for
`backend/scripts/import_local_state.py`, which copies them into the database once and can be run again safely.
To add a new version of a category's questions on purpose:

```
cd backend
python scripts/question_sets.py list
python scripts/question_sets.py show <category_id>
python scripts/question_sets.py regenerate <category_id>
```

Every result records the method version of each dimension, the question set category and version, each page read
(URL plus text hash), and the run date (`provenance` in the API response). The result page only compares scores
with the previous check when both the method versions and the question set version match.

## Batch diagnosis

`backend/scripts/batch_diagnose.py` runs the diagnostic tool's 6
scoring engines over a list of companies read from a CSV file, one
company at a time (never in parallel, with a 5-second pause between
companies), bypassing the 24-hour result cache of `POST /api/diagnoses` so
every company gets a fresh diagnosis.

```
cd backend && source venv/bin/activate
python scripts/batch_diagnose.py scripts/companies_example.csv
python scripts/batch_diagnose.py scripts/companies_example.csv --yes   # skip the confirmation prompt
```

Input CSV columns: `company_name`, `domain` (see
`backend/scripts/companies_example.csv`).

Before confirming, the script prints an estimated upper bound on how
many Perplexity and DeepSeek calls the run will make. Before fetching
any site, it reads that site's `robots.txt` and skips the company
entirely if our User-Agent isn't allowed to fetch the homepage. The
User-Agent for the script's own direct requests includes a contact
email read from `CONTACT_EMAIL` in `backend/.env` (see
`backend/.env.example`) — optional, but recommended for a bulk run
against real third-party sites.

Output goes to `backend/scripts/output/` (gitignored):
- `results.jsonl` — one full diagnosis result per line, appended
  immediately after each company finishes.
- `summary.csv` — one headline row per company (scores, citation
  mention rate, top cited sources, status, error).

Re-running the script against the same output directory resumes where
it left off: any domain already present in `results.jsonl` is skipped.
