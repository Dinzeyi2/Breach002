# Startup R&D Credit API

A small FastAPI service that turns substantiated project and expense data into:

- a project-by-project QRE financial nexus;
- an Alternative Simplified Credit (ASC) estimate;
- a qualified-small-business payroll election screen;
- review-ready Form 6765 field data; and
- quarterly Form 8974 offset and carryforward data.
- normalized payroll and GitHub/Jira work imports matched by employee email; and
- Stripe-webhook-controlled access to generated form field data.

> **Tax/compliance boundary:** this API returns calculation and form-field data. It does not
> electronically file an IRS return or replace the current official IRS forms, instructions, or
> review by a qualified tax professional. Tax rules and form revisions must be validated for the
> filing year before production use.

## Run locally

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000/docs` for interactive OpenAPI documentation.

## Workflow

1. `POST /v1/studies` with business facts, projects, four-part-test answers, and expenses.
2. Review QREs, warnings, ASC estimate, evidence links, and payroll eligibility.
3. `POST /v1/studies/{id}/payroll-election` to cap the election and generate Form 6765 fields.
4. Each quarter, `POST /v1/studies/{id}/quarters` with Social Security and Medicare liabilities.
5. Read `/v1/studies/{id}/forms/8974/{quarter}` for payroll-provider mapping and carryforward.

For an automated workflow, import normalized provider records at
`/v1/organizations/{id}/imports/payroll` and `/imports/work`, then call `/auto-study`. The matcher
uses effort-weighted qualified work to derive each US employee's wage allocation. After an
election is created, Form 6765/8974 routes return HTTP 402 until a correctly signed Stripe
`invoice.payment_succeeded` webhook includes the `study_id` in invoice metadata.

Contract research receives the statutory 65% multiplier. Expenses assigned to projects that do
not pass all four test elements are excluded. ASC is 14% of QREs above half the average of the
three prior years; if complete prior-year QRE data is unavailable, the API uses the 6% rule and
returns a warning.

## Example

```bash
curl -X POST http://localhost:8000/v1/studies \
  -H 'content-type: application/json' \
  --data @examples/study.json
```

The current store is deliberately in-memory for a fast integration prototype. Replace
`StudyStore` with durable, encrypted storage and add authentication, tenant isolation, audit
logging, official form-version mappings, and payroll-provider adapters before production use.

Set `STRIPE_WEBHOOK_SECRET` to the signing secret for the configured Stripe endpoint. Provider
OAuth adapters should translate Gusto, ADP, Rippling, GitHub, and Jira responses into the
normalized import schemas; this repository intentionally does not store provider access tokens.
