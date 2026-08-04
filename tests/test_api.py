from decimal import Decimal
import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient

from app.main import app
from app.service import store

client = TestClient(app)


def payload() -> dict:
    return {
        "business": {
            "legal_name": "Fast Startup, Inc.",
            "ein": "12-3456789",
            "tax_year": 2025,
            "tax_return_type": "1120",
            "current_year_gross_receipts": "1200000.00",
            "first_receipts_year": 2023,
        },
        "projects": [
            {
                "name": "New compiler",
                "description": "Experimental compiler optimization pipeline",
                "tax_year": 2025,
                "four_part_test": {
                    "permissible_purpose": True,
                    "eliminates_uncertainty": True,
                    "process_of_experimentation": True,
                    "technological_in_nature": True,
                    "evidence_refs": ["github:acme/compiler#42"],
                },
            }
        ],
        "expenses": [
            {
                "project_name": "New compiler",
                "category": "wage",
                "payee": "Engineering team",
                "gross_amount": "400000",
                "qualified_percentage": "0.8",
                "evidence_refs": ["payroll:2025", "jira:compiler"],
            },
            {
                "project_name": "New compiler",
                "category": "contract_research",
                "payee": "Compiler Labs LLC",
                "gross_amount": "80000",
                "qualified_percentage": "1",
                "evidence_refs": ["invoice:CL-100"],
            },
        ],
        "prior_three_year_qres": [],
    }


def unlock(study_id: str, monkeypatch) -> None:
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "test-secret")
    event = {
        "type": "invoice.payment_succeeded",
        "data": {"object": {"id": "in_123", "metadata": {"study_id": study_id}}},
    }
    body = json.dumps(event, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    signature = hmac.new(
        b"test-secret", timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    response = client.post(
        "/v1/webhooks/stripe",
        content=body,
        headers={
            "Stripe-Signature": f"t={timestamp},v1={signature}",
            "content-type": "application/json",
        },
    )
    assert response.status_code == 200


def test_study_election_and_quarterly_carryforward(monkeypatch) -> None:
    created = client.post("/v1/studies", json=payload())
    assert created.status_code == 201
    study = created.json()
    assert Decimal(study["total_qres"]) == Decimal("372000.00")
    assert Decimal(study["asc_credit"]) == Decimal("22320.00")
    assert study["payroll_eligibility"]["eligible"] is True

    elected = client.post(
        f"/v1/studies/{study['id']}/payroll-election",
        json={"requested_amount": "30000.00"},
    )
    assert elected.status_code == 200
    assert Decimal(elected.json()["elected_amount"]) == Decimal("22320.00")

    locked = client.get(f"/v1/studies/{study['id']}/forms/6765")
    assert locked.status_code == 402
    unlock(study["id"], monkeypatch)

    applied = client.post(
        f"/v1/studies/{study['id']}/quarters",
        json={"quarter": 1, "social_security_tax": "15000", "medicare_tax": "2000"},
    )
    assert applied.status_code == 200
    assert Decimal(applied.json()["total_offset"]) == Decimal("17000.00")
    assert Decimal(applied.json()["ending_credit"]) == Decimal("5320.00")

    form = client.get(f"/v1/studies/{study['id']}/forms/8974/1")
    assert form.status_code == 200
    assert Decimal(form.json()["form_8974"]["carryforward"]) == Decimal("5320.00")


def test_failed_four_part_test_excludes_expense() -> None:
    body = payload()
    body["projects"][0]["four_part_test"]["process_of_experimentation"] = False
    result = client.post("/v1/studies", json=body)
    assert result.status_code == 201
    assert Decimal(result.json()["total_qres"]) == Decimal("0.00")


def test_rejects_unknown_project() -> None:
    body = payload()
    body["expenses"][0]["project_name"] = "Missing"
    response = client.post("/v1/studies", json=body)
    assert response.status_code == 422


def test_imports_match_employees_to_qualified_work() -> None:
    org = "org_123"
    payroll = client.post(
        f"/v1/organizations/{org}/imports/payroll",
        json={
            "provider": "gusto",
            "employees": [
                {
                    "external_id": "emp_1",
                    "email": "dev@example.com",
                    "full_name": "Dev One",
                    "job_title": "Engineer",
                    "country_code": "US",
                    "gross_w2_wages": "120000",
                }
            ],
        },
    )
    assert payroll.status_code == 200
    work = client.post(
        f"/v1/organizations/{org}/imports/work",
        json={
            "items": [
                {
                    "external_id": "1",
                    "source": "jira",
                    "project_name": "New compiler",
                    "contributor_email": "dev@example.com",
                    "title": "Experiment",
                    "effort_units": 8,
                    "qualified_research": True,
                },
                {
                    "external_id": "2",
                    "source": "github",
                    "project_name": "New compiler",
                    "contributor_email": "dev@example.com",
                    "title": "Maintenance",
                    "effort_units": 2,
                    "qualified_research": False,
                },
            ]
        },
    )
    assert work.status_code == 200
    base = payload()
    generated = client.post(
        f"/v1/organizations/{org}/auto-study",
        json={"business": base["business"], "projects": base["projects"]},
    )
    assert generated.status_code == 200
    assert Decimal(generated.json()["allocations"][0]["qualified_percentage"]) == Decimal("0.8000")
    assert Decimal(generated.json()["study"]["total_qres"]) == Decimal("96000.00")


def setup_function() -> None:
    store._items.clear()
    store._payroll.clear()
    store._work.clear()
