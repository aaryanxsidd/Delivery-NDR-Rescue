# Security Overview

- **Operator Authentication:** Salted `scrypt` password hashes (`OPS_OPERATOR_PASSWORD_HASH`) verified with `hmac.compare_digest`. Signed, expiring `HttpOnly`, `SameSite=Lax` session cookies (`OPS_SESSION_SECRET`).
- **Durable Session Revocation & Brute-Force Protection:** Logout persists revoked `jti` values in `revoked_sessions`; failed logins (`5` attempts / `300s` per IP) persist in `login_attempts`.
- **CSRF & Origin Validation:** State-changing `/api/ops/*` requests validate `Origin`/`Referer` and require `X-CSRF-Token` bound to the session payload.
- **Customer Chat Isolation:** `/chat` uses HMAC-SHA256 tokens domain-separated (`customer-chat:`) and scoped to a single `conversation_id`. Anonymous AWB lookup is disallowed, AWBs are masked (`****1234`), and `/api/ops/*` routes remain inaccessible.
- **PII Protection:** Addresses encrypted at rest with Fernet (`PII_ENCRYPTION_KEY`); phone numbers and emails redacted in stored messages and masked in shipment responses.
- **Cron Protection:** `/api/cron/tick` requires `Authorization: Bearer <CRON_SECRET>`.
