# API Reference

## Health & Evaluation
- `GET /health` — Unauthenticated liveness check (`{"status": "healthy"}`).
- `POST /api/eval/conversations` — Mandatory evaluation hook (enabled only when `ENABLE_EVAL_ENDPOINTS=true`).
- `POST /api/eval/conversations/{id}/messages` — Mandatory evaluation message turn hook (enabled only when `ENABLE_EVAL_ENDPOINTS=true`).

## Customer-Facing Web Chat (`/api/chat/*`)
- `GET /api/chat/session?token=<token>` (or `Authorization: Bearer <token>`) — Returns masked AWB, brand display name, redacted messages, and status for the single token-bound conversation.
- `POST /api/chat/messages` — Sends a customer message through `ConversationService`; enforces `STOP` opt-out and `human_takeover`.
- `GET /api/chat/demo/status` & `POST /api/chat/demo/start` — Synthetic local demo launcher (returns `404` unless `ENABLE_DEMO_CHAT=true`).

## Operations Console (`/api/ops/*`, requires operator session + CSRF)
- `POST /api/ops/auth/login`, `POST /api/ops/auth/logout`, `GET /api/ops/auth/me`
- `GET /api/ops/conversations`, `GET /api/ops/conversations/{id}`, `POST /api/ops/conversations/{id}/chat-link`
- `POST /api/ops/conversations/{id}/takeover`, `release`, `messages`, `PATCH .../status`
- `GET /api/ops/metrics`, `GET /api/ops/analytics`, `GET /api/ops/brands`
- `GET /api/ops/ndr`, `POST /api/ops/ndr/ingest`, `GET /api/ops/shipments/{awb}`, `GET /api/ops/shipments/{awb}/timeline`
- `POST /api/ops/ndr/{awb}/reattempt`, `address`, `prepaid`, `rto`, `opt-out` (idempotent; `409` on key conflict; `403` if blocked by brand policy)

## Scheduled Processing (`/api/cron/tick`)
- `GET` / `POST /api/cron/tick` — Requires `Authorization: Bearer <CRON_SECRET>`; runs incremental NDR ingestion and due-reminder processing.
