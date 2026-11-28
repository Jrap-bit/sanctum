# Backend status and work remaining

Reviewed 5 November 2026 against `backend/app`, migrations through `0006_extraction`, backend tests and the frontend contracts. Baseline commit: `bfe18d2`. This is a repository implementation plan, not a claim of completed end-to-end acceptance. See [the run guide](RUNNING.md) to start the existing stack.

## Implemented foundation

| Area | What exists now | Important boundary |
| --- | --- | --- |
| Authentication | PostgreSQL accounts, Argon2id passwords, cookie login/me/logout, session rotation, absolute expiry, persisted login throttles, Origin checks and safe errors | No external SSO; no server-enforced inactivity expiry yet. |
| Staff administration | List/create/deactivate/reactivate, one-use activation/reset links, token expiry/replay checks, session invalidation | Links are returned once; no automatic email. |
| Patients | Scoped lists/detail, encrypted profile updates, initial assignment, archive/reactivate, follow-ups and timeline events | General reassignment/grant workflows are missing; no patient deletion. |
| Notes | Encrypted drafts, author-controlled save/finalize, expected-version conflicts, immutable finalized notes, attributed amendment chains | PostgreSQL has its own immutability trigger; default SQLite tests do not verify that trigger. |
| Document originals | Patient-scoped encrypted PDF/JPEG/PNG upload, validation, duplicate rejection, list/download and upload timeline event | Originals are encrypted in PostgreSQL. No justified duplicate override or withdrawal endpoint. |
| Extraction | Separate local worker, persisted queue/leases, per-page encrypted output, progress, cancellation/retry and scope rechecks | Embedded PDF text and Tesseract OCR produce **unreviewed drafts**. No confirmed historical import yet. |
| Operations foundation | Liveness `/health`, processing-job listing and transactional audit records for implemented operations | Audit search, detailed readiness, backup/restore and production key management are unfinished. |

## Recommended implementation order

Finish a complete reviewed-import journey first. Build access and audit foundations alongside it. Then add versioned source selection/jobs, reviewed AI, deterministic indicators and reports. Recovery and deployment acceptance should run as a parallel engineering track rather than being left until after a real installation is in use.

```text
Existing notes + encrypted originals + extraction
  → page correction and confirmed historical sessions
  → versioned eligible sources + durable generation jobs
  → AI draft review and independent fact review
  → bounded rules and indicator evaluation
  → report manifest and protected PDF export

Parallel: assignments/grants + audit + readiness + recovery + integration tests
```

### 1. Finish document review and historical import — next vertical slice

Existing `GET .../documents/{documentId}/pages` reconstructs `correctedText` from raw output, always returns `reviewState="unreviewed"` and version 1, and does not persist reviewer corrections. The missing work is more than an OCR-model change.

Implement:

- Protected single-page original comparison, `GET /patients/{patientId}/documents/{documentId}/pages/{pageNumber}/original`.
- Versioned correction/review persistence, `PATCH .../pages/{pageNumber}`, including corrected text, unreadable and included/excluded state.
- Atomic `POST .../documents/{documentId}/confirm` to validate reviewed page versions and group pages into one or more historical sessions.
- Known/approximate/unknown clinical dates, original source attribution, reviewer identity and exact document/page/version provenance. Unknown event dates must stay unknown.
- Current document version checks, safe retries and duplicate-confirm prevention. Return 409 for stale corrections while the frontend retains local work.
- Withdrawal with a reason and impact on dependent sources. Agree on a justified duplicate-override contract if retaining that SRS requirement; current duplicate handling only rejects with 409.
- Appropriate `allowedActions`, timeline entries and exclusion of all unreviewed or withdrawn sources from generation.

**Exit check:** upload a two-page synthetic document → extract → correct and save each page → group into two historical sessions, including an unknown date → confirm → reopen the stored history and its exact original pages. Fail stale, cross-patient, revoked and repeated-confirm requests safely.

### 2. Complete patient assignments and scoped clinical grants

The `patient_access` table and initial assignment already exist. Add the missing administrative workflow without making an administrator a clinical reader by default:

| Proposed contract consumed by the UI | Behavior still needed |
| --- | --- |
| `GET /admin/assignments` | Current primary/additional care assignments and versions |
| `POST /admin/assignments/handover` | Transactional reassignment, active recipient checks, reason, outgoing-access policy and expected-version conflict handling |
| `GET/POST /access/grants` | Patient-scoped access requests and their attributed state/history |
| `POST /access/grants/{grantId}/review` | Designated approval/denial; prevent self-elevation and own-request approval |

Persist separate assignment/grant histories and recheck effective scope on reads, writes, original downloads and job result publication. Account capability presets alone do not grant patient access. Preserve historical note authorship after transfer.

**Exit check:** two clinicians, one administrator and a scoped approver can exercise handover/grant flows; revocation blocks the outgoing user and any pending job from publishing protected results.

### 3. Add the local AI job and reviewed-source foundation

The extraction worker is implemented; the generic AI job API is not. Extend or share the PostgreSQL job infrastructure deliberately, with job kind, immutable input manifest, attempt lineage, bounded retries, cancellation, resource limits and recovery after interrupted work. A Redis dependency is not required by the existing architecture.

Proposed UI contracts:

- `GET /patients/{patientId}/summaries/eligible-sources`
- `POST /patients/{patientId}/summaries`
- `GET /jobs/{jobId}`; `POST /jobs/{jobId}/cancel` and `/retry`
- `GET /patients/{patientId}/summaries/{summaryId}`

Freeze exact finalized note / confirmed import versions before generation. Enforce source/word limits and patient scope, distinguish single-session summaries from longitudinal briefings, and detect source changes before publishing. Store output, original generation, model identity, coverage and exact evidence references. Keep inference local as required by the project; model failure must leave manual records usable. Do not follow instructions contained in imported documents.

**Exit check:** a local job generates a draft only from permitted reviewed sources; unsupported output, excessive input, cancellation, server restart, source edits and revoked access fail or become stale predictably.

### 4. Implement independent summary and fact review

Add `POST .../summaries/{summaryId}/review` and `POST .../summaries/{summaryId}/facts/{factId}/review`.

Persist accept/edit-and-accept/reject actions separately from confirm/correct/reject fact actions. Keep generated originals and review history. Validate subject, assertion, temporality and evidence; accepting prose must not confirm facts. Pending, rejected and stale data stay out of current evaluation/report inputs.

Create a shared freshness/invalidation mechanism: source amendment, corrected import, withdrawal and relevant review changes must mark dependent artifacts stale while preserving their prior history.

**Exit check:** summary acceptance and fact confirmation remain independent, evidence links resolve exact versions, and an amended source makes dependent current output stale.

### 5. Implement bounded rules and documentation indicators

Add:

- `GET /oversight/rules`; `POST /oversight/rules/{ruleId}/publish`.
- `GET /patients/{patientId}/indicators`; `POST .../indicators/evaluate` and `POST .../indicators/{resultId}/review`.

Implement the five rules from [the implementation guide](Sanctum_Frontend_Implementation_Guide.md): repeated documented concern, comparable reported-scale increase, overdue follow-up, documented medication change and missing documentation. Publish immutable rule versions with author/reason, bounded parameters and truth-table checks. Evaluate confirmed, current patient data; store actual conditions, source versions and explanations.

Keep **Matched / Not matched / Not evaluable**, enabled/disabled, review status and freshness distinct. An unknown value is not a negative finding; a task with no due date is not overdue. Indicators describe documentation and are not diagnoses.

**Exit check:** deterministic rule-table fixtures cover true/false/unknown, bounds and clinic-date boundaries; previous results retain their original rule versions and acknowledgement never changes computed truth.

### 6. Build report previews and protected PDF export

Implement `GET /patients/{patientId}/reports/eligible-sources`, `POST .../reports/preview` and `GET .../reports/{manifestId}/export`.

Build the preview manifest on the server with exact included versions, exclusions/reasons, coverage, author and time. Exclude unreviewed, pending, rejected, withdrawn and stale artifacts according to the agreed contract. Before PDF export, recheck patient scope, manifest versions and review states. A changed source must require refresh; the exported PDF must match the reviewed manifest. Audit export without recording clinical text in the audit event.

**Exit check:** preview and downloaded PDF agree; source changes or revocation between preview and export block or invalidate export.

### 7. Finish audit, readiness and operational recovery

- **Audit UI:** `GET /audit` with bounded date range, actor/action filters, paging and role/scope-appropriate records. Existing `AuditEvent` storage does not make this endpoint implemented. Add consistent denied/failed-event coverage without secrets or clinical text.
- **Readiness:** keep liveness separate from database/storage readiness and OCR worker/model availability. The current `/health` returns only `{ "status": "ok" }`; it cannot prove these dependencies are ready. Add a worker heartbeat and safe status details at the appropriate authorization level.
- **Backup/restore:** implement the frontend's backup listing/request and restore validation/confirmation contracts, manifests, integrity/version/key checks, maintenance mode, audited confirmation and session invalidation. Test actual recovery of the database, encrypted originals and required keys together.
- **Permanent deletion:** the frontend's restricted action has no real backend handler. Agree on combined administrative/scoped authority, reauthentication, reason, job cancellation, dependent-record cleanup, failure/retry behavior and a deletion registry preventing restoration of removed patients.
- **Key management:** replace the development plaintext key file with the approved wrapped-key/OS-keychain design, key versioning/rotation and tested recovery. Existing encrypted data must remain decryptable through a supported migration.

**Exit check:** an isolated recovery drill restores usable encrypted records; wrong keys/corrupt packages are refused; prior sessions and deliberately deleted records do not reappear.

### 8. Close remaining hardening and acceptance gaps

- Implement the specified **15-minute inactivity expiry** in addition to the existing configurable absolute expiry (8-hour default). Decide what counts as user activity so automatic polling does not defeat inactivity expiry. `LoginSession` currently has no last-activity timestamp.
- Exercise migrations, finalized-note triggers, row/version races and multiple worker claims on actual PostgreSQL. The current SQLite suite covers useful service behavior, not PostgreSQL-specific locking/trigger guarantees.
- Add real frontend → FastAPI → PostgreSQL tests for account lifecycle, scoped records, conflicts, imports, jobs and revocation. Demo responses are not this evidence.
- Test document/worker memory limits, concurrency, disk/database failure and load. Pin the Python runtime/dependencies and add reproducible CI checks.
- Validate OCR on the intended handwriting/scan dataset with explicit acceptance criteria and human review. Current printed-text extraction tests do not establish clinical handwriting accuracy.
- Add bounded pagination and a deliberate searchable/encrypted-data design as the dataset grows. Confirm remaining details such as clinic timezone boundaries and context-preserving source passage links against the SRS.

## What does not need to be rebuilt

Keep and extend the existing account service, scoped patient access checks, versioned note lifecycle, encrypted originals and durable extraction worker. OAuth/OIDC is not a prerequisite for the current local account workflow; external identity integration would be a separate scoped requirement. Keep FastAPI authoritative for every protected operation even where the UI hides unavailable actions.

## Source and verification limits

This inventory is grounded in registered routers in `backend/app/main.py`, their route modules, `models.py`, migrations, worker code, tests, frontend request paths and the existing implementation guide. Endpoint names for unfinished features remain proposed contracts to finalize before implementation. Backend Python dependencies are not installed in the current execution environment, so this documentation pass did not rerun the backend test suite, migrate a live database or execute a complete real-stack walkthrough. See the run guide for those commands.
