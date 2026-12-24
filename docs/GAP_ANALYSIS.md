# Gap analysis: roadmap vs. actual implementation

This document is the literal "compare and contrast" deliverable: every
phase and task ID from `PRODUCTION_ROADMAP.md` (section 10, "Phased
implementation plan and task breakdown"), checked against the actual
current state of the code, with concrete evidence for each verdict.

**Status legend:** ✅ Done · 🟡 Partial · ⬜ Not started

## P0 — Establish a trustworthy baseline

| Task | Status | Evidence |
|---|---|---|
| T001 — Capture current API contract + synthetic successful/failing flows | ✅ Done | [API_REFERENCE.md](API_REFERENCE.md) documents every endpoint's request/response/status codes from source; `backend/tests/test_routes.py` exercises both successful (`TestHappyPath`) and failing (`TestRejectionShortCircuit`, `TestInvalidAgentOutputNeverBecomesADecision`, `TestGuardsAndErrorHandling`) flows as executable tests, not just prose. |
| T002 — Isolated regression tests for stale-state binding and malformed verdict cases | ✅ Done (for malformed verdicts) / **N/A for stale-state binding** | `backend/tests/test_crew_runner_parsing.py` directly regression-tests every malformed-verdict case from `CODEBASE_REVIEW.md` B03 (invalid JSON, out-of-range score, unknown enum, missing confidence). The "stale-state binding" bug (B01) required a process-global mutable dictionary to exist at all; that mechanism was removed entirely in the prior engineering pass (see [ARCHITECTURE.md](ARCHITECTURE.md#why-session-context-changed)), so the specific bug class is structurally impossible to reintroduce without reintroducing the removed mechanism — there is nothing left to regression-test directly. |
| T003 — Canonical test/lint commands, pinned runtime policy, reproducible deps, PR validation | 🟡 Partial | Added: `backend/pytest.ini`, `backend/requirements-dev.txt`, `frontend`'s `npm run typecheck` script, and `.github/workflows/ci.yml` (runs both on every push/PR). **Not done:** a real dependency lockfile for Python (`requirements.txt` uses version *ranges*, not pins — e.g. `fastapi>=0.115.0,<1.0.0` — so two installs on different days can resolve different exact versions); no `engines` field pinning Node version in `frontend/package.json`. |
| T004 — Reconcile product claims in README/page.tsx; remove sensitive/generated material from tracking | ✅ Done | Root `README.md` rewritten to describe actual current behavior (see below). `frontend/app/page.tsx` marketing copy corrected: removed the false "calibrated confidence" claim, removed the unverified "<2m processing time" stat, corrected the "Gemini + SQLite only" architecture FAQ answer. Three git-tracked, stale, real-looking resume-content verdict files under `backend/verdicts/round{1,2,3}.txt` were removed from tracking (see [CHANGELOG.md](CHANGELOG.md)). |

## P1 — Safety and multi-user correctness

| Task | Status | Evidence |
|---|---|---|
| T005 — Evaluation-scoped persistence replacing runtime dict/files | ✅ Done (prior pass) | `state.py` holds only constants; every route re-derives state from `database.py` keyed by `evaluation_id`. Verified live: `backend/tests/test_routes.py` runs the full pipeline through `TestClient` with no shared mutable state between tests. |
| T006 — Versioned schema migrations, stage attempts, canonical-result uniqueness, state versions | 🟡 Partial | Canonical-result uniqueness: ✅ done (`uq_verdicts_canonical` partial unique index, tested). Versioned schema migrations: ✅ initial ledger done — `backend/migrations.py` records ordered versions and migration 3 preserves legacy job rows while adding the `CANCELLED` state. Tenant/owner columns, per-question IDs, answer *versions*, stage-attempt records, and state versions: ⬜ not done — see [DATA_MODEL.md](DATA_MODEL.md). |
| T007 — Managed identity + object/tenant-level permissions | 🟡 Partial | In-house bearer identity, organizations/memberships, capability checks, tenant-scoped hiring repositories, persisted campaign assignments, invitation acceptance, and negative authorization tests now exist. Legacy evaluation access uses owner/org scope plus an opaque sandbox token; PostgreSQL RLS and full legacy/application authorization unification remain open. See [SECURITY.md](SECURITY.md). |
| T008 — Strict verdict schemas/enums; validate outputs; remove fallbacks | ✅ Done (prior pass) | `models.py` uses real `Enum` types for every decision field; `crew_runner._validate_verdict` raises `AgentOutputError` on any schema violation instead of falling back to a default. Regression-tested. |
| T009 — Idempotency + expected-stage/version guards; finalize as a command; GETs read-only | 🟡 Partial | Expected-round/canonical-result guards and idempotent replay are tested. `POST /final-decision` now exists while the legacy mutating GET remains for compatibility. Expected-version guards and complete read-only GET semantics remain open. |
| T010 — Centralized settings validation, remove raw internal errors, input size limits, abuse/spend limits, summary-only list data | 🟡 Partial | Raw internal errors: ✅ done (prior pass — global exception handler returns a generic message). Input size limits: ✅ done (prior pass — `StartRequest`/`AnswerRequest` have `max_length` bounds). Summary-only list projections: ✅ done (prior pass — `resume_text` excluded). **New in this pass:** basic startup config validation (`main.py`'s `_validate_startup_config`) and a basic in-memory per-IP rate limiter (`rate_limit.py`) — see [SECURITY.md](SECURITY.md) for their honest scope. **Still missing:** per-tenant/global LLM *spend* budgets (the rate limiter bounds request count, not cost), and a real centralized settings/validation layer (e.g. `pydantic-settings`, which is already an installed transitive dependency but not used for this purpose). |

## P2 — Durable execution and basic observability

| Task | Status | Evidence |
|---|---|---|
| T011 — Separate admission from execution; durable worker/job repository; atomic claims/leases | 🟡 Partial | Durable `/v1` command admission now covers screening, technical, behavioral, and finalization jobs; `job_worker.py` reuses the existing pipeline functions and returns persisted stage progress. Legacy routes remain synchronous for compatibility. Heartbeats, production worker deployment, and full frontend migration to `/v1` remain open. |
| T012 — Per-stage deadlines, typed transient errors, bounded backoff+jitter, tenant concurrency, cancellation, dead-letter | 🟡 Partial | `crew_runner.py` now labels stages, classifies provider/rate-limit/timeout failures, applies capped exponential jitter, and enforces a configurable stage deadline. `job_worker.py` applies bounded retry jitter, persists cancellation requests, releases cancelled claims, and dead-letters `AgentOutputError` failures. Tenant-aware scheduling, lease heartbeats, cooperative in-flight cancellation tokens, and manual dead-letter recovery are still open. |
| T013 — Persist attempt IDs, model/prompt/rubric versions, usage, errors, deployment provenance | 🟡 Partial | `agent_verdicts` rows now persist generated attempt IDs, model name, prompt/rubric labels, optional usage JSON, typed error classification, start/completion timestamps, and deployment provenance. Automatic provider usage extraction/cost accounting and a normalized stage-attempt history remain open. |
| T014 — Instrument request→queue→worker→model→validator→DB spans; connect an observability destination | 🟡 Partial | `observability.py` configures single-line JSON logs and durable worker events include safe job/evaluation/trace IDs, stage, attempt, status, duration, cancellation, and typed error metadata. Payload contents are excluded. Distributed spans, request/model/validator/DB coverage, automatic usage/cost fields, and an external observability platform remain open. |
| T015 — Liveness/readiness, graceful worker shutdown, alerts+runbooks, crash/restart recovery proof | 🟡 Partial | `/healthz` is process-only; `/readyz` requires completed startup and a successful `SELECT 1` probe. `job_worker.py` translates SIGINT/SIGTERM into cooperative shutdown and drains the current claimed job, with focused regression coverage. Operational alerts, runbooks, and model-stub crash/restart evidence remain open. |

**P2 assessment:** partially implemented. Durable finalization and core retry
controls now exist, but the first three rounds still run in HTTP requests and
the worker lacks heartbeats, tenant concurrency controls, distributed tracing,
alerts/runbooks, and crash/restart evidence. The phase is not production-certified.

## P3 — Evidence, rubrics and evaluation harness

| Task | Status | Evidence |
|---|---|---|
| T016 — Versioned, anchored role rubric; replace vague scoring | 🟡 Partial | The prep suite has a versioned curated topic/problem catalog, but the hiring-agent role rubric and forbidden-inference policy remain open; `state.AVAILABLE_ROLES` and existing prompts are unchanged. |
| T017 — Evidence-span/reference validation; deterministic aggregation rule | 🟡 Partial | The overall-score double-counting bug (roadmap's Q04) is fixed (aggregation now explicitly excludes round 4's own score — see [SECURITY.md](SECURITY.md) Q04 row). Evidence-span/citation validation (verifying a claimed quote actually appears in the source answer) does not exist. |
| T018 — Provider-neutral evaluation adapter + TypeScript deterministic grader/runner package | 🟡 Partial | `backend/app/evaluation/harness.py` provides versioned contract checks with fixtures in both directions. `backend/scripts/run_answer_eval.py` is a budget-capped CLI for the interview assessor. A provider-neutral TypeScript runner remains open. |
| T019 — Curate/version first benchmark cases; multi-reviewer labeling; dev/validation/holdout splits | 🟡 Partial | `backend/evals/starter_cases.json` holds contract fixtures. `backend/evals/answer_cases.json` holds 25 synthetic answers with score bands, split by question family. The bands are model-drafted; human labels and measured reviewer agreement remain open. |
| T020 — Validate semantic judges against adjudicated labels; baseline/no-committee comparison | ⬜ Not started | No judge-validation or baseline-comparison experiment exists. |
| T021 — Protected live-provider release-gate runs alongside deterministic PR tests | 🟡 Partial | An opt-in live run with a release gate and baseline comparison exists for the interview assessor, but no live run has been recorded and nothing schedules one. CI (`ci.yml`, added this pass) runs only the free, mocked-agent test suite — intentionally, so it needs no API key/secret and can't rack up LLM spend on every PR. A separate, budget-capped, secret-gated live-provider workflow does not exist. |

**P3 assessment:** partially started. This is explicitly called out in
`PRODUCTION_ROADMAP.md` itself as "the primary differentiator" and the
single largest, most valuable remaining body of work — and also the one
most dependent on product decisions (which rubric, which judge model, how
many cases, who labels them) that cannot be made unilaterally by an
automated pass over the code.

### Prep suite implementation update — 2026-09-30

The prep suite has moved beyond the earlier text-first foundation described in
this document. It now has database-owned problem metadata, visible/hidden test
cases, language harnesses, Judge0 execution for local development, persisted
code submissions, solved-progress aggregation, learner goals, LLM-assisted
roadmaps with deterministic fallback, generated-problem persistence, a shared
Problem Set/Insights/Roadmap UI, and browser recovery coverage. Private
sandbox deployment remains intentionally parked. The reviewed benchmark and
quality evidence below still apply to the hiring-agent evaluation system and
have not been replaced by the prep catalog.

## P4 — Candidate recovery and human review

| Task | Status | Evidence |
|---|---|---|
| T022 — Server-owned flow, evaluation-scoped URLs, typed contracts, draft recovery | 🟡 Partial | `evaluation_id` is now passed explicitly on every mutating request (prior pass fixed the frontend to do this via `sessionStorage`-held IDs) instead of relying on a shared session. **Still missing:** the ID lives in `sessionStorage`, not the URL (so a shared link or a page reload after closing the tab loses it — `sessionStorage` survives reload but not a closed tab); there is no server-side draft-recovery mechanism if the browser state is lost mid-round; API response types are still `any` in places (e.g. `verdict: any` in `result/page.tsx`), not generated/shared typed contracts. |
| T023 — Queued/running/retry/review states; accessible forms; no unintended answer carryover | 🟡 Partial | Three concrete accessibility fixes were made this pass (form label/control association via `htmlFor`/`fieldset`+`legend`, a non-interactive `div` with a click handler converted to a `<button>`, non-stable React list keys replaced) in `interview/page.tsx`, `round/[id]/page.tsx`, and `result/page.tsx` — see [CHANGELOG.md](CHANGELOG.md). No loading state exists beyond a simple `loading` boolean disabling the form; there's no distinct "queued"/"retry"/"under review" UI state (there's nothing to be "queued" behind, since P2's durable queue doesn't exist). No test proves answers don't carry over between rounds/questions. |
| T024 — Dashboard detail → evidence review with approve/correct/escalate + attributed history | 🟡 Partial | `/review/evaluations/{id}` and the reviewer page now support approve/correct/escalate actions with immutable attributed history and rubric version metadata. The legacy dashboard still needs a deeper evidence-span editor and controlled report export. |
| T025 — Server-side search/filter/pagination on the dashboard list | 🟡 Partial | The API (`GET /evaluations`) already supports `status`/`limit`/`offset` server-side (prior pass). Whether the dashboard *UI* actually exposes and uses all of these (vs. client-side filtering of one fetched page) was not re-verified in this pass — flagged here rather than asserted either way. |
| T026 — Consent/privacy/accommodation flows; a11y checks; remove unused assets | 🟡 Partial | Concrete a11y lint fixes made (see T023). Consent/privacy/accommodation UI flows: ⬜ not started. Unused-asset review (`useFullscreen.ts`/`FullscreenWarning.tsx`, flagged by `CODEBASE_REVIEW.md` as apparently unused, and redundant Google Fonts loading via both CSS and `next/font`): not re-verified or removed in this pass — see "Deferred" below. |

## P5 — Reliability workbench and closed-loop learning

| Task | Status |
|---|---|
| T027 — Run/experiment comparison UI | ⬜ Not started |
| T028 — Failure signatures, dedup, risk-based sampling | ⬜ Not started |
| T029 — Trace-to-regression drafting with sanitization/approval/versioning | ⬜ Not started |
| T030 — Measured triage yield + BFSI synthetic case study | ⬜ Not started |

No part of P5 has been started. It depends on P2 (traces) and P3 (datasets)
existing first, per the roadmap's own stated dependency.

## P6 — Deployment hardening and controlled pilot

| Task | Status | Evidence |
|---|---|---|
| T031 — Reproducible builds, one IaC/deployment definition, isolated envs, managed secrets | 🟡 Partial | CI remains test/type-check only, but `backend/Dockerfile`, `.dockerignore`, and a health-checked Postgres/backend `docker-compose.yml` now provide a reproducible local build. Cloud deployment, managed secrets, and isolated hosted environments remain open. |
| T032 — Real-Postgres contract/concurrency tests, scans, load/fault tests, migration rehearsal | 🟡 Partial | `backend/scripts/verify_postgres.py` now initializes the schema, proves 22 RLS policies isolate two tenants, and races two workers to prove one atomic job claim; CI runs it against PostgreSQL 17. Real-Postgres load/fault testing, dependency/secret scanning, and rollback rehearsal remain open. |
| T033 — Retention/deletion, audit integrity, backup restore verification | 🟡 Partial | Authenticated export and account anonymization now exist, with last-owner protection and audit events. Retention scheduling, object/telemetry deletion, backup restore, and external audit anchoring remain open. |
| T034 — Consented pilot; track reliability/cost/quality; publish limitations | ⬜ Not started | No pilot has been run; this documentation set itself is the closest artifact to "published limitations" that exists (see [SECURITY.md](SECURITY.md)). |

## P7 — Optional voice extension

| Task | Status |
|---|---|
| T035 — Consented voice input/transcript confirmation + text fallback | ⬜ Not started |
| T036 — Speech-specific datasets/traces/tests, separate speech-vs-reasoning error reporting | ⬜ Not started |

No voice capability exists in this codebase (`useFullscreen.ts` and
`FullscreenWarning.tsx` exist but are not wired into any active page — see
`CODEBASE_REVIEW.md`'s frontend findings; this was not independently
re-verified or acted on in this pass).

## What this pass added that is *not* on the original roadmap's task list

For completeness — these were judged to be concrete, safely implementable,
high-value gaps surfaced by comparing the roadmap's *intent* (P0/T003's
"canonical test commands," P1/T010's "abuse controls") against the actual
repository, even though they don't map to a single named task ID:

- A real, executable, 38-test backend regression suite (`backend/tests/`) —
  zero automated tests existed before this pass.
- A CI workflow (`.github/workflows/ci.yml`) — none existed before.
- A basic in-memory rate limiter (`backend/app/shared/rate_limit.py`) and startup
  config validation (`main.py`).
- Removal of three git-tracked, sensitive-looking generated files.
- Several concrete, low-risk accessibility and marketing-copy-accuracy
  fixes in the frontend.
- This documentation set itself.

## What was deliberately not attempted, and why

Everything marked ⬜ above that requires one or more of the following was
deliberately left undone rather than partially/superficially implemented:

1. **An external product or infrastructure decision** this engagement is
   not positioned to make unilaterally (which identity provider, which
   observability vendor, which queue technology, which rubric, how many
   benchmark cases, what pilot population).
2. **Credentials or infrastructure this environment does not have**
   (a managed Postgres instance for concurrency testing, a cloud account
   for deployment, a real observability backend, additional LLM budget for
   a benchmark suite).
3. **A scope large enough that a superficial implementation would create
   false confidence** — e.g., a "fake" evaluation harness with no real
   benchmark cases would be worse than clearly documenting that none
   exists, because it would look done without being done. Per this
   project's own explicit instruction, integrity of the documentation
   matters more than the appearance of completeness.

Anyone picking this project back up should treat P2 and P3 as the highest
per-hour-of-effort payoff next steps: P2 (durable execution) removes the
single largest correctness/reliability gap, and P3 (evaluation harness) is
the differentiator `PRODUCTION_ROADMAP.md` itself identifies as the
strongest positioning — but both require the product decisions listed
above to be made first.
