from decimal import Decimal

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


def test_study_election_and_quarterly_carryforward() -> None:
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


def setup_function() -> None:
    store._items.clear()
