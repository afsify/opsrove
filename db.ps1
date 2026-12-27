param([ValidateSet("init","start","stop","roles","migrate")]$Action)
Push-Location $PSScriptRoot
try {
    if ($Action -eq "roles") {
        & ".\.venv\Scripts\python.exe" -m backend.app.core.roles
    } else {
        & ".\.venv\Scripts\python.exe" -m backend.app.core.db $Action
    }
    if ($LASTEXITCODE) { throw "Database command failed" }
} finally {
    Pop-Location
}
