# Judge & Local Reviewer Walkthrough

1. **Start the local server** (PowerShell):
   ```powershell
   $env:ENABLE_DEMO_CHAT="true"
   $env:ENABLE_EVAL_ENDPOINTS="true"
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
   ```
2. **Customer-Facing Chat (`http://127.0.0.1:8000/chat`):**
   - Select any of the 5 NDR scenarios (`CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `FUTURE_DELIVERY_REQUESTED`, `COD_NOT_READY`, `CUSTOMER_REFUSED`), language (`en`, `hi`, `hinglish`, `ta`), or brand policy (`Wakefit`, `no_prepaid_brand`).
   - Test multi-turn confirmation, pincode validation, `STOP` closure, and brand policy blocking (`prepaid` blocked on `no_prepaid_brand`).
3. **Operations Console (`http://127.0.0.1:8000/`):**
   - Sign in with configured operator credentials (`OPS_OPERATOR_USERNAME` / password matching `OPS_OPERATOR_PASSWORD_HASH`).
   - Inspect Overview, Analytics, NDR Management (all 5 write actions + merged shipment timeline), Conversations (history + human takeover), and Settings.
4. **Offline Evaluation:**
   - Run `$env:PYTHONPATH="."; .\.venv\Scripts\python.exe scripts/evaluate_agent.py` to inspect action accuracy (`300/300`) and all independent extraction/safety metrics.
