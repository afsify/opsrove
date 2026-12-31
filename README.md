# OpsRove

OpsRove is a portfolio project for finding and verifying facts in operational procedures. Its fictional Cedar and Delta workspaces demonstrate evidence-backed answers and tenant-aware access. Stage 35 qualified the reviewer walkthrough in synthetic browser CI.

## What it demonstrates

- Search the authorized document library by filename, upload UTF-8 Markdown or text procedures, and preview original text.
- Get a verbatim quotation and a document-and-line citation when one passage supports the answer. Missing, ambiguous, or conflicting evidence produces an abstention.
- Recognize plain and supported Markdown labels, and bounded standalone sentences such as “The equipment inspection interval is 7 days.” and “The visitor badge limit is 12 badges.”
- Start a manual action draft from freshly verified evidence, then fill in the work and save explicitly. Search and filter actions, change status through the edit form, or download the filtered authorized rows as CSV.

FastAPI serves the React and TypeScript client on one origin. PostgreSQL enforces tenant boundaries, with separate roles for schema maintenance and the API runtime. Retrieval is deterministic and limited to supported question forms and explicit fact patterns.

GitHub Actions qualified the reviewer gateway and fictional database provisioner using disposable PostgreSQL, TLS and synthetic accounts. That qualification covers the CI environment. A managed-provider deployment, production identity and MFA remain outside the verified scope.

Stage 36 passed its synthetic release check. CI built the locked frontend and verified the exact HTML, JavaScript, and CSS through the reviewer HTTPS gateway. Stage 37 adds a pending Chromium check using a disposable trust store and a one-run test CA. Managed-provider ingress and deployment remain unqualified.

## Run locally on Windows

Use PowerShell 7, uv with Python 3.15, Node.js 22 with npm, and dedicated PostgreSQL 18.3 Windows binaries. From the project root, place the PostgreSQL distribution's `bin`, `lib`, and `share` directories under `pgsql/`. Initialize only a fresh project cluster.

```powershell
$env:UV_CACHE_DIR = "$PWD\.uv-cache"
uv venv --python 3.15
uv pip install --python .\.venv\Scripts\python.exe -r requirements.lock
Push-Location frontend
npm.cmd ci --cache ../.npm --no-audit --no-fund
npm.cmd run build
Pop-Location

.\db.ps1 init
.\db.ps1 start
.\db.ps1 roles
.\db.ps1 migrate
.\.venv\Scripts\python.exe provision.py Mira
$env:OPS_LOCAL_HTTP = '1'
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8765 --no-access-log --no-proxy-headers
```

Provisioning prompts for a private local password. On later runs, start the existing cluster, apply migrations, and start the API. Open the app at `http://127.0.0.1:8765`. Stop Uvicorn with Ctrl+C, then run `.\db.ps1 stop` if you started PostgreSQL.

### Try it

Open **Review walkthrough** inside an active Knowledge workspace to see the steps available under your grants.

Sign in as Mira, enter Cedar, and explicitly opt in to activate Knowledge. Upload [Cedar.md](samples/Cedar.md) and ask “What is the dispatch deadline?” Open the citation to verify line 2. Ask “What is the delivery deadline?” to see abstention. For the Markdown case, upload a separate Markdown file containing the room inspection field above and ask “What is the room inspection deadline?”

## Verification

With the dedicated cluster started and Uvicorn stopped, run the integration suite and the browser smoke. The smoke uses an installed Microsoft Edge. Both use disposable schemas in the dedicated verification database.

```powershell
$env:OPS_LOCAL_HTTP = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe smoke.py
```

The Stage 25 checkpoint recorded 38 passing tests, two passing Edge smokes, five exact Markdown control answers, and 108 unchanged outcomes across three frozen synthetic evaluation sets. [Stage 25 verification details](docs/STAGE_25_HANDOFF.md)
