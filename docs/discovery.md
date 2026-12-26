
# Dellivery NDR Rescue — Discovery Document

## 1. Problem Statement

Dellivery experiences failed first-attempt deliveries across its D2C shipments. Approximately 18% of COD shipments fail on their first attempt.

The current NDR operations team consists of 40 employees who manually contact customers using spreadsheets. They reach approximately 35% of customers, often after the shipment has already been marked for return.

Each Return to Origin (RTO) costs brands approximately INR 150–200.

The proposed solution is a multilingual AI-powered delivery rescue agent that contacts customers through a chat interface, identifies delivery issues, collects corrective information and updates the Transport Management System (TMS).

## 2. Users and Stakeholders

- Customers: Resolve failed delivery issues through chat.
- NDR operations team: Monitor conversations and intervene when necessary.
- Operations head: Monitor rescue rates, RTO reduction and resolution time.
- TMS engineering team: Provide shipment data and receive validated updates.
- D2C brands: Benefit from fewer failed deliveries and returns.

## 3. Existing Workflow

1. Courier attempts delivery.
2. Delivery fails and an NDR is generated.
3. NDR desk receives the failure information.
4. Operations employees manually call customers.
5. Customer responses are collected.
6. Delivery instructions are updated manually.
7. Unresolved shipments may become RTO.

## 4. Proposed Workflow

1. Retrieve NDR events from the TMS using polling, supported by webhooks.
2. Identify the delivery failure reason.
3. Initiate a multilingual customer conversation.
4. Understand customer intent and collect required information.
5. Validate delivery slots and pincode serviceability.
6. Execute permitted TMS updates.
7. Confirm the outcome to the customer.
8. Maintain a shipment-level event timeline.
9. Allow human takeover through the operations dashboard.

## 5. Scope

### In Scope

- Five NDR failure categories.
- English, Hindi, Hinglish and Tamil.
- Delivery rescheduling.
- Address correction and pincode validation.
- COD-to-prepaid conversion.
- RTO confirmation.
- One customer reminder.
- STOP-based opt-out.
- Human takeover.
- Operations dashboard and metrics.
- Idempotent TMS write-backs.
- Conversation evaluation using 300 labelled samples.

### Out of Scope

- Refunds and discounts.
- Unlimited customer follow-ups.
- Unsupported delivery slot promises.
- Arbitrary changes to shipment information.
- Full production deployment across all 2,000 brands.

## 6. Success Metrics

Business targets specified by Dellivery for four weeks:

- Reduce pilot-brand RTO rate from 31% to below 24%.
- Achieve reattempt success above 70%.
- Keep median resolution time below two hours.

Operational metrics:

- Customer contact rate.
- Conversation resolution rate.
- Rescue percentage.
- Average and median resolution time.
- Successful TMS write-backs.
- Duplicate write prevention.
- AI cost per rescued shipment.

## 7. Risks and Mitigation

| Risk | Mitigation |
|---|---|
| TMS downtime | Retry with exponential backoff |
| Duplicate rescheduling | Idempotency-Key on writes |
| API rate limiting | 30 requests/minute limiter |
| Dropped webhooks | Polling fallback |
| Incorrect address | Validate required fields and pincode |
| Language misunderstanding | Multilingual handling and human escalation |
| Customer abuse | Politely close conversation |
| Privacy leakage | Mask PII in prompts and logs |
| Unauthorized promises | Explicit business-rule restrictions |
| Repeated messaging | One reminder and STOP enforcement |

## 8. Technical Constraints

- TMS authentication uses Bearer tokens.
- TMS rate limit: 30 requests per minute per key.
- NDR pagination: 50 records per page.
- TMS may return HTTP 500 errors.
- Write operations support Idempotency-Key.
- Reattempt dates: today through three days ahead.
- Sundays are excluded.
- Available slots: morning, afternoon and evening.
- Customer phone numbers and addresses must not enter third-party AI logs.

## 9. Evaluation Dataset

The supplied pilot pack contains:

- 2,000 NDR events.
- 300 labelled customer conversations.
- Four languages: English, Hindi, Hinglish and Tamil.
- Nine expected gold outcome categories.

The labelled conversations will be used to measure outcome accuracy and test multilingual and edge-case behaviour.
