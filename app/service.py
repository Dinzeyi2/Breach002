from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from threading import RLock
from uuid import uuid4

from .models import (
    AutoStudyCreate,
    AutoStudyResult,
    BillingAccess,
    ElectionCreate,
    ElectionResult,
    EmployeeAllocation,
    ExpenseInput,
    ExpenseResult,
    ExpenseType,
    PayrollEligibility,
    PayrollImport,
    QuarterApply,
    QuarterResult,
    StudyCreate,
    StudyResult,
    WorkImport,
)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def statutory_percentage(category: ExpenseType) -> Decimal:
    # IRC section 41 generally limits contract research to 65%; the other supported
    # expense types enter the QRE base at their substantiated qualified share.
    return Decimal("0.65") if category == ExpenseType.CONTRACT_RESEARCH else Decimal("1")


def payroll_eligibility(payload: StudyCreate) -> PayrollEligibility:
    gross_receipts_pass = payload.business.current_year_gross_receipts <= Decimal("5000000")
    startup_age_pass = payload.business.tax_year - payload.business.first_receipts_year < 5
    reasons: list[str] = []
    if not gross_receipts_pass:
        reasons.append("Current-year gross receipts exceed $5,000,000.")
    if not startup_age_pass:
        reasons.append("The business had gross receipts before the five-year startup window.")
    if not reasons:
        reasons.append(
            "The supplied gross-receipts facts satisfy the qualified-small-business screen."
        )
    return PayrollEligibility(
        eligible=gross_receipts_pass and startup_age_pass,
        gross_receipts_test_passes=gross_receipts_pass,
        startup_age_test_passes=startup_age_pass,
        reasons=reasons,
    )


def calculate_study(payload: StudyCreate) -> StudyResult:
    passing_projects = {p.name for p in payload.projects if p.four_part_test.passes}
    calculated: list[ExpenseResult] = []
    warnings: list[str] = []

    for project in payload.projects:
        if not project.four_part_test.passes:
            warnings.append(f"Project '{project.name}' failed at least one four-part-test element.")

    for expense in payload.expenses:
        statutory = statutory_percentage(expense.category)
        qualified = (
            money(expense.gross_amount * expense.qualified_percentage * statutory)
            if expense.project_name in passing_projects
            else ZERO
        )
        if not expense.evidence_refs:
            warnings.append(
                f"Expense for '{expense.payee}' has no evidence reference; retain substantiation."
            )
        calculated.append(
            ExpenseResult(
                **expense.model_dump(),
                statutory_percentage=statutory,
                qualified_amount=qualified,
            )
        )

    total_qres = money(sum((item.qualified_amount for item in calculated), ZERO))
    prior = payload.prior_three_year_qres
    if len(prior) == 3 and any(prior):
        base = sum(prior, ZERO) / Decimal("3") / Decimal("2")
        credit = money(max(ZERO, total_qres - base) * Decimal("0.14"))
    else:
        credit = money(total_qres * Decimal("0.06"))
        warnings.append("ASC used the 6% rule because three years of prior QREs were not supplied.")

    return StudyResult(
        id=str(uuid4()),
        created_at=datetime.now(timezone.utc),
        business=payload.business,
        projects=payload.projects,
        expenses=calculated,
        total_qres=total_qres,
        asc_credit=credit,
        payroll_eligibility=payroll_eligibility(payload),
        warnings=warnings,
    )


@dataclass
class StudyState:
    result: StudyResult
    election: ElectionResult | None = None
    quarters: dict[int, QuarterResult] = field(default_factory=dict)
    billing: BillingAccess | None = None


class StudyStore:
    """Thread-safe prototype store; replace with a transactional database in production."""

    def __init__(self) -> None:
        self._items: dict[str, StudyState] = {}
        self._lock = RLock()
        self._payroll: dict[str, PayrollImport] = {}
        self._work: dict[str, WorkImport] = {}

    def create(self, payload: StudyCreate) -> StudyResult:
        result = calculate_study(payload)
        with self._lock:
            self._items[result.id] = StudyState(result=result)
        return result

    def import_payroll(self, organization_id: str, payload: PayrollImport) -> int:
        with self._lock:
            self._payroll[organization_id] = payload
        return len(payload.employees)

    def import_work(self, organization_id: str, payload: WorkImport) -> int:
        with self._lock:
            current = self._work.get(organization_id)
            items = payload.items if current is None else [*current.items, *payload.items]
            self._work[organization_id] = WorkImport(items=items)
        return len(payload.items)

    def create_from_imports(
        self, organization_id: str, payload: AutoStudyCreate
    ) -> AutoStudyResult:
        with self._lock:
            payroll = self._payroll.get(organization_id)
            work = self._work.get(organization_id)
        if payroll is None or work is None:
            raise ValueError("payroll and work data must both be imported first")

        project_names = {project.name for project in payload.projects}
        work_by_email: dict[str, list] = {}
        for item in work.items:
            if item.project_name in project_names:
                work_by_email.setdefault(item.contributor_email.lower(), []).append(item)

        expenses: list[ExpenseInput] = []
        allocations: list[EmployeeAllocation] = []
        excluded: list[str] = []
        for employee in payroll.employees:
            employee_work = work_by_email.get(employee.email.lower(), [])
            if employee.country_code.upper() != "US" or not employee_work:
                excluded.append(employee.external_id)
                continue
            total_effort = sum((item.effort_units for item in employee_work), Decimal("0"))
            qualified_effort = sum(
                (item.effort_units for item in employee_work if item.qualified_research),
                Decimal("0"),
            )
            allocation = (qualified_effort / total_effort).quantize(Decimal("0.0001"))
            qualified_wages = money(employee.gross_w2_wages * allocation)
            by_project = {
                project_name: [item for item in employee_work if item.project_name == project_name]
                for project_name in {item.project_name for item in employee_work}
            }
            for project_name, project_work in by_project.items():
                project_effort = sum((item.effort_units for item in project_work), Decimal("0"))
                project_qualified = sum(
                    (item.effort_units for item in project_work if item.qualified_research),
                    Decimal("0"),
                )
                project_wages = money(employee.gross_w2_wages * project_effort / total_effort)
                project_allocation = (project_qualified / project_effort).quantize(
                    Decimal("0.0001")
                )
                evidence = [item.evidence_url for item in project_work if item.evidence_url]
                expenses.append(
                    ExpenseInput(
                        project_name=project_name,
                        category=ExpenseType.WAGE,
                        payee=employee.full_name,
                        gross_amount=project_wages,
                        qualified_percentage=project_allocation,
                        evidence_refs=evidence,
                    )
                )
            allocations.append(
                EmployeeAllocation(
                    employee_id=employee.external_id,
                    employee_name=employee.full_name,
                    email=employee.email,
                    gross_wages=employee.gross_w2_wages,
                    qualified_percentage=allocation,
                    qualified_wages=qualified_wages,
                    matched_work_items=len(employee_work),
                )
            )
        if not expenses:
            raise ValueError("no US payroll employees matched imported work evidence")
        result = self.create(
            StudyCreate(
                business=payload.business,
                projects=payload.projects,
                expenses=expenses,
                prior_three_year_qres=payload.prior_three_year_qres,
            )
        )
        return AutoStudyResult(study=result, allocations=allocations, excluded_employees=excluded)

    def get(self, study_id: str) -> StudyState | None:
        with self._lock:
            return self._items.get(study_id)

    def elect(self, study_id: str, payload: ElectionCreate) -> ElectionResult | None:
        with self._lock:
            state = self._items.get(study_id)
            if state is None:
                return None
            if not state.result.payroll_eligibility.eligible:
                raise ValueError("study is not eligible for the payroll tax election")
            amount = money(
                min(payload.requested_amount, payload.annual_statutory_cap, state.result.asc_credit)
            )
            election = ElectionResult(
                study_id=study_id,
                elected_amount=amount,
                remaining_amount=amount,
                form_6765={
                    "legal_name": state.result.business.legal_name,
                    "ein": state.result.business.ein,
                    "tax_year": str(state.result.business.tax_year),
                    "total_qres": state.result.total_qres,
                    "calculated_credit": state.result.asc_credit,
                    "payroll_tax_election": amount,
                    "qualified_small_business": True,
                },
            )
            state.election = election
            state.billing = BillingAccess(study_id=study_id, paid=False)
            state.quarters.clear()
            return election

    def unlock(self, study_id: str, invoice_id: str) -> BillingAccess | None:
        with self._lock:
            state = self._items.get(study_id)
            if state is None or state.election is None:
                return None
            state.billing = BillingAccess(
                study_id=study_id,
                paid=True,
                invoice_id=invoice_id,
                unlocked_at=datetime.now(timezone.utc),
            )
            return state.billing

    def has_form_access(self, study_id: str) -> bool:
        state = self.get(study_id)
        return bool(state and state.billing and state.billing.paid)

    def apply_quarter(self, study_id: str, payload: QuarterApply) -> QuarterResult | None:
        with self._lock:
            state = self._items.get(study_id)
            if state is None:
                return None
            if state.election is None:
                raise ValueError("create a payroll tax election before applying a quarter")
            if payload.quarter in state.quarters:
                raise ValueError("this quarter has already been applied")
            if state.quarters and payload.quarter <= max(state.quarters):
                raise ValueError("quarters must be applied in chronological order")

            starting = state.election.remaining_amount
            ss_offset = money(min(starting, payload.social_security_tax))
            after_ss = starting - ss_offset
            medicare_offset = money(min(after_ss, payload.medicare_tax))
            total = money(ss_offset + medicare_offset)
            ending = money(starting - total)
            result = QuarterResult(
                study_id=study_id,
                quarter=payload.quarter,
                starting_credit=starting,
                social_security_offset=ss_offset,
                medicare_offset=medicare_offset,
                total_offset=total,
                ending_credit=ending,
                form_8974={
                    "ein": state.result.business.ein,
                    "calendar_quarter": str(payload.quarter),
                    "credit_available": starting,
                    "social_security_offset": ss_offset,
                    "medicare_offset": medicare_offset,
                    "credit_used": total,
                    "carryforward": ending,
                },
            )
            state.quarters[payload.quarter] = result
            state.election.remaining_amount = ending
            return result


store = StudyStore()
