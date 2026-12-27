# Local Runbook

## Local Development Startup (PowerShell)
```powershell
$env:ENABLE_DEMO_CHAT = "true"
$env:ENABLE_EVAL_ENDPOINTS = "true"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8011 --workers 1
```
- **Operations Console:** `http://127.0.0.1:8011/`
- **Customer Chat:** `http://127.0.0.1:8011/chat`

## Verification Commands
- Backend suite: `.\.venv\Scripts\python.exe -m pytest -v`
- Frontend tests: `node --test frontend/src/idempotency.test.mjs frontend/src/brandSettings.test.mjs`
- Frontend build: `Push-Location frontend; npm run build; Pop-Location`
- Dependency check: `.\.venv\Scripts\python.exe -m pip check`
- Offline eval: `$env:PYTHONPATH="."; .\.venv\Scripts\python.exe scripts/evaluate_agent.py`

## Docker Local Verification (Isolated Temp Volume)
- Build: `docker build -t dellivery-ndr-rescue:local-verify .`
- Run with isolated temp directory mounted to `/data` (never modifying existing volumes) and verify `/health` + SQLite persistence across `docker restart`.
