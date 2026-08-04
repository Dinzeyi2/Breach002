import hashlib
import hmac
import json
import os
import time

from fastapi import FastAPI, Header, HTTPException, Request, status

from .models import (
    ApiError,
    AutoStudyCreate,
    AutoStudyResult,
    BillingAccess,
    ElectionCreate,
    ElectionResult,
    PayrollImport,
    QuarterApply,
    QuarterResult,
    StudyCreate,
    StudyResult,
    WorkImport,
)
from .service import store

app = FastAPI(
    title="Startup R&D Credit API",
    version="0.1.0",
    description=(
        "Calculates a substantiated QRE study, screens the payroll-tax election, and "
        "produces review-ready Form 6765/8974 field data. Outputs are not filed tax forms "
        "and require review by the taxpayer's qualified tax professional."
    ),
)


@app.get("/health", tags=["operations"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/studies", response_model=StudyResult, status_code=status.HTTP_201_CREATED)
def create_study(payload: StudyCreate) -> StudyResult:
    """Build a financial nexus and calculate the federal ASC research credit."""
    return store.create(payload)


@app.get(
    "/v1/studies/{study_id}",
    response_model=StudyResult,
    responses={404: {"model": ApiError}},
)
def get_study(study_id: str) -> StudyResult:
    state = store.get(study_id)
    if state is None:
        raise HTTPException(status_code=404, detail="study not found")
    return state.result


@app.post("/v1/organizations/{organization_id}/imports/payroll", tags=["imports"])
def import_payroll(organization_id: str, payload: PayrollImport) -> dict[str, int | str]:
    count = store.import_payroll(organization_id, payload)
    return {"organization_id": organization_id, "imported": count}


@app.post("/v1/organizations/{organization_id}/imports/work", tags=["imports"])
def import_work(organization_id: str, payload: WorkImport) -> dict[str, int | str]:
    count = store.import_work(organization_id, payload)
    return {"organization_id": organization_id, "imported": count}


@app.post(
    "/v1/organizations/{organization_id}/auto-study",
    response_model=AutoStudyResult,
    tags=["matching"],
)
def create_auto_study(organization_id: str, payload: AutoStudyCreate) -> AutoStudyResult:
    try:
        return store.create_from_imports(organization_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post(
    "/v1/studies/{study_id}/payroll-election",
    response_model=ElectionResult,
    responses={404: {"model": ApiError}, 409: {"model": ApiError}},
)
def create_election(study_id: str, payload: ElectionCreate) -> ElectionResult:
    """Create review-ready Form 6765 election fields and initialize its balance."""
    try:
        election = store.elect(study_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if election is None:
        raise HTTPException(status_code=404, detail="study not found")
    return election


@app.get(
    "/v1/studies/{study_id}/forms/6765",
    response_model=ElectionResult,
    responses={404: {"model": ApiError}, 409: {"model": ApiError}},
)
def get_form_6765(study_id: str) -> ElectionResult:
    state = store.get(study_id)
    if state is None:
        raise HTTPException(status_code=404, detail="study not found")
    if state.election is None:
        raise HTTPException(status_code=409, detail="payroll tax election not created")
    if not store.has_form_access(study_id):
        raise HTTPException(status_code=402, detail="payment required to unlock tax form data")
    return state.election


@app.post(
    "/v1/studies/{study_id}/quarters",
    response_model=QuarterResult,
    responses={404: {"model": ApiError}, 409: {"model": ApiError}},
)
def apply_quarter(study_id: str, payload: QuarterApply) -> QuarterResult:
    """Apply the available election to a Form 941 quarter and produce Form 8974 fields."""
    try:
        quarter = store.apply_quarter(study_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if quarter is None:
        raise HTTPException(status_code=404, detail="study not found")
    return quarter


@app.get(
    "/v1/studies/{study_id}/forms/8974/{quarter}",
    response_model=QuarterResult,
    responses={404: {"model": ApiError}},
)
def get_form_8974(study_id: str, quarter: int) -> QuarterResult:
    state = store.get(study_id)
    if state is None:
        raise HTTPException(status_code=404, detail="study not found")
    if not store.has_form_access(study_id):
        raise HTTPException(status_code=402, detail="payment required to unlock tax form data")
    if quarter not in state.quarters:
        raise HTTPException(status_code=404, detail="quarterly Form 8974 data not found")
    return state.quarters[quarter]


def _verify_stripe_signature(body: bytes, signature: str, secret: str) -> None:
    parts = dict(part.split("=", 1) for part in signature.split(",") if "=" in part)
    timestamp = parts.get("t", "")
    supplied = parts.get("v1", "")
    if not timestamp.isdigit() or abs(time.time() - int(timestamp)) > 300:
        raise ValueError("expired or malformed webhook timestamp")
    expected = hmac.new(
        secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, supplied):
        raise ValueError("invalid webhook signature")


@app.post("/v1/webhooks/stripe", response_model=BillingAccess, tags=["billing"])
async def stripe_webhook(
    request: Request, stripe_signature: str = Header(alias="Stripe-Signature")
) -> BillingAccess:
    body = await request.body()
    secret = os.getenv("STRIPE_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(status_code=503, detail="Stripe webhook secret is not configured")
    try:
        _verify_stripe_signature(body, stripe_signature, secret)
        event = json.loads(body)
        if event.get("type") != "invoice.payment_succeeded":
            raise ValueError("unsupported Stripe event")
        invoice = event["data"]["object"]
        study_id = invoice["metadata"]["study_id"]
        access = store.unlock(study_id, invoice["id"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if access is None:
        raise HTTPException(status_code=404, detail="study election not found")
    return access
