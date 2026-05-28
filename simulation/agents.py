"""
MESA Financial Agent Definitions
==================================
Agent classes for financial scenario simulation.

Each agent represents a financial entity that acts on each
simulation step (month), modifying the model's global state.

Fixes B7: all class definitions have proper syntax (trailing colon).
"""
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# MESA backward compatibility bridge
try:
    from mesa import Agent as BaseAgent
except ImportError:
    # No MESA available fallback
    class BaseAgent:  # type: ignore
        def __init__(self, unique_id, model):
            self.model = model
            self.unique_id = unique_id

        def step(self):
            pass

class Agent(BaseAgent):
    """Bridge agent handling cross-version MESA constructor signatures."""
    def __init__(self, model):
        if hasattr(model, "next_id"):
            # MESA 2.x requires unique_id, model explicitly
            super().__init__(model.next_id(), model)
        else:
            # MESA 3.x automatically registers ID if passed just model
            super().__init__(model)


class CashAgent(Agent):  # B7 fix — proper colon syntax
    """
    Tracks cash position, applies inflows/outflows each month.

    Cash = Previous Cash + Revenue Collected - Expenses Paid - AP Payments + AR Collections
    """

    def __init__(self, model, initial_balance: float = 0.0):
        super().__init__(model)
        self.balance = initial_balance
        self.history: list[float] = [initial_balance]

    def step(self):
        state = self.model.monthly_state

        inflows = state.get("ar_collected", 0) + state.get("other_inflows", 0)
        outflows = (
            state.get("expenses_paid", 0)
            + state.get("ap_paid", 0)
            + state.get("other_outflows", 0)
        )

        self.balance += inflows - outflows
        self.history.append(self.balance)

        # Flag risk if cash drops below threshold
        if self.balance < self.model.scenario.get("cash_floor", 50000):
            self.model.risk_flags.append({
                "month": self.model.current_month,
                "type": "LOW_CASH",
                "message": f"Cash position ${self.balance:,.2f} below floor",
                "severity": "CRITICAL" if self.balance < 0 else "HIGH",
            })


class RevenueAgent(Agent):  # B7 fix
    """
    Generates monthly revenue based on historical run rate and scenario growth.

    Applies growth rate adjustments from the scenario parameters.
    """

    def __init__(self, model, monthly_run_rate: float = 0.0):
        super().__init__(model)
        self.run_rate = monthly_run_rate
        self.growth_rate = 0.0  # set from scenario
        self.history: list[float] = []

    def step(self):
        scenario = self.model.scenario

        # Apply scenario growth rate
        self.growth_rate = scenario.get("revenue_growth", 0.0)
        monthly_growth = (1 + self.growth_rate) ** (1 / 12) - 1

        self.run_rate *= (1 + monthly_growth)
        self.history.append(self.run_rate)

        # Feed into monthly state
        self.model.monthly_state["revenue"] = self.run_rate


class ARAgent(Agent):  # B7 fix
    """
    Simulates accounts receivable collection cycles.

    Collection rate can be modified by scenario (e.g., "AR drops 20%").
    """

    def __init__(self, model, outstanding: float = 0.0, collection_rate: float = 0.85):
        super().__init__(model)
        self.outstanding = outstanding
        self.base_collection_rate = collection_rate
        self.history: list[float] = [outstanding]

    def step(self):
        scenario = self.model.scenario
        revenue = self.model.monthly_state.get("revenue", 0)

        # Apply scenario override for collection rate
        collection_rate = scenario.get("ar_collection_rate", self.base_collection_rate)

        # New AR from revenue (assume all revenue generates AR)
        new_ar = revenue

        # Collections this month
        collected = self.outstanding * collection_rate

        self.outstanding = self.outstanding - collected + new_ar
        self.history.append(self.outstanding)

        self.model.monthly_state["ar_collected"] = collected
        self.model.monthly_state["ar_outstanding"] = self.outstanding

        # Flag risk if AR grows too fast
        if len(self.history) > 2:
            growth = (self.outstanding - self.history[-3]) / max(self.history[-3], 1)
            if growth > 0.3:  # >30% growth in 2 months
                self.model.risk_flags.append({
                    "month": self.model.current_month,
                    "type": "AR_GROWTH",
                    "message": f"AR outstanding grew {growth:.0%} in 2 months (${self.outstanding:,.2f})",
                    "severity": "MEDIUM",
                })


class APAgent(Agent):  # B7 fix
    """
    Simulates accounts payable payment cycles.

    Payment rate and new AP generation based on expenses.
    """

    def __init__(self, model, outstanding: float = 0.0, payment_rate: float = 0.90):
        super().__init__(model)
        self.outstanding = outstanding
        self.base_payment_rate = payment_rate
        self.history: list[float] = [outstanding]

    def step(self):
        scenario = self.model.scenario
        expenses = self.model.monthly_state.get("expenses_paid", 0)

        payment_rate = scenario.get("ap_payment_rate", self.base_payment_rate)

        # New AP from expenses (not all expenses are AP — use 70% as default)
        ap_ratio = scenario.get("ap_expense_ratio", 0.70)
        new_ap = expenses * ap_ratio

        # Payments this month
        paid = self.outstanding * payment_rate

        self.outstanding = self.outstanding - paid + new_ap
        self.history.append(self.outstanding)

        self.model.monthly_state["ap_paid"] = paid
        self.model.monthly_state["ap_outstanding"] = self.outstanding


class ExpenseAgent(Agent):  # B7 fix
    """
    Generates monthly expenses based on budgets and scenario adjustments.

    Handles: base operating expenses, new hire costs, expense growth.
    """

    def __init__(self, model, monthly_expenses: float = 0.0):
        super().__init__(model)
        self.base_expenses = monthly_expenses
        self.history: list[float] = []

    def step(self):
        scenario = self.model.scenario

        expenses = self.base_expenses

        # Apply expense growth rate
        growth_rate = scenario.get("expense_increase", 0.0)
        monthly_growth = (1 + growth_rate) ** (1 / 12) - 1
        expenses *= (1 + monthly_growth) ** self.model.current_month

        # Add new hire costs
        new_hires = scenario.get("new_hire_count", 0)
        avg_salary = scenario.get("avg_salary", 75000)
        monthly_hire_cost = new_hires * (avg_salary / 12)

        # Phase in hires — assume they start in month 1
        if self.model.current_month >= scenario.get("hire_start_month", 1):
            expenses += monthly_hire_cost

        self.history.append(expenses)
        self.model.monthly_state["expenses_paid"] = expenses

        # Flag budget overrun
        budget_cap = scenario.get("monthly_budget_cap")
        if budget_cap and expenses > budget_cap:
            self.model.risk_flags.append({
                "month": self.model.current_month,
                "type": "BUDGET_OVERRUN",
                "message": f"Expenses ${expenses:,.2f} exceed budget cap ${budget_cap:,.2f}",
                "severity": "HIGH",
            })


class BudgetGuardAgent(Agent):  # B7 fix — proper colon (was missing in plan)
    """
    Monitors overall financial health and flags systemic risks.

    Runs after all other agents to evaluate the combined monthly state.
    """

    def __init__(self, model):
        super().__init__(model)
        self.warnings: list[dict] = []

    def step(self):
        state = self.model.monthly_state
        cash = getattr(self.model, "_cash_agent", None)

        if cash is None:
            return

        # Check burn rate
        expenses = state.get("expenses_paid", 0)
        if cash.balance > 0 and expenses > 0:
            months_runway = cash.balance / expenses
            if months_runway < 6:
                self.model.risk_flags.append({
                    "month": self.model.current_month,
                    "type": "LOW_RUNWAY",
                    "message": f"Only {months_runway:.1f} months of cash runway remaining",
                    "severity": "CRITICAL" if months_runway < 3 else "HIGH",
                })

        # Check working capital
        ar = state.get("ar_outstanding", 0)
        ap = state.get("ap_outstanding", 0)
        working_capital = ar - ap + cash.balance
        if working_capital < 0:
            self.model.risk_flags.append({
                "month": self.model.current_month,
                "type": "NEGATIVE_WORKING_CAPITAL",
                "message": f"Working capital is negative: ${working_capital:,.2f}",
                "severity": "CRITICAL",
            })
