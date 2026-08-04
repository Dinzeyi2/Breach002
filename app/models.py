from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

Money = Decimal


class ExpenseType(StrEnum):
    WAGE = "wage"
    SUPPLY = "supply"
    CONTRACT_RESEARCH = "contract_research"
    CLOUD_COMPUTE = "cloud_compute"


class FourPartTest(BaseModel):
    permissible_purpose: bool
    eliminates_uncertainty: bool
    process_of_experimentation: bool
    technological_in_nature: bool
    evidence_refs: list[str] = Field(default_factory=list)

    @property
    def passes(self) -> bool:
        return all(
            (
                self.permissible_purpose,
                self.eliminates_uncertainty,
                self.process_of_experimentation,
                self.technological_in_nature,
            )
        )


class ProjectInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=5000)
    tax_year: int = Field(ge=2000, le=2100)
    four_part_test: FourPartTest


class ExpenseInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    project_name: str = Field(min_length=1, max_length=200)
    category: ExpenseType
    payee: str = Field(min_length=1, max_length=200)
    gross_amount: Money = Field(gt=0, max_digits=14, decimal_places=2)
    qualified_percentage: Decimal = Field(ge=0, le=1, max_digits=5, decimal_places=4)
    evidence_refs: list[str] = Field(default_factory=list)


class BusinessInput(BaseModel):
    legal_name: str = Field(min_length=1, max_length=200)
    ein: str = Field(pattern=r"^\d{2}-\d{7}$")
    tax_year: int = Field(ge=2000, le=2100)
    tax_return_type: str = Field(default="1120", pattern=r"^(1120|1120-S|1065)$")
    current_year_gross_receipts: Money = Field(ge=0, max_digits=14, decimal_places=2)
    first_receipts_year: int = Field(ge=1900, le=2100)


class StudyCreate(BaseModel):
    business: BusinessInput
    projects: list[ProjectInput] = Field(min_length=1)
    expenses: list[ExpenseInput] = Field(min_length=1)
    prior_three_year_qres: list[Money] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def validate_relationships(self) -> StudyCreate:
        if any(project.tax_year != self.business.tax_year for project in self.projects):
            raise ValueError("all projects must use the business tax year")
        project_names = {project.name for project in self.projects}
        unknown = {expense.project_name for expense in self.expenses} - project_names
        if unknown:
            raise ValueError(f"expenses reference unknown projects: {', '.join(sorted(unknown))}")
        if any(amount < 0 for amount in self.prior_three_year_qres):
            raise ValueError("prior QRE amounts cannot be negative")
        return self


class ExpenseResult(BaseModel):
    project_name: str
    category: ExpenseType
    payee: str
    gross_amount: Money
    qualified_percentage: Decimal
    statutory_percentage: Decimal
    qualified_amount: Money


class PayrollEligibility(BaseModel):
    eligible: bool
    gross_receipts_test_passes: bool
    startup_age_test_passes: bool
    reasons: list[str]


class StudyResult(BaseModel):
    id: str
    created_at: datetime
    business: BusinessInput
    projects: list[ProjectInput]
    expenses: list[ExpenseResult]
    total_qres: Money
    asc_credit: Money
    payroll_eligibility: PayrollEligibility
    warnings: list[str]


class ElectionCreate(BaseModel):
    requested_amount: Money = Field(gt=0, max_digits=14, decimal_places=2)
    annual_statutory_cap: Money = Field(default=Decimal("500000"), gt=0)


class ElectionResult(BaseModel):
    study_id: str
    elected_amount: Money
    remaining_amount: Money
    form_6765: dict[str, str | Money | bool]


class QuarterApply(BaseModel):
    quarter: int = Field(ge=1, le=4)
    social_security_tax: Money = Field(ge=0, max_digits=14, decimal_places=2)
    medicare_tax: Money = Field(ge=0, max_digits=14, decimal_places=2)


class QuarterResult(BaseModel):
    study_id: str
    quarter: int
    starting_credit: Money
    social_security_offset: Money
    medicare_offset: Money
    total_offset: Money
    ending_credit: Money
    form_8974: dict[str, str | Money]


class ApiError(BaseModel):
    detail: str


class PayrollEmployee(BaseModel):
    external_id: str = Field(min_length=1, max_length=200)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    full_name: str = Field(min_length=1, max_length=200)
    job_title: str = Field(min_length=1, max_length=200)
    country_code: str = Field(default="US", min_length=2, max_length=2)
    gross_w2_wages: Money = Field(ge=0, max_digits=14, decimal_places=2)


class PayrollImport(BaseModel):
    provider: str = Field(pattern=r"^(gusto|rippling|adp|manual)$")
    employees: list[PayrollEmployee] = Field(min_length=1)


class WorkItem(BaseModel):
    external_id: str = Field(min_length=1, max_length=200)
    source: str = Field(pattern=r"^(github|jira|manual)$")
    project_name: str = Field(min_length=1, max_length=200)
    contributor_email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    title: str = Field(min_length=1, max_length=500)
    effort_units: Decimal = Field(default=Decimal("1"), gt=0, max_digits=10, decimal_places=2)
    qualified_research: bool
    evidence_url: str | None = Field(default=None, max_length=2000)


class WorkImport(BaseModel):
    items: list[WorkItem] = Field(min_length=1)


class AutoStudyCreate(BaseModel):
    business: BusinessInput
    projects: list[ProjectInput] = Field(min_length=1)
    prior_three_year_qres: list[Money] = Field(default_factory=list, max_length=3)


class EmployeeAllocation(BaseModel):
    employee_id: str
    employee_name: str
    email: str
    gross_wages: Money
    qualified_percentage: Decimal
    qualified_wages: Money
    matched_work_items: int


class AutoStudyResult(BaseModel):
    study: StudyResult
    allocations: list[EmployeeAllocation]
    excluded_employees: list[str]


class BillingAccess(BaseModel):
    study_id: str
    paid: bool
    invoice_id: str | None = None
    unlocked_at: datetime | None = None
