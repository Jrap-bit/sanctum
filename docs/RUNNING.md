# Running Sanctum locally

Verified against the repository on 5 November 2026. This guide runs the current local development stack. It does not implement the unfinished workflows listed in [the backend backlog](BACKEND_REMAINING.md).

Choose one mode:

| Mode | Use it for | What runs |
| --- | --- | --- |
| Real backend | Persistent accounts, patient records, notes, uploads and extraction | PostgreSQL, FastAPI, Next.js; OCR worker for extraction |
| Synthetic frontend demo | Reviewing all frontend screens without a database | Next.js only; in-memory simulated API |

## Prerequisites

- Node.js **20.9 or newer**, matching the installed Next.js package's engine requirement, and npm.
- Python 3, pip and `venv`. The backend does not yet pin a Python runtime or provide a dependency lockfile; installation must satisfy `backend/requirements.txt`.
- Docker with the Compose plugin, with the Docker engine running.
- For image/scanned-page OCR: local Tesseract with English (`eng`) data. It is not a Python package in `requirements.txt`.

Check the tools:

```sh
node --version
npm --version
python3 --version
docker compose version
```

On macOS, install Tesseract if needed:

```sh
brew install tesseract
tesseract --list-langs
```

The language list must contain `eng`. On Debian/Ubuntu, the corresponding system packages are `tesseract-ocr` and `tesseract-ocr-eng`. Use Linux/WSL for the worker on Windows; its process cleanup currently targets macOS/Linux.

## First-time backend setup

Start in the repository root. These commands preserve an existing `.env`:

```sh
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
test -f .env || cp .env.example .env
docker compose -f compose.yaml up -d db
docker compose -f compose.yaml exec db pg_isready -U sanctum -d sanctum
```

Wait for `accepting connections` before continuing. If PostgreSQL is still starting, repeat the readiness command.

Still inside `backend/`, apply the schema and initialize local encryption:

```sh
alembic upgrade head
python -m app.crypto
```

The current migration head is `0006_extraction`. The key initializer creates `backend/secrets/clinical.key` only when missing and validates an existing key without replacing it. Retain this key alongside the database's recovery material: database records and original documents cannot be decrypted without it.

Create the first accounts, once per username:

```sh
python -m app.manage create-user --username admin --name "Clinic Administrator" --role admin
python -m app.manage create-user --username clinician --name "Clinic Practitioner" --role clinician
```

Each command prompts for a password twice, **12–128 characters**. Terminal password input is intentionally invisible. There are no default real-backend credentials. A duplicate username is rejected; use `reset-password` rather than recreating it.

An administrator manages accounts and basic patient identity. A clinician can create a patient assigned to themselves and document care. Creating an oversight account alone does not grant access to existing patients; handover and grant management remain unfinished.

## Start the application

Keep three terminals open for the full notes-plus-extraction workflow. Open each at the repository root. PostgreSQL continues running in Docker after setup.

### Terminal 1 — FastAPI

```sh
cd backend
source .venv/bin/activate
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app
```

### Terminal 2 — frontend

For its first run, install the locked frontend dependencies and create its local configuration:

```sh
cd frontend
npm ci
test -f .env.local || cp .env.example .env.local
npm run dev
```

`frontend/.env.local` should point to the backend:

```dotenv
BACKEND_URL=http://127.0.0.1:8000
```

For real-backend mode, `NEXT_PUBLIC_DEMO_MODE` must be absent from the shell and `.env.local`. If it was exported earlier, run `unset NEXT_PUBLIC_DEMO_MODE`, then restart Next.js. Do not use `npm run dev:demo` for this mode.

### Terminal 3 — extraction worker

```sh
cd backend
source .venv/bin/activate
python -m app.worker
```

The worker uses the same PostgreSQL database and key as FastAPI. There is no Redis requirement. Run it when testing extraction; login and manual notes do not require it. An interrupted queued job remains in PostgreSQL. A running job can be reclaimed after its lease expires.

### Addresses and configuration

| Service | Address / port | Purpose |
| --- | --- | --- |
| Frontend | `http://localhost:3000/login` | Main application |
| FastAPI docs | `http://localhost:8000/docs` | Interactive API documentation |
| API health | `http://localhost:8000/api/v1/health` | Application liveness: `{"status":"ok"}` |
| PostgreSQL | `localhost:5433` | Host connection to container port 5432 |
| OCR worker | No HTTP port | Polls PostgreSQL for extraction jobs |

Browser requests go to Next.js `/api/v1/*`, which proxies them to FastAPI. Use `localhost` consistently in browser URLs; cookies are tied to the hostname. `BACKEND_URL` can still use `127.0.0.1` for the server-side connection.

The backend example configuration sets `DATABASE_URL`, `ALLOWED_ORIGIN`, `ALLOWED_ORIGINS`, `COOKIE_SECURE`, `SESSION_HOURS`, `CLINIC_TIMEZONE`, `ACTIVATION_TOKEN_HOURS`, `RESET_TOKEN_MINUTES`, `TESSERACT_COMMAND` and `OCR_LANGUAGE`. The defaults match ports 3000/8000/5433 above. Changing the frontend port/origin also requires updating the allowed backend origins and restarting FastAPI. `COOKIE_SECURE=false` is for local HTTP; HTTPS deployment needs secure cookies and explicit trusted origins.

Use `backend/compose.yaml` and `backend/.env.example`. The similarly named files at the repository root are empty placeholders, not the application configuration. Currently, encrypted document originals are stored in PostgreSQL; the root `storage/` directories are not the active document store.

## Check that the real stack works

1. Open the frontend and sign in using the clinician account and password you created.
2. Add a synthetic patient. It is assigned to that clinician.
3. Open **Sessions**, create a draft, write a note, and save it. Refresh and confirm persistence.
4. Finalize the note and check its timeline entry. Amend it with a reason to test version history.
5. Upload a small synthetic PDF, JPEG or PNG in **Documents**. Download the original to check storage.
6. Select **Start extraction**. With the worker running, the job should complete; **View extracted text** displays unreviewed page text.
7. Sign in as the administrator to inspect **People** and issue one-use account links. No email is sent automatically; share a returned link privately with the intended person.

Current upload limits are **25 MiB per file**, **500 PDF pages**, and **20 megapixels per image**. Extraction is implemented; page correction, reviewed historical-session import, AI summaries, indicators and report export are not yet implemented by the backend. Printed-text OCR checks do not establish handwriting accuracy.

Optional read-only liveness checks from another terminal:

```sh
curl --fail http://localhost:8000/api/v1/health
curl --fail http://localhost:3000/api/v1/health
```

Both should return `{"status":"ok"}` in normal mode. This health response does not check database connectivity, worker availability or model readiness; the patient/save/extraction walkthrough checks more of the stack.

## Subsequent starts and updates

On later runs, start PostgreSQL and the three processes above. Account creation, virtual-environment creation and key initialization are not daily setup steps.

After pulling changes, stop the relevant API/worker/frontend processes. If dependencies or migrations changed:

```sh
cd backend
source .venv/bin/activate
python -m pip install -r requirements.txt
alembic upgrade head
```

In a separate terminal, from the repository root:

```sh
cd frontend
npm ci
```

Restart the API, frontend and worker afterward. Migrations update the existing schema; they are not a database reset.

To stop: press **Control+C** in each application terminal. From the repository root, stop PostgreSQL while retaining its named volume:

```sh
docker compose -f backend/compose.yaml stop db
```

## Frontend-only synthetic demo

From the repository root:

```sh
cd frontend
npm ci
npm run dev:demo
```

Open `http://localhost:3000/login`. The synthetic usernames are `clinician`, `admin` and `oversight`, all with password `demo123`. These credentials belong only to the demo. The demo banner identifies this mode; state resets when its server process restarts. It does not test PostgreSQL, the real authorization service, OCR quality, local model inference or recovery.

Stop an existing Next.js process on port 3000 before switching modes.

## Checks for developers

Backend, from `backend/` with its environment activated and dependencies installed:

```sh
python -m pytest -q
alembic check
```

The default tests use isolated SQLite databases and temporary keys. Real OCR tests also need Tesseract and English data. `alembic check` separately requires the configured PostgreSQL database to be running and migrated; SQLite tests do not establish PostgreSQL trigger/locking behavior.

Frontend, from `frontend/`:

```sh
npm test
npm run typecheck
npm run build
```

## Troubleshooting

| Symptom | Check / recovery |
| --- | --- |
| Database connection refused | Start Docker and `backend/compose.yaml`; confirm `pg_isready`; check host port 5433 in `DATABASE_URL`. |
| `uvicorn`, `alembic` or a Python module cannot be found | Activate `backend/.venv` in that terminal and install `backend/requirements.txt`. |
| Table/column missing | Stop API/worker, activate the environment, run `alembic upgrade head`, restart. |
| Login fails | Use an account created locally, not demo credentials. Ensure it is active and its activation/reset is complete. |
| Login attempts temporarily blocked | Wait for the current fixed 15-minute throttle window to end before retrying. |
| `UNTRUSTED_ORIGIN` / configured-address error | Open the configured frontend origin; match its host/port in `ALLOWED_ORIGINS`. Swagger/curl writes also need an allowed `Origin`. |
| Frontend cannot reach backend | Check FastAPI port 8000, `BACKEND_URL`, and normal versus demo mode. Restart Next.js after changing environment variables. |
| Protected storage unavailable / decryption fails | Check the original local encryption key and its permissions. Do not replace an existing key to fix this error. |
| Extraction stays queued | Start the worker using the same environment/database. Check its terminal; an interrupted running job may wait for its 180-second lease. |
| OCR unavailable | Check `tesseract --list-langs`, `TESSERACT_COMMAND` and `OCR_LANGUAGE`; restart the worker, then retry the failed extraction. |
| Feature unavailable / 404 on a later workflow | Consult [backend work remaining](BACKEND_REMAINING.md); a visible screen does not mean its server endpoint exists yet. |
