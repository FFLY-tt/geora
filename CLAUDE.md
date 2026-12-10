# Working rules for this repo

## Branches and commits
- Start every new task from the latest main: run `git fetch origin`, then create a new branch
  from origin/main named `feature/<short-task-name>`. If the task depends on work that is not
  merged into main yet, stop and ask which branch to start from.
- After finishing a task and all tests pass, commit your changes and push the branch to origin.
  Do not wait to be asked.
- One task = one branch. Inside it, one commit per logical change.
- Commit message: short imperative English summary line, matching the existing git log style
  (for example "Add decide engine for ranking fixes"), then a blank line and 1 to 3 lines on why.
- Stage files by name. Never use "git add -A" or "git add .".
- Never commit: .env files, anything under backend/*/data/, venv/, node_modules/, __pycache__/.
- Never push to main. Never merge into main. Never force push. Never rewrite history.
  Never delete branches. The repo owner reviews and merges every branch personally.
- If tests fail, do not commit or push. Report the failure instead.
- After pushing, open a pull request into main with
  `gh pr create --base main --head <branch-name>`.
  Title: same style as the commit summary line.
  Body, in English: a short summary of what changed and why, the test results,
  and the list of changed files.
- Never merge pull requests. Never run `gh pr merge`. Never close or edit other people's
  pull requests. The repo owner merges every pull request personally.
- If `gh` is not installed or not logged in, do not try to install or log in yourself.
  Push the branch and give the compare link instead:
  https://github.com/FFLY-tt/geora/compare/main...<branch-name>
- In the final report, give the pull request link, the branch name, each commit hash and
  message, the files in each commit, and the CI result once it finishes.

## Scope
- Only touch the files the task explicitly allows. If the task seems to need more, stop and ask first.
- Do not refactor existing code unless asked. List anything you noticed in your final report instead.
- Code, comments and commit messages in English.

## Read first
- Before building anything a customer can see (the result page, the Content agent, Monitor, pricing,
  sales material), read docs/product_positioning.md.
- The owner's requirements are in docs/00_requirements.md. The target architecture is in
  docs/01_architecture.md and the reasons for each technical choice are in docs/02_decisions.md. Current
  progress and the next pull requests are in docs/05_dev_plan.md. After a pull request is merged, update
  docs/05_dev_plan.md.

## Customer-facing UI
- frontend/diagnose is customer-facing: the free page, /workspace for customers (the team page /admin has its own rule 9).
  Never show internal details (method versions, cache, engine names,
  debug notes) in UI text. Keep them in the API response or logs.
- The reader is a marketer who is not technical. Every piece of text a visitor can see
  must be plain English with short sentences: headings, labels, buttons, hints, placeholders,
  error messages, empty states, chart text and the details. It applies to every frontend change.
  1. Simple words, short sentences, one idea per sentence. Write the way you would say it out loud.
  2. No brackets of any kind: ( ) [ ] { }.
  3. No dashes: no em dash, no en dash, and no hyphen used as a dash ("A - B").
     Write number ranges as "between 7% and 45%", never "7%-45%".
  4. No vertical bar |, and no slash used to separate things.
  5. No internal words: reliance, presence, gap, coverage, citation, unknown, layer, method,
     version, cache, engine, judgment, beta, confidence interval, Wilson.
     Say it in plain words instead, for example "source" for "citation".
  6. Titles of other websites' pages are cleaned before they are shown: the site name at the end
     is removed, brackets and what is inside them are removed, and the site name is shown on its
     own as "on example.com". See frontend/diagnose/src/utils/text.js.
  7. Text that is not ours (page titles, quotes found on a website) is wrapped in an element with
     data-external="true". It still may not contain the characters in rules 2 to 4, but it is not
     checked for the words in rule 5.
  8. Words we never use, because they promise what we cannot promise: a rank promise, a guarantee of
     citations or sources, "AI will recommend you", and anything that says our numbers are exactly what
     users of an AI tool see. Write "what we measured" instead. Allowed to promise: the list of what we
     delivered and the early signs. Allowed to show: the trend against the baseline. See
     docs/08_value_and_measurement.md, section 4.
  9. Exception for /admin only: the approval page at /admin is for the founder and the team, not for
     customers. Text from a draft, a fact or a website there is wrapped in data-external="true", like
     other text that is not ours. This exception does not apply to any other page.
  10. Exception for code blocks: the rules above are for text a person reads, not for code a person copies. Code is shown only
     with the CodeBlock component (frontend/diagnose/src/customer/CodeBlock.jsx, a pre marked data-code), and the text tests leave
     out what is inside it. Only code goes in a code block. All text outside it is still checked.
- The rules are checked by an automatic test, frontend/diagnose/src/pageText.test.js. It renders the
  real result page from saved real results, reads all visible text and fails when a rule is broken.
  Text written by the backend for customers is held to the same rules, see backend/shared/_text_format.py.
  Keep that test passing. Do not weaken it to make a change pass; change the wording instead.

## Production checklist
Every feature is built to production level (docs/00_requirements.md, R15). Check every pull request against
this list, and write each answer in the pull request description. "Not relevant" is an allowed answer when
it is true, with one sentence of why.
1. Many users at the same time: what happens when two people do this together? Shared data needs a
   database constraint or a lock, not a hope.
2. Doing it twice: is repeating the same action safe (idempotent)? A double click, a retry by the browser
   or a restart of a worker must not double the work, the cost or the data.
3. External services: does every call to another service have a timeout, a limited number of retries and a
   limit on how many run at once?
4. Local files: does the code write state to a file on the server? State belongs in the database.
5. Logs: is there a log line with the diagnosis id for each important step, so one diagnosis can be traced?
6. Tests: are there tests, including the error cases (the service is down, the input is bad, two things
   run at once)?
7. Cost: can this make the API bill grow without a limit? Is there a cap, and are the calls counted?

## Working method
- Never open a pull request whose base is not main (no stacked pull requests). The owner twice merged a stacked pull request
  before its base was changed, and the code went into the old branch. Changes that touch the same files go into one pull
  request. When they must be split, wait until the first one is merged into main, then start the next from main, and write in
  the report: "tell me to continue after you merge number N".
- Write the plan before the work. Say what will change, what will not, and how it will be checked.
- Every task list has verification steps. A task without a way to check it is not finished.
- Change only the code the task is about. Write down what else you noticed, in the report, and do not fix it.
- Done means the tests pass. Never say "done" for a change whose tests were not run.
- After a pull request is open and before the report is written, ask a subagent that did not write the code to review it. Give it only
  the diff of the pull request, the requirements it answers and this file. Ask it to look for: front and back that do not match, a file that
  should have changed and did not, error handling, security (keys, injection, access beyond what is allowed), and tests that only test a
  fake. Fix what it finds. What cannot be fixed goes in the report, in a section "Review findings".
- One task is one or two pull requests, and each one stays inside one feature. When a task is too big, say in the report how to split it
  instead of doing it all at once.
- Every new task starts with a clean context: the owner types /clear before saying "continue". Everything that is needed is in
  `.handoff/prompts` and in `docs`, never in an earlier conversation.

## Language
- Exception: the /admin page is only for the founder, so its interface text is simple Chinese (short, spoken sentences,
  buttons are verbs). Customer pages stay in English. Code, comments, commit messages and logs stay in English also for /admin.
  The messages the api sends to /admin are turned into Chinese at the edge (backend/api/admin_text.py); a test fails when a
  fixed message of an admin route is not covered.
- Always reply to the repo owner in Simplified Chinese: explanations, questions, progress updates,
  and final reports.
- Keep these in English: code, code comments, commit messages, branch names, file contents,
  and anything written into the repository.
- Keep technical terms, file names, function names and command output as they are, without translating them.

## Mac setup
- Python 3.13 (the same minor version as CI) and PostgreSQL 16 come from Homebrew (`brew install python@3.13 postgresql@16`).
  `postgresql@16` is keg-only: call `/opt/homebrew/opt/postgresql@16/bin/psql` or add that
  directory to PATH. Start the database with `brew services start postgresql@16` (port 5432).
- Gemini on Vertex AI (`ANSWER_ENGINE=vertex_gemini`) is the default engine, on the owner's Mac and in production. It answers the
  questions and writes the drafts, so the free diagnosis and the weekly tracking use the same yardstick. On the Mac it signs in with the
  Application Default Credentials from `gcloud auth application-default login`, so there is no key. On the server it signs in with a
  service account file (role Vertex AI User only) that lies outside the repository and is mounted read only into the api and the worker
  (deploy/README.md). Production refuses to start with `vertex_gemini` and no service account file.
  `VERTEX_PROJECT_ID` and `VERTEX_LOCATION` (default `global`) go in `backend/.env`, and `VERTEX_GEMINI_MODEL` and
  `VERTEX_GEMINI_THINKING_LEVEL` (default `minimal`) can change the model and how much it thinks. Never read or print anything under
  `~/.config/gcloud/`, a service account file or an access token. At most
  `GEMINI_MAX_DIAGNOSES_PER_DAY` (default 10, production 60) diagnoses start per day with it. CI has no Google login, so tests use
  fake responses. Perplexity stays as an optional second engine to compare with (T4.7), not the default.
- Fact library: `cd backend && venv/bin/python scripts/facts_file.py import scripts/examples/geora_facts.json --by founder --create`
  loads geora's own facts and brand voice. The fact routes (`/api/admin/workspaces/{id}/facts` and more) answer only when
  `ADMIN_TOKEN` is set in `backend/.env` and the header `X-Admin-Token` carries it.
- Backend venv is per machine, never copied: `python3.13 -m venv backend/venv`, then
  `pip install -r backend/requirements.txt`, and `pip install -e backend` once, so the code can be started from any folder.
- Backend, two processes. Both must run for a diagnosis to finish: the api only takes the request and answers
  the status questions, and the worker does the work.
  Start and stop both with `scripts/dev.sh start`, `scripts/dev.sh stop` and `scripts/dev.sh status` (logs and process ids
  are in `.dev/`). Run `status` before a real diagnosis: exactly one worker must run, because an old worker with old code
  can take the job. The engine comes from the environment: `ANSWER_ENGINE=vertex_gemini scripts/dev.sh start`.
  By hand: api `uvicorn api.main:app --port 8000 --reload` (after `pip install -e backend`, or from `backend/`) and worker
  `python -m worker`. More than one worker runs more diagnoses at once.
  Ctrl+C or SIGTERM lets the worker finish the step it is on, put the job back in the queue and stop.
  Queue state: `curl localhost:8000/api/health/queue`.
- Frontend: `cd frontend/diagnose && npm ci && npm run dev` (port 5173).
  In development the page asks its own address for `/api` and the dev server passes it to port 8000
  (`DEV_API_TARGET` changes that). For a build, set `VITE_API_BASE_URL` to the api address.
- Database tables are created by Alembic. After the database exists and `DATABASE_URL` is in `backend/.env`:
  `cd backend && venv/bin/alembic upgrade head`. Run migration commands one at a time and stop at the first failure: never chain
  them with `;`. Never run `alembic downgrade` on the development database unless the founder asks for it in words (a rollback drops
  tables and their data). Test a downgrade on the test database.
  After a model change in `backend/shared/db/models.py`, write a new migration with
  `alembic revision --autogenerate -m "short message"`, read it, and run `alembic check`.
- Test database (once per Mac): `/opt/homebrew/opt/postgresql@16/bin/psql -d postgres -c "CREATE DATABASE geora_test OWNER geora_app;"`
  run as your Mac user (the Homebrew superuser). The tests build the same tables in it by themselves.
  They find it from `DATABASE_URL` with the database name changed to `geora_test`, or from `TEST_DATABASE_URL`.
  A test database name must end with `_test`. `GEORA_ENV=test` is what makes the code refuse any other database,
  so always set it when you run the backend tests.
- Import the old local files (`state/` and `data/`) into the database, safe to run again, never deletes the files:
  `cd backend && venv/bin/python scripts/import_local_state.py`. It prints counts only.
- Tests, same as CI: `cd backend && GEORA_ENV=test python -m unittest discover -s tests -t .`,
  `cd frontend/diagnose && npm test`.
- Sign in (T4.1) is set in `backend/.env` with these names: `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `OAUTH_REDIRECT_URL`
  (in development `http://localhost:5173/api/auth/callback`), `OWNER_EMAILS` (the emails of the founder and the team, who open /admin) and
  `SESSION_DAYS`. Open the page from port 5173, because the cookie belongs to that address. Invite a customer with
  `cd backend && venv/bin/python scripts/members.py add <workspace id> <email>`. Only an owner starts anything that costs money.
  `AGENT_TOOL_PER_WORKSPACE_PER_DAY` and `AGENT_TOOL_TOTAL_PER_DAY` limit the technical package and the answer capsules.
- Reports for prospects (the page Prospects of /admin) and the result page: `PROSPECT_DAILY_BUDGET_USD` is the most the reports for prospects
  may spend in one day, apart from the free budget. `PROSPECT_LINK_DAYS` is how many days a share link works. `CONTACT_URL` is where the
  button "Talk to us about weekly tracking" goes. `ENABLED_WORK_LINES` lists the lines of work open to customers (content, technical, links),
  and "What we would do first" shows only tasks of those lines.
- Local WordPress to try the plugin (needs Docker, for example OrbStack): `scripts/wp-dev.sh up|down|reset`, site at http://127.0.0.1:8081.
  Run `reset` in your own terminal to see a new admin password and application password. They are shown once and saved nowhere.
  End to end on a fresh site: `GEORA_ENV=test backend/venv/bin/python dev/wordpress/e2e.py` (empties `geora_test`, spends nothing).
- Never read, print, cat or grep the contents of `backend/.env`. To check it, list variable
  names only (`cut -d= -f1 backend/.env`) or count one name (`grep -c '^DATABASE_URL=' backend/.env`).
  Never put a key or password on a command line, in a log, or in a file that is committed.

## Handoff
- When the owner says "继续" or "continue", read `.handoff/CURRENT`, then read
  `.handoff/prompts/<number>.md` and do what it says. If `.handoff/reports/<number>.md` already
  exists, tell the owner there is no new task.
- When the task is done, write the report to `.handoff/reports/<number>.md`, then reply with one line
  only: "已完成 <number>，请让规划助手看报告".
- The report does not contain "what you should understand this time" or interview questions. The
  planner writes those.
- Never write a key, a password or any `.env` content into `.handoff`. The folder is local only and is
  listed in `.gitignore`.
