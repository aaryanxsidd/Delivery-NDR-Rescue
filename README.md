# Dellivery NDR Rescue

AI-powered COD Non-Delivery Report (NDR) recovery platform with a WhatsApp-style customer chat, an authenticated Operations Console, backend-enforced brand policies, and TMS sandbox integration.

## Architecture Summary
- **Backend:** FastAPI (`app/main.py`) with deterministic multilingual state-machine agent (`en`, `hi`, `hinglish`, `ta`) + `ConversationService`.
- **Database:** Local SQLite (`WAL` + `busy_timeout=5000` + `PRAGMA foreign_keys=ON`) or remote Turso Cloud `libSQL` (`app/db_driver.py` using `libsql-py==1.0.0` on Python 3.12 or Hrana v2 `/v2/pipeline` baton HTTP fallback).
- **Frontend:** React + Vite SPA (`frontend/`) served same-origin by FastAPI (`frontend/dist`), with `/chat` for customers and `/`–`/settings` for authenticated operators.

## Local Startup (PowerShell)
1. Build frontend production bundle (if modified):
   ```powershell
   Push-Location frontend; npm run build; Pop-Location
   ```
2. Start backend locally (with local synthetic demo chat enabled, preserving existing SQLite DB):
   ```powershell
   $env:ENABLE_DEMO_CHAT="true"
   $env:ENABLE_EVAL_ENDPOINTS="true"
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
   ```
3. Open:
   - **Customer Chat:** `http://127.0.0.1:8000/chat`
   - **Operations Console:** `http://127.0.0.1:8000/`

## Documentation Index
- [Discovery](docs/discovery.md)
- [Architecture](docs/architecture.md)
- [API Reference](docs/api.md)
- [Security](docs/security.md)
- [Testing](docs/testing.md)
- [Deployment](docs/deployment.md)
- [Database Migration](docs/database-migration.md)
- [Judge Walkthrough](docs/judge-walkthrough.md)
