# Testing

## Summary

| Suite | Location | What it covers | Live LLM calls? | Last verified run |
|---|---|---|---|---|
| Backend automated tests | `backend/tests/` (pytest) | Output parsing/validation, database PII/uniqueness/batching, identity/RBAC, marketplace, campaign/posting close/archive/restore and edit flows, applicant-history preservation, automatic application screening, AI-interview worker/session/report flow, retries/cancellation, prep suite, health/readiness | No | 288 passed, 31 dependency/deprecation warnings (SQLite; 2026-10-02; the changed scorecard-evidence integration case also passed focused verification) |
| Frontend type-check | `frontend/` (`npm run typecheck`) | TypeScript type safety across the whole app/components tree | N/A | 0 errors (2026-10-02) |
| PostgreSQL contract | `backend/scripts/verify_postgres.py` | Tenant/user RLS for campaigns, AI-interview sessions/turns/reports/notifications, cross-user update denial, worker context, and atomic concurrent job claims | No | Runs in PostgreSQL 17 CI; not run locally in this session |
| Browser suite | `frontend/tests/` (`npm run test:e2e`) | Application submit/status, candidate consent, speech transcript correction and text accommodation, draft save/return/recovery, human meeting/scorecards, posting/team and prep flows | No | 24 passed (2026-10-02; includes focused rerun of changed scorecard and accommodation tests) |
| Live AI-interview provider smoke | `backend/scripts/smoke_ai_interview_provider.py` | Synthetic screening and answer-assessment calls through the configured CrewAI provider; schema and evidence-gate checks | **Yes** | Opt-in only; not run because provider credentials/network were not supplied |

The AI-interview tests use deterministic mocked model calls and mocked browser
API responses. They verify orchestration and UI behavior, not the quality of
a live provider response. The PostgreSQL contract now runs in CI and exercises
synthetic AI-interview rows under a non-owner role. SQLite success alone is
not proof of PostgreSQL RLS or concurrency behavior.

The offline suite also replays deterministic core questions and checks that
the structured minimum-criteria gate is invariant to synthetic changes in
unrelated identity fields. This is a narrow regression check, not a fairness
audit or a substitute for role-specific, human-adjudicated, cross-model
evaluation.

## Running the backend suite

```powershell
cd backend
pip install -r requirements.txt -r requirements-dev.txt
pytest -v
```

Or with coverage:

```powershell
pytest -v --cov=. --cov-report=term-missing
```

### PostgreSQL contract and concurrency proof

The SQLite suite is not a substitute for PostgreSQL behavior. With a local
PostgreSQL database configured, run:

```powershell
$env:DATABASE_URL="postgresql://user:password@localhost:5432/interviewtest"
python backend/scripts/verify_postgres.py
```

The verifier initializes the schema, checks organization and candidate RLS
visibility for synthetic AI-interview sessions, turns, and reports using a
temporary non-owner role, verifies cross-candidate update denial and worker
organization context, and races two workers against one durable job to prove
that exactly one claim wins. It removes synthetic rows before exiting. CI runs
the same contract against PostgreSQL 17.

### Opt-in live AI-interview provider smoke

The default suite never makes paid model calls. To validate the configured
provider with synthetic (not real candidate) content, configure
`GEMINI_API_KEY` or `AGENT_BASE_URL` and explicitly opt in:

```powershell
$env:RUN_LIVE_AI_INTERVIEW_SMOKE = '1'
python backend/scripts/smoke_ai_interview_provider.py
```

This makes two provider calls and prints only schema/grounding status, not
prompts, answers, provider output, or credentials. It does not establish hiring
quality, fairness, latency, retention compliance, or production readiness.

### Interview assessor eval

`backend/evals/answer_cases.json` holds 25 synthetic answers with an allowed
score band and a reason for each: strong, terse but correct, polished but
wrong, non-answers, prompt injection, and pairs that differ only in phrasing or
background. The eval grades each result in code and returns `PASS`, `REVIEW`,
`BLOCKED` or `INCOMPLETE` (provider errors, which are never scored against the
assessor). Weak answers passed and strong answers failed are reported
separately.

```bash
cd backend
python scripts/run_answer_eval.py --self-check
```

The self-check is free and offline. It confirms that every case can be passed
and that six deliberately broken assessors are stopped. To evaluate the
configured model (paid; 75 calls at the default three trials, before provider
retries):

```bash
RUN_LIVE_ANSWER_EVAL=1 python scripts/run_answer_eval.py --live --output report.json
```

Add `--baseline report.json` on a later run to list the cases that changed.

**Limits.** The score bands were drafted by an AI assistant and no person has
reviewed them, so a pass means "consistent with these bands", not accurate or
fair. No live run has been recorded yet. Both splits are visible in the
repository, so `holdout` only means "do not tune prompts on these". Have two
people label the answers independently before relying on the results.

### Why the suite never calls a live LLM

Every route-level test (`backend/tests/test_routes.py`) monkeypatches
`routes.run_screening`, `routes.run_technical_evaluation`, etc. — the exact
function references `routes.py` imported from `crew_runner.py` — with
deterministic async fakes that return a fixed, valid verdict shape. This
means:

- The suite runs in seconds, for free, with no API key and no network
  access, in any CI runner.
- It proves the **orchestration logic** in `routes.py` is correct
  (status transitions, idempotency, guard ordering, PII projection,
  duplicate/late-submission handling) — which is where the actual bugs
  documented in `CODEBASE_REVIEW.md` (B01, B03, B04, B05) lived.
- It does **not** prove the LLM will actually produce parseable,
  schema-valid JSON for a given prompt against a given model — that's a
  property of the model/prompt pairing, not of this code, and is exercised
  separately (see "Live agent smoke test" below).

### Test files

- `tests/conftest.py` — shared fixtures: `isolated_db` (fresh SQLite file
  per test via `tmp_path`, never the developer's real `backend/evalia.db`),
  `isolated_verdicts_dir` (fresh verdicts directory per test), `client` (a
  `TestClient` wired to both, using `with TestClient(main.app) as client:`
  so FastAPI's `lifespan` startup hook — `init_db()` — actually runs).
- `tests/test_crew_runner_parsing.py` — unit tests for
  `crew_runner._parse_json_output` / `_validate_verdict`: invalid JSON,
  markdown-fenced JSON, JSON surrounded by prose, out-of-range scores,
  unknown decision enum values, missing required fields (including
  confidence — there is no silent default). These are the direct regression
  tests for `CODEBASE_REVIEW.md` finding B03 ("model failures become
  candidate judgments").
- `tests/test_database.py` — PII projection (`resume_text` never appears in
  any public query result), batched verdict-summary fetching (proves a
  single query answers for N evaluations, not N queries — the fix for the
  original N+1 pattern in the `/evaluations` list handler), and the
  canonical-verdict uniqueness constraint (including that `INVALID_OUTPUT`
  rows never block a legitimate retry).
- `tests/test_routes.py` — full HTTP-level pipeline tests via `TestClient`:
  a complete PASS→PASS→PASS→HIRE happy path including idempotent
  `/final-decision` replay; rejection short-circuiting (proves later-stage
  agents are never invoked once an evaluation is rejected, using an
  assertion-raising fake in place of the agent function); `AgentOutputError`
  handling (proves a malformed agent response yields HTTP 502 and a
  `decision="INVALID_OUTPUT"` row, never a business decision); 404/409/400
  guard behavior; PII-safety of list/detail/report responses.
- `tests/test_rate_limit.py` — the `InMemoryRateLimitMiddleware` in
  isolation, against a minimal Starlette app (no database, no agents, no
  crewai import — this file alone runs in ~2–3 seconds).
- `tests/test_health.py` — process-only `/healthz`, database-backed `/readyz`,
  and the `503` behavior before startup completion or when the database probe
  fails.
- `tests/test_job_worker.py` — durable claim/outcome behavior, retry and
  cancellation transitions, and cooperative stop-event shutdown that drains
  a currently claimed job before exiting.
- `tests/test_observability.py` — stable JSON execution-event fields and the
  guarantee that job payloads such as resumes and answers are not logged.
- `tests/test_hardening.py` — scoped legacy evaluations, recruiter-search
  projection, assignment boundaries, minimum-only matching, and zero-rate
  bias monitoring.
- `tests/test_invitations_and_interviews.py` — invitation acceptance, email
  matching, scheduled interview participants, candidate agenda, duplicate
  scheduling, and cancellation.
- `tests/test_hiring.py` — campaign close/archive/restore, posting edit/archive/
  restore, public job visibility, and preserving applications and interview
  history during lifecycle changes.
- `tests/test_durable_pipeline.py` — 202 responses, durable screening
  admission, worker advancement, and scoped status access.
- `tests/test_ai_interview.py` — profile-first application admission, automatic
  screening, exact-evidence and threshold gates, human review/override,
  candidate ownership, consent/version checks, idempotent answers, persisted
  technical/behavioral turns, report publication, and late-report guards for
  recruiter advancement, terminal rejection, withdrawal, and posting-edit
  isolation from an already submitted interview's pinned context.
- `frontend/tests/recruiter-lifecycle.spec.ts` — recruiter card editing,
  campaign close/archive/restore, posting-question editing, role archive/restore,
  and explicit republish workflows with mocked API responses.
- `tests/test_prep.py` — topic catalog, roadmap ownership, progress XP, and
  explicit unverified submission behavior.
- `tests/test_data_subject.py` — authenticated export, last-owner protection,
  and account anonymization.
- `tests/test_evaluation_harness.py` — versioned deterministic contract rules
  and replayable fixtures, including valid outputs that must be accepted. A
  harness that gives every output the same verdict fails.
- `tests/test_answer_evidence_gate.py` — grounded, invented and empty evidence
  quotes, and how unquoted non-answers affect a competency score.
- `tests/test_answer_eval.py`, `tests/test_run_answer_eval_script.py` — the
  assessor eval below: dataset integrity, graders, broken assessors that must
  be caught, version comparison, and the paid-call opt-in and budget.

### Disabling the rate limiter in tests

`conftest.py` sets `os.environ.setdefault("RATE_LIMIT_REQUESTS", "0")`
**before** any test imports `main.py`, because `main.py` reads that
variable once at import time to configure the middleware. Route/business
logic tests are not testing the rate limiter — that's `test_rate_limit.py`'s
job, using its own minimal app instance.

## Running the frontend type-check

```powershell
cd frontend
npm install   # first time only
npm run typecheck
```

No output means success (exit code 0). See [SETUP.md](SETUP.md) for why
`next build` itself is not a reliable check in a network-restricted
environment, and why a bare `npx tsc` should not be used here.

## Running the browser suite

```powershell
cd frontend
npx playwright test
```

The checked-in AI-interview browser tests stub backend responses. They cover
the candidate's text-only application/interview journey and recruiter report
surface; they do not call an LLM, use a microphone, or verify PostgreSQL.

## Live agent smoke test (manual, not automated)

To validate the actual agents against a real LLM end-to-end (not just the
orchestration logic), drive the real FastAPI app with `TestClient` but do
**not** monkeypatch `crew_runner`'s `run_*` functions, so real
`Crew.kickoff()` calls happen against whatever `agents.py`'s `LLM_MODEL`
currently points at (Gemini or the local proxy — see
[ARCHITECTURE.md](ARCHITECTURE.md)).

This was done manually during the 2026-09-27 engagement and is not a
checked-in, repeatable test, for two reasons: (1) it costs real LLM calls
(time and possibly money) on every run, and (2) the technical/behavioral
question *text* is regenerated fresh by the LLM every run based on the
resume/role/prior verdicts — a hardcoded answer string written for one
run's specific questions will not reliably match a different run's
questions, so a naive "assert PASS" test is flaky by construction unless
the answer is either (a) read back from the actual generated question text
before being submitted, or (b) written broadly enough to plausibly address
any likely question on the topic. Findings from that manual run:

- Full pipeline (screening → technical → behavioral → recommendation →
  committee) completed successfully end-to-end against a real LLM, reaching
  a `HIRE` decision with `overall_score: 8.2`, `confidence: 0.93`.
- `/final-decision` called twice returned an identical result (idempotent
  replay confirmed against a real run, not just the mocked test).
- The rejection path (round 1 PASS, round 2 FAIL) was also confirmed live:
  the technical agent correctly identified an incomplete answer and
  rejected it with a specific, legible reasoning string.
- A non-blocking, cosmetic issue was observed: CrewAI's console event-bus
  logger throws `'charmap' codec can't encode...` on Windows when agent
  output contains smart quotes/em-dashes, because the default Windows
  console codepage isn't UTF-8. This is caught internally by CrewAI and
  never affects the actual HTTP response — it's log noise, not a functional
  bug. Not yet fixed; a `PYTHONIOENCODING=utf-8` environment variable would
  likely resolve it if it becomes a real problem in production logs.

There is no scheduled/CI version of this test. Building one is exactly the
"protected nightly benchmark run" concept described in
`PRODUCTION_ROADMAP.md` section 5 ("Offline, pre-release, and online
loop") — not implemented; see [GAP_ANALYSIS.md](GAP_ANALYSIS.md) P3.

## What is explicitly not tested

Documented here so it isn't mistaken for an oversight during review:

- **AI interview concurrency/load testing** — report-vs-terminal and
  recruiter-stage guards are covered sequentially, but no test fires truly
  concurrent AI-interview submissions/withdrawals/report publication. The
  earlier PostgreSQL worker-claim test is not evidence for these races.
- **AI-feature PostgreSQL verification** — the full suite runs against SQLite.
  `backend/scripts/verify_postgres.py` passed before the AI interview tables
  and policies were added; it has not been rerun against the current schema.
  SQLite success is not proof of SQL parity, RLS, or concurrency.
- **Live AI interviewer provider** — no live LLM call was made for screening,
  answer assessment, or report generation in this validation. The manual
  smoke test above covers the older generic evaluation pipeline only.
- **Frontend unit/accessibility tests** — browser flows exist, but there is no
  Vitest/Jest component suite or automated axe/screen-reader/device coverage.
- **Accessibility testing** — a few concrete accessibility lint findings
  were fixed during this documentation pass (label/control association,
  non-interactive click handlers, array-index React keys — see
  [CHANGELOG.md](CHANGELOG.md)), but there is no automated accessibility
  test (e.g. axe-core) verifying this doesn't regress.
- **AI interview security beyond route tests** — candidate ownership,
  organization boundaries, and assigned-campaign reads have focused tests;
  there is no independent penetration test, recorded live prompt-injection
  result (three injection cases exist in the assessor eval), or
  feature-specific non-owner PostgreSQL RLS test yet (see
  [SECURITY.md](SECURITY.md)).
- **Distributed observability** — worker lifecycle JSON events are tested
  locally, but there is no OpenTelemetry trace, external observability
  destination, alert, or crash/restart integration test yet.
