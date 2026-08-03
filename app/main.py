from fastapi import FastAPI, HTTPException, status

from .models import (
    ApiError,
    ElectionCreate,
    ElectionResult,
    QuarterApply,
    QuarterResult,
    StudyCreate,
    StudyResult,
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
    if state is None or quarter not in state.quarters:
        raise HTTPException(status_code=404, detail="quarterly Form 8974 data not found")
    return state.quarters[quarter]

