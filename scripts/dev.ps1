$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $Root "backend"
$FrontendDir = Join-Path $Root "frontend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    Write-Host "Creating Python virtual environment and installing backend requirements..." -ForegroundColor Cyan
    python -m venv (Join-Path $BackendDir ".venv")
    & $PythonExe -m pip install -r (Join-Path $BackendDir "requirements.txt")
}

if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
    Write-Host "Installing frontend dependencies..." -ForegroundColor Cyan
    npm.cmd --prefix $FrontendDir install
}

Write-Host "Starting RecallGrid Backend on http://127.0.0.1:8000 ..." -ForegroundColor Green
$BackendProc = Start-Process -FilePath $PythonExe `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--reload", "--port", "8000" `
    -WorkingDirectory $BackendDir `
    -PassThru

Write-Host "Starting RecallGrid Frontend on http://localhost:5173 ..." -ForegroundColor Green
$FrontendProc = Start-Process -FilePath "npm.cmd" `
    -ArgumentList "run", "dev" `
    -WorkingDirectory $FrontendDir `
    -PassThru

Write-Host ""
Write-Host "RecallGrid is running!" -ForegroundColor Green
Write-Host "  Web Console : http://localhost:5173"
Write-Host "  OpenAPI Docs: http://127.0.0.1:8000/docs"
Write-Host "Press Ctrl+C to stop both services."

try {
    Wait-Process -Id $BackendProc.Id, $FrontendProc.Id
} finally {
    if (-not $BackendProc.HasExited) { Stop-Process -Id $BackendProc.Id -Force }
    if (-not $FrontendProc.HasExited) { Stop-Process -Id $FrontendProc.Id -Force }
}
