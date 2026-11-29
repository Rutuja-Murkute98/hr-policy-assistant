# Decisions

One short entry per technology or design choice. A technology is added here before it's added to the code.

## D1. Settings: Pydantic Settings plus a tenant file

- **Problem:** company details, models and thresholds were hardcoded, and bad values only failed later.
- **Options:** plain environment variables, Pydantic Settings, a config service.
- **Choice:** Pydantic Settings for deployment settings, and `config/tenant.toml` for company details.
- **Reason:** settings are checked at startup, and the UI can read the TOML file without installing the API's packages.
- **Trade-off:** one more file, and the UI reads it separately from the API.

## D2. Migrations: Alembic

- **Problem:** there was no way to change the database schema safely.
- **Options:** hand-written SQL, Alembic.
- **Choice:** Alembic, for tables this project owns. Every new table has `tenant_id`.
- **Reason:** it's the standard tool for SQLAlchemy, which `langchain-postgres` already uses.
- **Trade-off:** LangChain still creates its own tables, so migrations only add to them.

## D3. Keep LangChain's vector tables

- **Problem:** the brief needs metadata filters and full-text search, which could suggest new tables.
- **Options:** a custom chunks table, or keep `langchain_pg_embedding` and query it directly.
- **Choice:** keep them, with filters on JSONB metadata. The full-text index is added when the app connects, because LangChain creates this table itself and it may not exist when migrations run.
- **Reason:** moving would risk working code with no measured gain.
- **Trade-off:** `tenant_id` for chunks lives in metadata, not a column. Phase 4 must revisit this for Row-Level Security.

## D4. Containers: Docker Compose for local development

- **Problem:** setup differs between machines.
- **Options:** Docker Compose, or only the embedded PostgreSQL.
- **Choice:** add Compose, and keep the embedded PostgreSQL for machines without Docker.
- **Reason:** the brief asks for it, and the development PC can't run Docker.
- **Trade-off:** the container files can't be run on that PC, so CI has to build them.

## D5. Code checks: ruff, mypy and pip-audit

- **Problem:** CI only ran tests.
- **Options:** ruff or flake8, mypy or pyright.
- **Choice:** ruff, mypy and pip-audit.
- **Reason:** ruff is fast and covers import order, and mypy is widely known and needs no Node.js.
- **Trade-off:** third-party packages without types are ignored by mypy.

## D6. Reranking: none by default, FlashRank or Cohere by choice

- **Problem:** reranking may improve ranking, but Render's free tier has 512 MB and PyTorch is ruled out.
- **Options:** PyTorch cross-encoders (ruled out), FlashRank (ONNX, local), Cohere Rerank (API).
- **Choice:** a setting with three values, off by default.
- **Reason:** both options fit the rules. Cohere needs a key, and FlashRank's memory on Render hasn't been measured.
- **Trade-off:** the default gives up any ranking gain until one is switched on.

## D7. Search defaults

- **Problem:** the brief's target flow uses RRF and a reranker, and later steps depend on which search settings are used.
- **Options:** six combinations of vector, keyword, RRF, weighted fusion, MMR and FlashRank, measured in the [Phase 1 report](../evaluation/reports/history/phase1_report.md).
- **Choice:** vector + keyword search, weighted fusion and MMR, with no reranker by default. RRF is a setting, and off.
- **Reason:** this had the best recall at 0.947, against 0.902 to 0.910 for RRF. FlashRank had the best MRR at 0.920, but adds about 100 MB of memory and more search time.
- **Trade-off:** this departs from the brief's RRF flow because of measurements on draft labels, so it should be re-checked after the golden set is reviewed.

## D7a. Confidence score in place of a fixed distance limit

- **Problem:** the distance limit is tied to one embedding model.
- **Options:** keep the limit, or measure how far the best chunk stands out from all chunks for the question.
- **Choice:** the confidence score, with a gate of 3.0. The distance limit stays as `ABSTENTION_MODE=distance`.
- **Reason:** it's meant to carry over between embedding models, and at 3.0 it blocked no answerable question.
- **Trade-off:** on this model it stops fewer off-topic questions before the model is called: 2 of 26, against 7 for the old limit. The model does most of the refusing, and the carry-over is untested.

## D8. Structured answers with labelled excerpts

- **Problem:** exact-string refusal is brittle, and sources don't show what was used.
- **Options:** parse inline markers from plain text, or structured output.
- **Choice:** structured output with `answered`, `answer` and `cited_chunk_ids`. Excerpts are numbered, such as `[1]`, and the service maps those numbers back to chunk IDs.
- **Reason:** short numbers are harder to mistype than long IDs, and every provider supports structured output.
- **Trade-off:** the answer has to be read from partial JSON while streaming, and a final check can replace streamed text.

## D9. Full-text search through PostgreSQL

- **Problem:** vector search misses exact terms.
- **Options:** PostgreSQL full-text search, a separate search engine, a BM25 extension.
- **Choice:** PostgreSQL `tsvector` with `ts_rank_cd`.
- **Reason:** no new service, and it works on Neon's free tier.
- **Trade-off:** it's BM25-style, not true BM25, and the `english` setting doesn't suit other languages.

## D10. Golden set labels need human review

- **Problem:** the brief says I may only draft ground truth.
- **Choice:** every golden item has `review_status`, and reports state how many are approved.
- **Reason:** labels written by the system's author can be biased, even when checked against the text.
- **Trade-off:** results stay provisional until reviewed.

## D11. Judge model

- **Problem:** the answerer shouldn't grade itself.
- **Options:** another provider, or another model from the same provider.
- **Choice:** `gemini-3.1-flash-lite` by default, set by `EVAL_JUDGE_MODEL`. The answering model is `gemini-3.5-flash-lite`.
- **Reason:** only a Gemini key is available, and the free tier has to cover the run. Other models were retired or allow only 20 requests a day.
- **Trade-off:** same vendor, so errors may be less independent than with another provider.

## D13. Workflow: LangGraph, with one RAG node

- **Problem:** requests now go down several paths, and a paused action has to resume later.
- **Options:** plain Python routing, LangGraph, or a separate agent per category.
- **Choice:** LangGraph, as the brief asks, with one policy path and a category filter instead of per-category agents.
- **Reason:** each step can be tested alone, and pausing for approval and resuming after a restart are built in.
- **Trade-off:** one more dependency, and each policy question now uses one extra model call to understand it.

## D14. Checkpoints only while a run is paused

- **Problem:** Render sleeps and restarts, so a pending approval can't live in memory. But checkpoints copy the chat, which would dodge the retention rules.
- **Options:** keep every checkpoint, a table of our own, or `PostgresSaver` with finished runs deleted.
- **Choice:** `PostgresSaver`, saved only when a run exits or pauses, with finished runs' checkpoints deleted immediately.
- **Reason:** paused runs survive a restart, there are fewer database writes on Neon, and chats live in one place only.
- **Trade-off:** a crash mid-run can't resume, so the question has to be asked again. The library's tables have no `tenant_id` column, so run IDs start with the tenant, and Phase 4 must cover them in Row-Level Security.

## D15. Who approves an action

- **Problem:** the brief says applying for leave needs human approval, but not whose.
- **Options:** the employee confirms, or a manager approves.
- **Choice:** the employee confirms what the bot is about to submit.
- **Reason:** this stops the LLM acting on a misunderstanding, and manager approval needs roles, which come in Phase 4.
- **Trade-off:** this isn't manager sign-off. The mock HR system records the request as `submitted`, not approved.

## D16. Tool results use fixed wording

- **Problem:** an LLM asked to phrase a balance or payslip could change a number.
- **Options:** have the LLM phrase results, or use templates.
- **Choice:** templates. The LLM only picks the tool and its arguments.
- **Reason:** figures can't be changed in the wording, and it saves a model call.
- **Trade-off:** replies are plainer.

## D17. Employee identity from the request, never from the LLM

- **Problem:** a crafted prompt mustn't reach another employee's data.
- **Options:** an employee ID tool argument, or identity from the request only.
- **Choice:** tools have no employee argument. The ID comes from the `X-User-Id` header.
- **Reason:** the model has no way to name another employee.
- **Trade-off:** until Phase 4, anyone holding the API key can set that header, so this must stay on fake data.

## D18. Topic filter off by default

- **Problem:** the brief routes policy questions through a category filter.
- **Options:** always filter, filter and retry, or don't filter.
- **Choice:** built as `USE_CATEGORY_ROUTING`, and off by default.
- **Reason:** on the golden set, a perfect choice of every relevant topic only moved recall from 0.933 to 0.954, and limiting to one topic, as the workflow does, dropped it to 0.869. Many questions cross topics.
- **Trade-off:** this departs from the brief. Other topics stay searchable, so a stray chunk from another policy can appear.

## D19. An "out of scope" label is checked against the policies

- **Problem:** the understanding step refused real questions such as "Who is the CEO?".
- **Options:** trust the model, tune the prompt only, or check with a search.
- **Choice:** refuse only if a search also finds little, with a confidence below 4.5. The search uses an embedding call, not a chat call.
- **Reason:** those questions scored 6.48 and 4.75, while eight off-topic examples scored at most 3.81.
- **Trade-off:** an off-topic question that happens to match a policy reaches the answer step, which can still refuse it.

## D20. Reading uploads: pypdf, python-docx and the standard library

- **Problem:** HR's documents arrive as PDF, DOCX, TXT, HTML and Markdown, and Render has 512 MB.
- **Options:** `unstructured` or `docling` (heavy, with large models), `pdfplumber`, or small single-purpose libraries.
- **Choice:** `pypdf` and `python-docx`, with Python's own HTML parser. Everything becomes Markdown for the existing chunker.
- **Reason:** they're small and need no PyTorch. DOCX keeps real headings and tables.
- **Trade-off:** PDF headings are guessed from numbering and capitals, and PDF tables come out as plain lines. OCR isn't included, so scanned PDFs are refused with a clear message.

## D21. Versions keep old chunks in place, marked as superseded

- **Problem:** the bot must answer "what was the policy before?" without paying to embed old text again.
- **Options:** a separate history table and search, re-embedding old versions, or copying the old rows.
- **Choice:** copy changed and removed chunks, with their embeddings, into the same table, marked `is_current: false`. Normal searches skip them.
- **Reason:** no extra embedding quota and one search path, and full text of each version stays in `document_versions`.
- **Trade-off:** the table grows with each edit. A section that didn't change has only a current copy, which is also what applied before.

## D22. Indexing jobs run in the API process

- **Problem:** indexing can take minutes, and Render has no free background workers.
- **Options:** Celery + Redis, or FastAPI background tasks with a job table.
- **Choice:** background tasks and an `indexing_jobs` table, as the brief prefers.
- **Reason:** free, simple, and each job's progress can be seen and retried.
- **Trade-off:** a restart stops a running job. It's marked failed at startup, and a retry carries on from what's stored. If Render sleeps mid-job, that's when this applies.

## D23. Unanswered questions store no user

- **Problem:** HR needs to see gaps in the policies, but not who asked what.
- **Choice:** record the question and reason only, and apply the conversation retention period.
- **Trade-off:** a question can still contain personal details, because its text is kept as typed. Phase 4 adds masking.

## D24. A provider fallback is off unless set

- **Problem:** the main provider can fail or run out of quota, but sending HR text to another company should be a decision.
- **Choice:** `LLM_FALLBACK_PROVIDER` and `LLM_FALLBACK_MODEL`, unset by default. A fallback is only used if the main model fails before any text is written.
- **Trade-off:** a failure partway through an answer still fails, because half an answer from each model would be wrong.

## D25. Tenant isolation is enforced by the database, per transaction

**Decision:** Every tenant table has a Row-Level Security policy on `app.tenant_id`. Tenant work runs as the
`helpdesk_app` role, set with `SET LOCAL ROLE` and `set_config(..., true)` inside each transaction. Queries keep their
own tenant filters as well.

**Why:** Application filters alone fail silently the day one query forgets its filter. RLS doesn't apply to a table's
owner or a superuser, which is what the app connects as, so it has to change role. Per-transaction settings can't leak
through a connection pool, and they work behind a transaction-pooling proxy such as Neon's, where session settings
could reach another client. With no tenant set, no rows are visible, so a mistake fails closed.

**Trade-offs:** Each transaction costs one more statement. RLS also stops PostgreSQL using a full-text index before it
has checked the tenant, which added 150 to 200 ms per search here, so `langchain_pg_embedding` gets a stored
`search_text` column, added on startup because the library creates that table. Paused-run storage needed a small subclass of LangGraph's
saver, overriding its private `_cursor` method. An integration test fails if an upgrade breaks it. Looking up which
organisation a login or key belongs to has to run as the owner, in a few reviewed methods in `app/identity.py`.

## D26. Chunk ids are prefixed for every organisation but the first

**Decision:** Chunks share one collection and one id column. Other organisations' ids start with `{tenant}::`.
The first organisation's ids don't change.

**Why:** `langchain_pg_embedding.id` is a global primary key. Without the prefix, two organisations uploading
`Leave_Policy.md` would have the same ids, and one upload could overwrite the other's chunks. Keeping the first
organisation's ids means its 539 embeddings and the golden set's labels stay valid, with no quota spent. All writes
also run under RLS, so if an id ever did clash, the database would refuse the write rather than overwrite.

**Trade-offs:** LangChain's own write methods run as the owner, so `PolicyIndex` now writes with its own SQL.

## D27. Sign-in uses OpenID Connect, checked by the API with PyJWT

**Decision:** Streamlit's `st.login` (which needs Authlib) handles sign-in with the provider and passes the ID token to
the API. The API checks its signature, issuer, audience and expiry with PyJWT against the provider's published keys,
and looks up the user by verified email. Accounts must be added by an admin first. Integrations use hashed per-tenant API
keys. `AUTH_MODE=demo` keeps today's shared keys for local work and the sample deployment.

**Why:** The API is the security boundary, so it can't trust a screen's word for who someone is. OIDC means this project
stores no passwords. PyJWT is small and well maintained, and adds no web framework. No self-service sign-up, because an
HR helpdesk shouldn't accept anyone with a Google account. The first sign-in pins the provider's subject id to the
account, and `email_verified` is required, so an unproven email can't claim an account.

**Trade-offs:** An ID token lasts about an hour with most providers, after which the person signs in again, as there's
no refresh yet. A real login needs a client from a provider, which the owner has to create. Tests use a fake provider.

## D37. Password sign-in and self-service sign-up, as a third AUTH_MODE

**Decision:** `AUTH_MODE=password` adds accounts with an email and password, on a sign-in and sign-up page. Passwords are
hashed with Argon2id (`argon2-cffi`), at OWASP's minimum of 19 MB and 2 passes. A session is a random token kept in a browser
cookie, and the database holds only its hash. People who forget a password, or whom HR added, use a one-time code from an HR
admin. The first admin comes from `ops/create_admin.py`. `demo` and `oidc` still work as before.

**Why:** The owner asked for real sign-in with a sign-up page, without needing a client from a provider. This changes D27's
"stores no passwords" and "no self-service sign-up" for this mode, so these limits apply: a new account is always an employee
in the default organisation, with no link to HR records, and an email that already exists can't be claimed, so nobody can take
over an admin by signing up first. The tables holding hashes and sessions are closed to the app's tenant role.

**Trade-offs:** Emails aren't verified, because there's no email service, so anyone can register with any address unless
`SIGNUP_EMAIL_DOMAINS` or `ALLOW_SIGNUP=false` limit it, and even a domain limit isn't proof of who someone is. Forgotten
passwords need an HR admin. Streamlit can't set cookies from the server, so the page sets it with JavaScript, which means it
isn't HttpOnly: a script injected into the page could read it. Sessions can be ended, and they expire, which limits that.

## D38. Each person chooses whether their chats are saved

**Decision:** Saving chats is on by default, with a switch in Settings, kept per person in `user_preferences`. The API reads
it on each question, so no screen can store a chat someone said not to. With it off, nothing goes to `conversations` or
`messages`, the screen sends the recent messages so follow-ups still work, and an unanswered question isn't kept either. The
chat screen always opens on a fresh chat, and earlier chats are opened from History.

**Why:** The owner asked for the same control people have in ChatGPT and Claude. The wording of a question is the personal
part, so it's the part left out.

**Trade-offs:** Actions such as leave requests and tickets are still recorded, because they are real actions and need an audit
trail. Counts and timings still go to the metrics. A chat that isn't saved can't be rated, as there's no stored answer to rate.
Reopened chats have no sources, because sources aren't stored with messages.

## D39. Profiles with a photo, stored in PostgreSQL

**Decision:** A signed-in person can change their name and add a job title, department, work location and photo. The name
stays in `users.display_name`, and the rest is in `user_profiles`. The chat screen crops a photo to a square and shrinks it
with Pillow before sending it, and the API only takes PNG, JPEG or WebP under 300 KB, recognised by their first bytes.

**Why:** The owner asked for a profile with a photo shown on the chat screen. The free stack has no file storage, and a
shrunk photo is about 20 KB, so a database column is simplest. Checking the bytes rather than the file name keeps out SVG,
which can hold a script.

**Trade-offs:** Photos make backups a little larger. Pillow is only needed by the chat screen, so the API doesn't grow.

## D28. Rate limits are counted in PostgreSQL, or Redis if it's set up

**Decision:** Limits per client, per organisation and overall, over a sliding 60 seconds. Counts live in
`rate_limit_hits`, with advisory locks. Setting `REDIS_URL` moves them to Redis (`requirements-redis.txt`).

**Why:** The in-memory limiter forgot everything on a restart, and each server process counted separately. Every
deployment already has PostgreSQL, and the free tiers here have no Redis, so a new service shouldn't be required.

**Trade-offs:** Each limited request adds a database transaction. That's small next to a model call, but Redis is the
better choice at real volume. The Redis path is tested against a fake client, not a real server.

## D29. Personal data is masked before it's stored or sent to a model

**Decision:** Questions are masked at the start of the workflow, so stored chats, prompts, tickets and audit entries
only ever have the masked text. Patterns cover email, Indian phone numbers, PAN, Aadhaar, IFSC, card numbers (with a
Luhn check) and bank accounts when they're labelled. A logging filter applies the same masking to every log line.

**Why:** On Gemini's free tier, what's sent may be used by the provider, so masking only the stored copy would miss the
biggest risk. One place to mask means no path can forget. The assistant has no need for someone's Aadhaar number to
answer an HR question.

**Trade-offs:** If an employee puts a phone number in a ticket request, the ticket says `[PHONE]`. Names and free-text
addresses aren't caught, so this reduces risk rather than removing it. **The rule of sample data only on the free tier
still stands.** The HR email in an answer is kept, as it's public and answers would be useless without it.

## D30. Prompt injection is mainly stopped by what the model can't do

**Decision:** The self-service path, the only one offered tools, never sees retrieved text. Identity comes from the
request, never from the model. Risky actions need a recorded approval. On top of that, excerpts are fenced in the prompt
and can't close their own fence, invisible characters are removed, and uploads that look like instructions get a
warning and an audit entry.

**Why:** No prompt wording reliably stops injection, so the design assumes it can succeed, and limits what success can
do: at worst, a poisoned policy can give a wrong answer with a citation that points at the poisoned text.

**Trade-offs:** Pattern matching on uploads is a signal for a person, not a defence, and it'll miss rewording. Uploads
with warnings are still indexed, because HR text can legitimately say things like "ignore the above rule", and only
HR admins can upload.

## D31. Metrics are rows in PostgreSQL, not a metrics service

**Decision:** Each answer adds a row to `answer_metrics` with counts and times, and HR admins read a summary at
`/admin/metrics` and on the admin screen. No Prometheus or similar.

**Why:** The free stack has nowhere to run a scraper. A free server sleeps and loses anything in memory, and several
server processes would each hold their own counts. PostgreSQL is already there, survives all of that, and Row-Level
Security keeps each organisation's numbers apart. The rows hold no question or answer text.

**Trade-offs:** One more small write per answer. Percentiles are worked out on request, which is fine at this size but
isn't how you'd run a large service. Only chat answers are counted, so other routes are only in the logs. Embedding tokens
aren't counted, because the embedding call doesn't report them.

## D32. Tracing with Langfuse is optional and off by default

**Decision:** Setting both Langfuse keys sends model calls to Langfuse, using a LangChain callback. It's installed
separately (`requirements-tracing.txt`), and masks personal data before anything is sent.

**Why:** Tracing is useful for debugging prompts, but it copies prompts, including policy text, to another service, so that
has to be a deliberate choice. Keeping it out of the API's requirements saves memory on a 512 MB server. Answers must
still work if Langfuse is unreachable, so a failure to start only switches it off.

**Trade-offs:** It's only been tested against a fake, because using it needs an account. Masking won't catch names.

## D33. Load tests use Locust against the real stack with a simulated model

**Decision:** `loadtest/server.py` runs the real API, workflow, database and security checks, and replaces only the
model and embedding calls, with a delay based on measured model times. A small separate run uses the real model.

**Why:** The free tier allows 500 model calls a day, so a real load test can't be run on it, and it would mostly measure
Google's limits. A simulated model finds what this code and database can carry. Locust is installed in its own
environment, because it isn't needed to run the app.

**Trade-offs:** It shows the app's own limit, not Gemini's. It ran on this PC with an embedded database, so **it isn't
evidence of how Render's small server will behave.**

## D34. Backups use pg_dump, and restores rebuild the app's database role

**Decision:** `python -m ops.backup` wraps `pg_dump` and `pg_restore`, writes a list of row counts beside each backup, and
checks the restored data against it. A restore refuses a database that already has tables.

**Why:** Hosted point-in-time recovery varies by plan, and a plain dump is something the owner can hold and test.
Database roles and the owner's privileges don't belong in a dump, because they differ between hosts, so grants are
applied again on restore. Without that, Row-Level Security would be in place but the app couldn't read anything.

**Trade-offs:** A dump is a full copy of the data, unencrypted, so where it's kept is up to the owner. Restoring loses
anything since the last backup. Nothing schedules backups, as the free stack has no background workers.

## D35. Model calls have a time limit by default

**Decision:** Each chat model call stops after 20 seconds, and is retried once. Both are settings.

**Why:** With the provider's own defaults, one answer took 312 seconds during a spike in demand, and the chat screen gives
up at 150. A clear failure the person can retry is better than a long wait, and the workflow already handles a
failed step.

**Trade-offs:** While a provider is very busy, more questions fail rather than eventually getting through. A long answer
from a slow model could hit the limit, so a slower provider may need a higher value.

## D36. Failed tests appear as annotations on GitHub

**Decision:** CI uses `pytest-github-actions-annotate-failures`, which reports each failed test as an annotation.

**Why:** GitHub only shows a run's logs to someone signed in, but annotations can be read without logging in. So a failure
can be diagnosed from the run's page or API, by a person or a tool without the owner's GitHub login. It does nothing outside
GitHub Actions.

**Trade-offs:** One more test dependency, and GitHub limits how many annotations a step shows, so a large failure may not
list every test.

## D40. A deployment is checked from the outside, and its database by trying to read across organisations

**Decision:** Two scripts check a deployment. `ops/check_deployment.py` calls the running API over HTTP, as the chat screen does,
and needs only `httpx`. `ops/check_database_security.py` connects to the database, switches to the app's role, and counts rows it
can see from other organisations, in transactions that are rolled back. CI starts the Compose stack and runs the first script
without the model.

**Why:** Phase 7 has to show the deployed system works, and tests on one PC can't show that. Reading the database's settings isn't
enough on its own, because hosts differ in what roles can do, and a table's owner skips Row-Level Security unless it's forced.
Trying the reads as the app does is the direct proof. A greeting goes through sign-in, rate limits, the database and the workflow without a
model call, so CI can start the real containers with no model key.

**Trade-offs:** The full deployment check uses about 25 model calls, so it's run by hand after a deploy, not on a schedule. The CI
check proves the stack starts and the request path works, not that answers are good: that stays with the evaluation. The database
check reads every protected table, which is slow on a large database.

## D41. Labels are reviewed on a local screen, and real questions wait as candidates

**Decision:** `evaluation/review_app.py` is a Streamlit screen run on the owner's PC. It edits `golden_set.json` and
`agent_set.json` directly and refuses labels the tests would reject. Unanswered questions and answers rated down come from a new
admin endpoint, are downloaded from the admin screen, and are imported into `candidates.json`. They only join the golden set when
the reviewer promotes and labels them.

**Why:** The labels live in the repository, so every review shows up as a normal git diff, and the deployed app can't write to the
repository anyway. Streamlit is already in the project and needs no new dependency. A candidate has no labels, so in the golden set
it would count as answerable with nothing to check and quietly lower the results.

**Trade-offs:** Reviewing needs a checkout of the repository and Python, not just a browser. Moving candidates from the live app is
a manual download and import, so it happens only when someone does it.

## D42. Several judges from any vendor, with their agreement, and a citation score that needs no model

**Decision:** Judges are set as `provider:model`, with `--judge` or `EVAL_JUDGES`, using the same provider code as the app. Every
judge's verdict is kept, the first is the main one, and agreement between each pair is reported with Cohen's kappa. The judge also
says whether an answer is relevant. A new deterministic score, `statements_cited`, is the share of an answer's statements that
carry an inline citation. The report has a separate block for approved items only. RAGAS isn't used.

**Why:** A judge from the answering model's vendor may share its blind spots, and agreement between two judges shows how far either
can be trusted. Keeping older single-judge results readable means earlier runs still compare. RAGAS would add a large dependency
and its own model calls for scores the existing judge already gives, so it wasn't worth it here. The citation score caught two saved
answers with no inline citation that every other metric passed.

**Trade-offs:** Only the Gemini judge has run live, because there's no key for another vendor here. More judges means more calls.
The citation score can't tell whether a cited excerpt really supports the statement: the judge checks that.

## D43. The evaluation runs every night with the real model, and coverage has a floor

**Decision:** A scheduled GitHub Actions workflow runs half the golden set every night, through the full workflow, judges it, and
fails if a result drops below the quality gate's floors. The indexed database is saved with `ops/backup.py` in the Actions cache,
and only rebuilt when the policies, chunking or schema change. CI also measures test coverage with `pytest-cov`, and fails below a
floor.

**Why:** The committed-report gate (D12) proves a measurement was recorded, not that it still holds. A nightly run with the real
model catches a regression from a model or provider change that no code change shows. Re-indexing every night would use about 540
of the free tier's 1,000 daily embeddings, on the key the live app also uses. Half the set keeps the nightly cost down, and the other
half can be run by hand.

**Trade-offs:** It uses about 200 model calls a night from the same free quota as the live app, and needs a `GOOGLE_API_KEY`
repository secret, without which it skips. Scheduled runs only happen on the default branch. Two pinned test dependencies are added.
A coverage floor can be met by tests that run code without checking it, so it guards against untested code, not weak tests.

## D44. The quality gate fingerprints the labels that change a result, not the whole label file

**Decision:** The fingerprint behind the CI quality gate (D12) now covers the answering code and, for each golden item that isn't
rejected, only its question, history, category, chunks, facts and refusal flag. Approving an item or editing its notes leaves it
unchanged. Rejecting an item or changing its labels changes it.

**Why:** It used to hash the whole golden-set file, so every approval made with the review screen (D41) would fail CI until the
full evaluation was run again, which costs most of a day's free model quota. That would have made reviewing expensive and slow,
which is the opposite of what Phase 8 needs. Approval doesn't change any result, so it shouldn't change the fingerprint.

**Trade-offs:** The block of results for approved items only (D42) isn't covered by the fingerprint, so it can be out of date
after a review until the evaluation runs again. The nightly run (D43) refreshes it.

## D45. Questions are drafted for policy sections that no test covers

**Decision:** `python -m evaluation.candidates draft` asks the chat model for one question per policy section that no golden item
labels, skipping boilerplate sections and very short ones. Each draft keeps only facts found word for word in its section, and
waits in `candidates.json` with its section already labelled, for the reviewer to check and promote.

**Why:** New policies, and neglected parts of old ones, otherwise get no tests: when Phase 8 started, 8 of the 33 policies had one
labelled chunk or none. Drafting from the section itself gives the reviewer a starting point with its labels already in place.

**Trade-offs:** A drafted question is the model's idea of what an employee asks, so it can be easier or more literal than real
questions, and the reviewer must check it. It works from the policy files in the repository, so a policy uploaded only through the
admin screen isn't covered until its file is added here. It uses one model call per section.

## D46. Every step of an answer is timed, and question vectors are cached in PostgreSQL

**Decision:** Each workflow step's time is stored with the answer's metrics, in a `step_ms` column, and summarised on the admin
Usage tab. The evaluation times only the attempt that worked. A question's vector is kept in a `question_embeddings` table, keyed
by organisation, embedder and a hash of the masked question, under Row-Level Security, and removed after the conversation
retention period. `CACHE_QUESTION_EMBEDDINGS` turns it off.

**Why:** Model time was one total, so the slow step couldn't be found, and the Phase 8 run reported a p95 of 37.66 s that was
mostly waits between retries. With steps timed, searching turned out to take about a second per answer, mostly the embedding call,
which a repeated question doesn't need. PostgreSQL is already there, so the cache needs no new service, and it survives the free
API sleeping.

**Trade-offs:** One more table, and a read and a write per new question. The key keeps letter case, so "Leave policy?" and "leave
policy?" are cached separately. A vector is derived from a question, so it's handled like the question: per organisation, and
deleted on the same schedule.

## D47. A first message is searched while the model reads it, and a separate router model is allowed

**Decision:** For a message with no chat before it, the search for the message as typed starts in a background thread while the
model works out what the message is. If it's a policy question, or an off-topic one to check, that search is used, and otherwise it's
dropped. A follow-up still waits for its rewritten question. `SEARCH_WHILE_UNDERSTANDING` turns it off. `ROUTER_MODEL` and
`ROUTER_PROVIDER` can name a separate model for reading messages.

**Why:** Reading the message and searching were done one after the other, though a first message can be searched as it is. On 20
golden questions with the real model, the median answer fell from 3.77 s to 3.19 s, and to 2.94 s with the vector cache warm, with
the same recall, facts and refusals. Reading every message is a full model call, so a smaller model there is the next lever. The
setting lets that be measured without code changes.

**Trade-offs:** A message that turns out to be a self-service request or about an old policy version still costs one search, which
is thrown away. The search runs on the raw wording rather than the model's rewrite, which made no difference on this sample. A router
from another provider sends each message to that provider too. The p95 target isn't met: the slowest answers are the model's own
spikes, which this doesn't touch.

## D48. Checked answers to repeated first questions are cached, matched only by their exact words

**Decision:** An answer that passed the citation check, to a first message the model read as a policy question, is kept in an
`answer_cache` table. It's keyed by organisation, the answer model and a hash of its prompt, and a hash of the question's masked
text with case, spacing and closing punctuation evened out. Each row records a hash of the organisation's `policy_documents` rows
when its question was asked, and is only served while that hash is current, so any upload, change or removal stops it being used.
Follow-ups, filtered searches, abstentions and anything that went near a self-service tool are never cached. Rows are under
Row-Level Security and removed after the conversation retention period. `CACHE_ANSWERS` turns it off. Evaluations turn it off unless
`--answer-cache` is given, so a re-run measures the model, not stored answers.

**Why:** The plan allows matching by vector similarity, but only "within a similarity it was measured to be safe at", and nothing
in the golden set measures that: it has no labelled pairs of questions that should and shouldn't share an answer. Two questions a
few words apart can need different answers ("earned leave on probation" and "earned leave after probation"). Exact words are the
one match that's safe without that measurement, and employees do repeat the common questions. A cached answer costs no model call
and no quota.

**Trade-offs:** A reworded question misses the cache. An answer is reused for up to the retention period while the documents stay
the same, so a model or prompt improvement only reaches cached questions through the key, which includes both. The documents hash is
one more query per first message, combined with the lookup.

## D49. A clear first message with a strong search skips the model reading it

**Decision:** With `SKIP_UNDERSTAND_WHEN_CLEAR` on, a first message is first checked against a list of words that can make it about
the employee's own records, an action, an old policy version or the bot's own rules, such as "my", "apply", "balance", "was" or
"ignore". If there are none, it's searched straight away, and if the best chunk's confidence is at least
`SKIP_UNDERSTAND_CONFIDENCE` (4.5), it goes to the answer as a policy question with no model call to read it. Otherwise the model
reads it as before, and the search already made is reused.

**Why:** Reading the message was the slowest step after writing the answer: 1.7 s at the median and 6.4 s at p95 on all 200 golden
questions. 4.5 is the strength at which a search already overrules the model's "out of scope" label (D47's route), so above it the
model's reading can only change the route for a self-service or old-version request, which the word list catches. Measured with
real searches and no chat model (`evaluation/fast_path_check.py`), 75 of the 180 golden first messages and 16 of the 100 agent
messages would skip it, and every one of them was a policy question when the model read it in the recorded runs. That includes two
off-topic agent messages that the strong-search rule already sends to the policy path, where the answer model says it can't find
them.

**Trade-offs:** A message that passes the word check but searches weakly now waits for its search before the model reads it, adding
the search time to those messages. The word list is English, so other languages always go to the model, which is safe but slower. The
answer model, not the router, then has to refuse a strong-searching question the policies don't answer, as it already did after the
override.

## D50. The request path stays synchronous, and answer length and prompt size are left as they are

**Decision:** The API's endpoints stay plain functions, and `LLM_MAX_TOKENS` and the answer prompt are unchanged. The plan's async
path and length tuning are not done in Phase 9.

**Why:** FastAPI runs a plain endpoint, and a streamed answer's generator, on its thread pool, 40 threads by default, so a slow model
call holds one thread, not the server. Rewriting the workflow and every store as async would only matter with more people at once than
that, which the load test after deployment has to show first. On length: over the 246 answers stored in the last three days of
evaluation runs, an answer used 119 output tokens at the median, 200 at p95 and 280 at most, from about 1,450 input tokens. The time to
write an answer barely followed its length (correlation 0.04), so a lower cap or a shorter prompt has nothing to cut: the slow answers
are the provider's delays.

**Trade-offs:** Each waiting request holds a thread and its memory. If the load test shows threads running out, or memory near
Render's 512 MB, the async path is the next step.

## D51. No separate router model by default

**Decision:** `ROUTER_MODEL` stays unset, so the answer model reads each message. The setting remains, for a deployment that
needs the router's separate quota.

**Why:** On the 100 agent messages, `gemini-3.1-flash-lite` as the router got 0.96 of intents right against 0.95 for the recorded
run, so it reads messages as well. But it wasn't faster: reading a message took 1.54 s at the median and 6.77 s at p95, against
1.70 s and 6.38 s for the answer model on the golden set. Its only gain is a quota of its own. A first trial on 12 November was
stopped by its 503 and 504 errors, and the evaluation now retries an answer whose model call fell back, rather than scoring it.

**Trade-offs:** Every message uses the answer model's quota. The shortcut (D49) already avoids that call for 75 of the 180
golden first messages.

## D52. Each organisation's settings are stored as changes to the deployment's, and checked again on use

**Decision:** A `tenant_settings` table holds, for each organisation, only the settings it has changed, as one validated JSON
document with Row-Level Security. Each setting is read through one function: the organisation's value if it set one, otherwise
the environment variable, otherwise the default in `app/config.py`. A process rereads an organisation's settings at most every
10 seconds, and straight away after its own change, and rebuilds that organisation's workflow when they differ.

**What an organisation can change:** its branding and HR email, its categories, its chat model from `ALLOWED_CHAT_MODELS`, the
temperature, the search thresholds and number of excerpts, the refusal wording, the tone and answer length, and the switches for
self-service, the answer cache and the shortcut (D49). Secrets, the model provider, the embedding model, rate limits and
retention stay deployment settings: they cost money, protect the shared quota, or need legal sign-off.

**Why:** Storing only the changes means a new deployment default reaches every organisation that didn't change it, and the
evaluation, which uses no organisation settings, measures exactly what an organisation gets by default. Checking again every 10
seconds lets a change reach every server process without a message bus. The organisation can only pick models the deployment
owner listed, so it can't run up a bill or send its data to a provider nobody agreed to.

**Trade-offs:** For up to 10 seconds, another process can still answer with the old settings. Rebuilding a workflow runs its
cleanup again. With the default tone and length, the prompt is exactly as before, so the answer cache and the evaluation stay
valid. The embedding model stays one per deployment until a change can start a re-index (Phase 10 part 2).

## D53. The model suggests a category for an upload, and HR confirms it

**Decision:** On the upload screen, HR can ask for a suggestion. The API reads the file as it would for an upload, sends the
title and the first 4,000 characters to the organisation's answer model, and asks it to pick one of the organisation's own
categories, with a one-line reason. The suggestion fills in the category, and HR changes it or uploads. Nothing is stored
until HR uploads. Without a category, an upload still falls back to the tenant file's list of files, then the default.

**Why:** A new organisation shouldn't need someone to edit `tenant.toml` to file its policies, and a person seeing the choice
catches a wrong guess before it changes what searches find. The answer is checked against the list, so a document that tries
to steer the model can't invent a category. The text is fenced as data, like policy excerpts in answers.

**Trade-offs:** One model call per suggestion, only when asked. The file is read twice: once for the suggestion, once on upload.

## D54. A new embedding model is applied by re-embedding into a staging table, then switching in one transaction

**Decision:** When the deployment's embedding model changes, each organisation keeps searching its old collection, with
the old model, while a background job re-embeds every one of its chunks, current and superseded, into `reindex_vectors`. When
all are done, one transaction moves the chunks to the new collection with their new vectors, moves the document records,
versions and jobs with them, and records the new model. The job resumes where it stopped, and an admin can retry it.

**Why:** Before this, changing `EMBEDDING_MODEL` pointed search at an empty collection until someone ran a rebuild by hand, so
every answer was a refusal. Chunk ids are unique across all collections, so embedding straight into the new collection would
take chunks out of the old one while it's still being searched. A staging table avoids that, and the switch is all or nothing.

**Trade-offs:** The old model is still called for questions until the switch, so both models need to work for that time.
Embedding every chunk again costs quota: 539 calls for the sample policies. Uploads during the job go to the old collection,
and the job embeds them too before switching.

## D55. Who a section applies to is tagged by the model, a document at a time, kept apart from the chunks

**Decision:** For each section, the answer model records who it's limited to: bands, locations, employment types, and
probation. Most sections are for everyone and get no tag. The model sees one whole document per call, and only its untagged
sections. Tags live in `section_audiences`, keyed by the chunk's id and a hash of its text, so an edited section counts as
untagged until it's tagged again. HR can correct any tag, and a correction is never overwritten by the model. Tags are used as
soon as they exist, because they only change the order of search results, never what can be found.

**Why:** Matching words was tried first and is too noisy: "intern" is inside "internal", and "all employees, contractors and
interns" means everyone. One call per section would need 539 calls for the sample policies, more than a day's free quota; one
per document needs 33. Keeping tags out of the chunk metadata means indexing, versions and re-embedding (D54) don't have to
carry them, and nothing is embedded again when a tag changes.

**Trade-offs:** A wrong tag can push a section down until HR fixes it, but it can't hide it. One extra query per search reads
the tags of the 20 candidates.

## D56. The asker's details come from the HR system, never from the model, and the employee can correct them

**Decision:** Before a question is answered, the workflow reads the asker's band, location, employment type and probation
status from the HR system adapter. Search moves sections that fit them up, and sections only for other groups down, by a
fixed amount, without removing either. The answer prompt gets a line describing them, and a rule to say which group a rule
is for. Every answer returns the details it used, and the chat screen lets the employee correct them for their next
questions. A correction only changes what's preferred and how the answer is worded, never what the person can see or do.
The answer cache keys on these details too, so one person's answer is never served to someone it doesn't fit.

**Why:** The model guessing someone's band from the chat would be wrong and could be steered. HR data can be out of date, so
the person needs to see it and say so. With no details, such as for an anonymous request, the prompt is exactly as before.

**Trade-offs:** Repeated questions only hit the cache for people with the same details. Corrections last for the chat
screen's session; they aren't stored, so HR's record stays the one source.

**Changed after measuring:** moving sections for other groups down was wrong. On the 62 persona questions, searched
without the answer model, it found a labelled section for 0.548 of them, the same as no preference. The section an
intern needs for "Can I take a salary advance?" is the one limited to confirmed staff, which says interns aren't eligible,
and the rule pushed it down. Moving up every section limited to some group, when the person's details decide whether
they're in it, found 0.742 at 0.06, against 0.661 at 0.03 and 0.726 at 0.1. On the golden set's first messages asked as
`E1001` it scored 0.941, against 0.938 with no preference. So that's the rule, at 0.06. Which group a rule fits is left
to the answer, which is told who is asking. `evaluation/persona_search.py` repeats the comparison.

## D57. PDFs are read with pdfplumber, for tables and for headings from the document's own fonts

**Decision:** `pdfplumber` replaces `pypdf` for reading uploaded PDFs. Tables become Markdown tables, and a line is a
heading when its font is larger than the body text, or bold and short. A PDF whose fonts show no headings falls back to the
numbered-line guess used before. Word documents keep their heading styles, now including custom styles based on a heading
style, and their tables become Markdown tables too. `fpdf2` is added for development only, to make test PDFs from the sample
policies, so old and new extraction are compared on the same documents.

**Why:** HR policies hold their numbers in tables, such as leave by band or room rent by band. `pypdf` returns a table as
loose words, so "Band 4 to Band 5 ... Rs. 5,000" can come apart and be cited wrongly. `pdfplumber` finds the table's cells.
It needs no PyTorch: it's pure Python on `pdfminer.six`, with `pypdfium2` for page images. Fonts are a better sign of a
heading than numbering, which plenty of policies don't use.

**Options not taken now:** Docling and OCR are heavier, and are part A2 of Phase 12, behind settings, off on the free API.

**Trade-offs:** About 10 MB more in the API image. `pdfplumber` is slower than `pypdf` on large files, which only matters
on upload. A table split across two pages comes out as two tables.

## D58. Scanned pages are read by Tesseract in a worker of your own, never by a cloud service

**Decision:** OCR runs in a separate container, `ops/ocr`, with Tesseract. The API sends a PDF to it only when `OCR_URL`
is set, and only for pages with no text of their own, such as a scan inside an otherwise normal PDF. The worker renders those
pages, reads them, and returns each line with its height, so headings are found from size, as for a normal PDF. With
`OCR_URL` empty, the default, a scanned PDF is refused as before. Google Document AI isn't offered.

**Why:** The owner chose local OCR only: a scanned HR document can hold personal data, such as a signed offer letter, and
the worker keeps it on a machine the organisation runs. Tesseract and page rendering need about 100 MB and a lot of memory
while reading, which the free API host doesn't have, so it can't run inside the API.

**Trade-offs:** Tesseract is less accurate than cloud OCR on poor scans and handwriting, and it doesn't find tables, so a
scanned table becomes lines of text. Each scanned page takes a few seconds. The worker isn't on the free hosting: it runs
with Docker Compose on a machine of your own, with `--profile ocr`. Tesseract isn't installed on the development machine, so
its real output is tested where it is installed, such as GitHub's runners.

## D59. Policies can sync from a folder, Google Drive or SharePoint, through the same path as an upload

**Decision:** An organisation's HR admin can add sources: a watched folder, a Google Drive folder, or a SharePoint folder
through Microsoft Graph. Each source is a `Connector` with three calls: list the files, fetch one, and say what changed
since the last sync. A sync fetches only new or changed files and passes each one to the same code as an upload, so
extraction, content hashes, versions, indexing jobs and category checks all work as for an upload, and only changed
sections are embedded. A file gone from the source stops being answered from, as a removal from the admin screen would,
unless the source is set to keep it. Sources sync on their own schedule, from a thread in the API, and on demand.

**Where each one is allowed:**
- A watched folder must be inside `SOURCES_ROOT`, in a folder named after the organisation, so no admin can point the API
  at another organisation's files or at the server's own.
- Google Drive and SharePoint use credentials the deployment owner sets: a service account for Drive, and an app
  registration for Graph. Each is off until those are set. An organisation only names the folder, and the owner shares it
  with the service account.

**Why:** HR keeps policies in shared folders, and a copy uploaded by hand goes out of date. Sending synced files through
the upload path means one set of checks, tested once. Drive and Graph are called with `httpx` and `PyJWT`, which the API
already has, rather than Google's and Microsoft's client libraries, which are large.

**Trade-offs:** A file's name has to become a policy name, so "Leave Policy 2026.pdf" becomes `Leave_Policy_2026`, and the
same name in two sources is the same policy. The sync thread only runs while the API is awake, and the free host sleeps
when idle. Neither Drive nor Graph has been called for real: no credentials exist for this project, so both are tested
against recorded shapes of their replies.

## D60. After a policy is indexed: its review date, a summary of what changed, and any clash with other policies

**Decision:** Three checks run after a document is indexed, from an upload or a sync, each on its own so one failing
doesn't stop the others.
- **Review date:** read from the document's "Next Review:" line, as most policies have one, or set by HR on upload. The
  admin screen shows which policies are past it. No model.
- **What changed:** for a new version, the sections added, removed or reworded are sent to the answer model, which writes
  two to four plain sentences for HR. One call per new version.
- **Clashes:** sentences that state a figure, such as days, an amount or a number of years, are paired with sentences
  elsewhere, in any policy including their own, that share most of their words but state a different figure. The model
  sees each pair of sections with those sentences and their headings, and says whether they can't both be true for the
  same employee. Pairs are sent in batches, and every verdict is kept against a hash of both texts, so no pair is asked
  about twice. HR sees each clash and marks it resolved or not a clash. No embedding is made.

**Why:** The five known contradictions in the sample policies are all about figures: days of leave, an amount, a number of
days and a number of years. Comparing every section with every other would be 145,000 pairs. Comparing whole sections by
their stored vectors was tried first: two of the five sat 10th and 14th nearest, as a section on probation covers many
things, and every section "had a figure" from its heading's number, which left 1,526 pairs. Sentences that share at least
3 main words, and half the shorter one's, found all five in 352 pairs of sections. One of the five is inside one policy,
its summary against its schedule, so a section's own policy is searched too.

**Trade-offs:** A clash between sections that don't look alike, or that don't state a figure, isn't found. The model can
call two compatible rules a clash, so HR can dismiss one, and a dismissed pair isn't raised again until either text
changes. The summaries are the model's reading, not a legal diff: HR should check them.

## D61. Small-to-big, contextual headers and splitting questions were measured, and all three stay off

**Context:** Phase 12 part B tried three ways to find better sections, each kept only if it beat the current search.
`evaluation/retrieval_experiments.py` scored each against the current search on the same 200 questions, as
`run_eval retrieval` does, with the same question vectors. The labels aren't reviewed yet.

| | Current | Splitting questions | Contextual headers | Small-to-big |
|---|---:|---:|---:|---:|
| A relevant section in the top 5, of 160 | 0.975 | 0.981 | 0.988 | 0.969 |
| The same, held-out check questions | 0.988 | 0.988 | **0.976** | **0.951** |
| Recall at 5 | 0.940 | 0.941 | 0.938 | 0.922 |
| Questions to refuse that still reach the model, of 40 | 36 | 36 | 34 | **40** |
| Search time, 95th percentile | 0.27 s | 0.64 s, plus a model call | 0.27 s | 1.84 s |

**Decision:** all three stay off, and none is built into the app.
- **Small-to-big** (pieces of two or three sentences searched, the whole section sent) lost 3 questions and found 2, lost
  more on the held-out questions, let every question that should be refused through to the model, and searched 4 times
  slower. The sample policies' sections are already short, a median of 565 characters, so there's little to gain.
- **Contextual headers** (a one-sentence summary of the policy before each section) found 3 more questions and lost 1,
  "Can I work from home while I am on probation?", which is on the held-out side. It ranks the first relevant section
  higher and keeps two more off-topic questions from the model. It's the most promising, but a net 2 of 160 on labels no
  one has reviewed, with a loss where it was checked, isn't a clear win. It would also re-embed every section and add a
  model call to every upload.
- **Splitting questions** found 1 more question, "Can someone on a PIP work from home and also apply for a salary
  advance?", and lost none. It costs a model call for every question that may ask two things, 32 of the 200, on a free
  tier of 500 calls a day, and slows those questions by a second or more.

**Why:** a change to search is kept only when it wins, and each of these either lost somewhere or won by a single
question at a cost. The numbers are in `evaluation/reports/retrieval_experiments.json`.

**Trade-offs:** the gains are small enough that reviewed labels could change the verdict. Contextual headers should be
measured again, with an answer run, once the labels are reviewed. Splitting could be free if the step that already reads
each question also gave its parts, which would be worth trying when that step's prompt next changes.

## D62. What makes the bot an HR bot lives in a domain pack, and each organisation chooses one

**Context:** Phase 14 makes the same code serve a second domain, IT Support. Today the HR wording is spread through
`app/`: the answer and routing prompts, the refusal and greeting wording, the tools and their mock HR system, the
categories and the sample policies.

**Decision:** a domain pack is a folder, `domains/<id>/`:
- `pack.toml`: the domain's name, its fixed wording (refusal, greeting, out of scope, clarify), its default categories,
  the tools it offers, where its sample documents are, and its evaluation set.
- `prompts/`: each prompt the models get, as a text file with named placeholders such as `{legal_name}` and `{today}`.
- Its tools, as Python code inside the pack, loaded by name.

`app/` keeps only what every domain shares: search, the workflow, accounts, isolation, settings. Each organisation has
a `domain`, `hr` unless chosen otherwise, and its workflow is built from that pack. HR is the first pack. Its prompts
were moved word for word, and a test compares every prompt with a copy saved before the move.

**Why:** a second domain should need a new folder, not edits across `app/`. Prompts as files can be read and reviewed
by someone who isn't a programmer. Keeping the HR prompts identical means the move needs no new evaluation to trust, and
the recorded results still describe the same prompts.

**Trade-offs:** a pack's prompts and tools run with the code's trust, so only the deployment's owner adds packs, never
an organisation's admin. The quality gate's fingerprint covers the packs' prompt files, so a prompt change still needs a
new evaluation run. A prompt read from a file is one step further from the code that uses it.

## D12. CI quality gate reads a committed report

- **Problem:** CI has no model key, and the real corpus embeddings are too large to keep in the repository.
- **Options:** spend API quota in CI, store embeddings, or check a committed report.
- **Choice:** CI checks the committed metrics against limits, and also checks a fingerprint of the retrieval code and golden set, so a change without a fresh report fails.
- **Reason:** deterministic and free, and it still catches a change that wasn't re-measured.
- **Trade-off:** it trusts the committed report, so it proves a measurement was recorded, not that CI repeated it.

## D63. app/ is grouped into subpackages by what each part does

**Context:** `app/` had about 30 modules in one folder, so it was hard to see which belonged together.

**Decision:** `main.py`, `config.py` and `db.py` stay at the top. The rest are in `api/`, `auth/`, `chat/`,
`documents/`, `monitoring/`, `organisation/` and `safety/`, beside `agent/`, `rag/` and `connectors/`. Module names
didn't change. Entries above this one, and earlier reports, name the old paths.

**Why:** a new reader can find a part by its folder, and the entry point, `app.main:app`, is unchanged, so nothing
about running or deploying differs.

**Trade-off:** every import changed once, and a branch made before this needs its imports updated.
