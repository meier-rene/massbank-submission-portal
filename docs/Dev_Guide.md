# MassBank Submission Portal — Developer Guide

Author: Anjana Elapavalore | University of Luxembourg, LCSB | June 2026*


## 1. Getting the project running locally

This section covers installation setup. The commands below work the same way on Linux, macOS, and Windows unless a step explicitly says otherwise.

### 1.1 Requirements

- Python 3.14 and uv
- SQLite (included with Python; no separate installation required)
- Java 25 (JDK) — required only for the MassBank validator v1.4 and SPLASH generator, both of which are Java tools wrapped by this application
- Git
- VS Code, or any editor you're comfortable with

### 1.2 Setting up the project folder

Run uv sync to create `.venv` and install the exact versions recorded in `uv.lock`:

```bash
uv sync
```

Run project commands through `uv run`, which uses the project environment without
requiring manual activation:

```bash
uv run alembic upgrade head
uv run uvicorn app.main:application --reload
```

### 1.3 Managing dependencies

Declare direct dependencies in `pyproject.toml` and commit the generated `uv.lock`.
After changing dependencies, run `uv lock` and `uv sync` so the lock and local
environment stay in sync. `requirements.txt` is a generated compatibility export,
not the source of truth; regenerate it with:

```bash
uv export --locked --no-hashes --format requirements-txt --output-file requirements.txt
```

### 1.4 Folder layout

The project is organised by responsibility rather than by file type. Each subfolder under `app/` owns one concern: routes handle HTTP requests, `massbank` handles record generation and validation, `github_tools` handles everything related to forking and pull requests, and so on.

```
massbank-submission-portal/
├── app/
│   ├── routes/          → HTTP endpoints (auth, submission)
│   ├── db/              → SQLAlchemy models and session handling
│   ├── massbank/        → record generation, validation, SPLASH, PubChem
│   ├── github_tools/    → forking, cloning, committing, pull requests
│   ├── parsers/         → CSV parsing utilities
│   ├── templates/       → Jinja2 HTML pages
│   ├── static/          → CSS and JS
│   ├── config.py        → environment-driven configuration
│   └── main.py          → FastAPI app entry point
├── alembic/             → database migrations
├── runtime/             → generated at startup, never committed
│   ├── uploads/         → user-uploaded CSV/MSP files
│   ├── repos/           → cloned GitHub forks
│   ├── tools/           → MassBank Validator JAR + SPLASH helper
│   └── logs/
├── data/                → reference/seed data
├── docs/                → this guide
├── .env.example
├── .gitignore
├── .python-version
├── alembic.ini
├── pyproject.toml
├── requirements.txt    → generated compatibility export
└── uv.lock
```

> **Note:** The `runtime/` directory is intentionally excluded from version control. It holds persistent application state created at runtime — the SQLite database, uploaded files, cloned repositories and logs. Preserve and back it up for deployments.

---

## 2. The database layer

The portal uses SQLite through SQLAlchemy. No database server, account or manual database creation is needed. By default, the database is the file `runtime/portal.sqlite3`.

### 2.1 Database location and setup

`RUNTIME_DIR` defaults to `runtime`; the application creates this directory if needed. To choose another location, set `RUNTIME_DIR` or provide a SQLite URL in `DATABASE_URL`, for example:

```env
RUNTIME_DIR=runtime
# Optional; the default is sqlite:///runtime/portal.sqlite3
DATABASE_URL=sqlite:////srv/portal/portal.sqlite3
```

Run the schema migrations with:

```bash
uv run alembic upgrade head
```

The container entrypoint applies migrations at startup. Schema history is kept in Alembic revisions; a new installation starts with an empty SQLite database. This project does not migrate data from an existing PostgreSQL instance.

### 2.2 Schema

The schema lives in `app/db/models.py` as SQLAlchemy ORM classes. The core tables are:

| Table | What it tracks |
|---|---|
| `submissions` | One row per upload session — metadata, instrument settings, current status, and progress |
| `uploaded_files` | The CSV and optional MSP file attached to a submission |
| `generated_records` | One row per MassBank `.txt` record generated, with its own validation result |
| `pubchem_cache` | Compound data (formula, exact mass, synonyms) keyed by InChIKey, so repeated lookups don't hit the PubChem API |
| `contributor_cache` | A cached snapshot of the contributor folder list from the MassBank-data GitHub repo, refreshed every 24 hours |

The `status` field on `Submission` tracks the upload and processing workflow. UUID identifiers and JSON fields use SQLAlchemy's portable types, and SQLite foreign-key enforcement is enabled by the application.

### 2.3 Persistence and backups

For container or Kubernetes deployments, persist and back up the entire `runtime/` directory, not just `portal.sqlite3`: uploads and other submission files are stored alongside the database. The Helm chart mounts this directory on a persistent volume and enforces a single replica. SQLite is suitable for this single-instance setup; do not run multiple portal replicas against the same file.

For a consistent backup, stop the portal before copying the runtime directory, or use SQLite's online backup API. Keep the backup outside the container and verify that it can be restored.

---

## 3. The upload-to-pull-request workflow

This is the heart of the application, and it follows a sequence. 

### 3.1 Splitting upload into precheck and generation

The workflow was restructured into two distinct phases. The first phase, `/upload/precheck`, only validates the structure of the CSV — checking that required columns exist and that every row has values where it needs them and stores the file without generating anything yet. The second phase, triggered only after a successful precheck and only when the user explicitly clicks *Proceed*, generates the actual MassBank records.

```
POST /upload/precheck
  → create a submission row in SQLite (status = uploaded)
  → save the CSV to runtime/uploads/<submission_id>/<filename>
  → create an uploaded_files row pointing at that saved file
  → run csv_precheck.py against the file
  → show precheck_result.html with errors or a Proceed button

[user clicks Proceed]
  → POST /submission/<id>/create-records
  → generate MassBank .txt records
  → run the MassBank Validator against each record
  → store pass/fail status per record
  → if everything passes, show the Create Pull Request button
```

### 3.2 The full end-to-end flow

Once a submission passes precheck and the user proceeds, the complete sequence runs as follows:

```
GitHub login (OAuth)
  → Upload CSV / MSP
  → Create submission row in SQLite
  → Save uploaded files under runtime/uploads/<submission_id>/
  → Run CSV precheck
  → Open /submission/<id> — the submission workspace
  → User clicks Create records
  → Fork MassBank-data into the user's GitHub account (if not already forked)
  → Clone/fetch that fork into runtime/repos/<github_user>/MassBank-data
  → Generate MassBank .txt records into the contributor's folder
  → Generate a real SPLASH key per record using the Java helper
  → Run the MassBank Validator against each generated record
  → Store pass/fail and the validation log per record
  → If every record passes, show Create Pull Request
  → Commit, push the branch, open the pull request via the GitHub API
```

---

## 4. GitHub integration

Three things needed to come together for the GitHub side of the application to work: an OAuth app for user login, a forking and cloning strategy that doesn't pull down the entire MassBank-data repository, and a pull request flow that targets the right base repository.

### 4.1 Creating the OAuth App

In GitHub, under *Settings → Developer settings → OAuth Apps → New OAuth App*, the following values were used:

| Field | Value |
|---|---|
| Application name | MassBank Submission Portal |
| Homepage URL | `http://localhost:8000` (dev) |
| Authorization callback URL | `http://localhost:8000/auth/github/callback` |

After creation, the Client ID and Client Secret go into `.env`:

```
GITHUB_CLIENT_ID=xxxxxxxx
GITHUB_CLIENT_SECRET=xxxxxxxx
SESSION_SECRET=a-long-random-string
```

`SESSION_SECRET` is used by Starlette's session middleware to sign the session cookie. It has nothing to do with GitHub directly, but it needs to be set before login will work, since the app refuses to start without it — a deliberate safeguard against accidentally running with no session security at all.

### 4.2 OAuth scope — a deliberate narrowing

The scope requested was `repo`, which `public_repo`, which covers exactly that case exposing only a user's public repositories to the application.

### 4.3 Sparse checkout instead of a full clone

MassBank-data is a large repository — cloning it in full for every user, every time, would be slow, especially since the application only ever needs to read and write inside one contributor's folder. The solution is Git's sparse-checkout feature combined with a partial clone:

```bash
git clone --filter=blob:none --sparse --no-checkout <url> <path>
git sparse-checkout init --cone
git sparse-checkout set <contributor-folder>
git checkout main
```

The `--filter=blob:none` flag tells Git to skip downloading file contents until they're actually needed, and `--sparse` combined with `sparse-checkout set` means only the named contributor's folder is checked out into the working directory at all. For a repository with hundreds of contributor folders, this is the difference between a clone that takes a few seconds and one that takes minutes and consumes far more disk space than necessary.

### 4.4 Keeping the access token out of harm's way

A small helper script is written to a temp file that, when called, simply echoes the token back to Git. The clone URL itself stays clean, no credentials embedded anywhere and Git is told to use this helper via an environment variable passed into the subprocess call:

```python
askpass_script.write_text(f"#!/bin/sh\necho '{access_token}'\n")
env["GIT_ASKPASS"] = str(askpass_script)
env["GIT_USERNAME"] = "x-access-token"
```

Every git subprocess call that needs authentication — fetch, clone, push — receives this `env` dict explicitly, rather than relying on a credential helper configured globally on the machine. 


## 5. Generating and validating MassBank records

This is where the application does its actual scientific work turning a row of CSV data into a correctly formatted MassBank record, complete with a SPLASH spectral hash and a passing validation result.

### 5.1 Record generation

Each row of the uploaded CSV maps to one MassBank record. The generator pulls metadata fields (accession, authors, license, compound name), chemical identifiers (SMILES, InChI, InChIKey), instrument settings (which can come either from the CSV row itself or from the shared submission-level metadata entered on the upload form), and the peak list, then assembles them into the exact text format MassBank expects — `ACCESSION`, `RECORD_TITLE`, `CH$` fields, `AC$` fields, and finally the `PK$PEAK` block.

### 5.2 Enriching records with PubChem data

A record's `CH$FORMULA`, `CH$EXACT_MASS`, and additional `CH$NAME` synonym lines are not something the researcher is expected to type in. They're looked up automatically from PubChem using the compound's InChIKey. The lookup happens once per unique InChIKey in the batch (not once per row). 

**Caching PubChem lookups.** Without caching, a submission with a thousand records but only fifty unique compounds would still make a thousand calls to the PubChem API, the large majority of them redundant. The `pubchem_cache` table exists specifically to avoid this. Before calling the PubChem API for a given InChIKey, the application checks whether that InChIKey already has a cached row. If it does, the cached formula, exact mass, and synonyms are used directly with no network call at all. If not, the API is called once and the result is written to the cache for every future submission to reuse.

```python
def get_pubchem_data_by_inchikey(inchikey, db=None):
    if db is not None:
        cached = db.get(PubChemCache, inchikey)
        if cached:
            return { formula, exact_mass, synonyms from cached row }
    result = _fetch_from_pubchem(inchikey)
    if db is not None:
        save result to PubChemCache
    return result
```

### 5.3 Caching the contributor list

The upload form's contributor field offers a dropdown of existing MassBank contributor folder names, fetched from the MassBank-data GitHub repository's top-level directory listing. Unlike PubChem data, this list does change occasionally as new contributors join, so it can't be cached forever. The `contributor_cache` table stores the list with an expiry timestamp, refreshed every 24 hours:

```python
if cached_entry and cached_entry.expires_at > now:
    return cached_entry.contributors
contributors = fetch_from_github()
save with expires_at = now + 24 hours
```

This means the GitHub API is called at most once a day regardless of how many people open the upload page, which also helps avoid GitHub's rate limits on unauthenticated API calls.

### 5.4 Generating SPLASH keys

SPLASH (SPectraL hASH) is a standardised fingerprint for a mass spectrum's peak list, and MassBank requires every record to include one in its `PK$SPLASH` field. Rather than reimplementing the SPLASH algorithm in Python, the application calls a small Java wrapper class that uses the same `Spectrum` classes bundled inside the official MassBank Validator JAR.


### 5.5 Running the MassBank Validator

The official MassBank Validator is invoked once per generated record as a Java subprocess, and its exit code and console output determine whether that record passes:

```bash
java -jar Validator.jar <path-to-record.txt>
```

The validator's stdout and stderr are captured and stored against that record's row, along with a pass or fail status based on the process exit code.

### 5.6 Validation output at scale

With a handful of records, reading each one's raw validator log is fine. With a submission containing thousands of records — which is a realistic scenario for a lab submitting a full spectral library — showing every record's full log on one page is unusable. The validator output itself is also repetitive by nature: many records fail for the exact same reason, like a missing `PK$SPLASH` or a malformed `AC$CHROMATOGRAPHY` field, and the raw log repeats that same line once per occurrence within a single record.

The approach taken was to parse each record's log, strip out the noise (blank lines, the caret markers the validator prints to point at a column position, and the "Error in file ..." lines that just repeat the file path), and group the remaining error messages across all records in the submission by their exact text. The result is a small list like:

```
PK$SPLASH expected                                    (342 records)
AC$CHROMATOGRAPHY: FLOW_GRADIENT ...                  (208 records)
```

rather than a few thousand lines of near-duplicate text. Each group keeps one example accession ID so a developer or contributor can go look at a representative failing record without needing every single one listed. This summary is computed once, right after validation finishes, and stored as a JSON column (`validation_summary`) on the submission rather than being recalculated on every page load.

On the submission detail page, this becomes a single pass/fail count at the top — *Validation passed: 4,950 / 5,000* — followed by one collapsible section per unique error, collapsed by default so a user isn't confronted with a wall of text just to check whether their submission succeeded.

---

## 6. Running the application

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The `--reload` flag is for local development only — it restarts the server automatically whenever a source file changes, which is convenient while iterating but adds unnecessary overhead in any environment where the code isn't actively being edited.

---

## 7. Preparing for production

Everything up to this point describes a single-machine development setup. A few things change, or need attention, when this moves to a real deployment — particularly one running inside Kubernetes, where the application's filesystem is not guaranteed to persist between restarts and there may be more than one running instance at once.

- **Session storage** — the GitHub access token currently lives in a signed cookie via Starlette's session middleware. This is fine for one pod, but doesn't share state across multiple pods and is lost on every restart. A Redis-backed session store is the natural next step if the deployment scales beyond a single instance.
- **Runtime directory** — everything under `runtime/` (uploads, cloned repos, logs) is written to local disk. In a container this disappears on restart and isn't shared across pods. Uploaded files belong in object storage; cloned repos can reasonably be re-cloned on demand per job rather than persisted.
- **HTTPS** — the session cookie's `https_only` flag must be `true` in any environment served over HTTPS, which any real deployment should be. This is now controlled by the `HTTPS_ONLY` environment variable rather than hardcoded.
- **Long-running requests** — record generation, validation, and PR creation currently happen inside a single HTTP request. For large batches this risks hitting a reverse proxy's timeout. Moving this to a background task queue is the recommended next step before this application handles submissions at real scale.

None of these block local development or testing — they matter once this moves to an environment with more than one machine, or one that isn't trusted to keep local files around indefinitely.
