"""
MESA Financial Simulator — 12-Month What-If Scenario Planning
================================================================
Completely separate from the inline SQL pipeline.

Seeds agent state from your DuckDB data, runs 12-month forward
projections with configurable scenario parameters.

Usage:
    POST /api/simulate
    {
        "scenario": {"ar_collection_rate": 0.8},
        "months": 12,
        "description": "What if AR collection drops 20%?"
    }

Example scenarios:
    - {"ar_collection_rate": 0.8}           → AR drops 20%
    - {"revenue_growth": -0.1}              → Revenue declines 10%
    - {"expense_increase": 0.15}            → Expenses rise 15%
    - {"new_hire_count": 5, "avg_salary": 75000} → Headcount change
"""
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class FinancialSimulator:
    """
    MESA agent-based simulation for financial scenario planning.

    Seeded from DuckDB. Runs 6 agents (Cash, Revenue, AR, AP, Expense,
    BudgetGuard) for N months. Returns monthly projections + risk flags.
    """

    def __init__(self, db, domain_profile=None):
        """
        Args:
            db: DatabaseConnector instance (DuckDB).
            domain_profile: Optional DomainProfile instance for auto-detecting
                          financial table structures.
        """
        self.db = db
        self.domain_profile = domain_profile

    def _get_date_trunc(self, period: str, column: str) -> str:
        """
        Generate dialect-appropriate date_trunc expression.

        Args:
            period: 'month', 'day', 'year', etc.
            column: column name to truncate

        Returns:
            Dialect-appropriate date_trunc expression.
        """
        dialect = self.db.get_dialect() if hasattr(self.db, 'get_dialect') else 'duckdb'

        if dialect == 'postgresql' or dialect == 'duckdb':
            return f"date_trunc('{period}', {column})"
        elif dialect == 'mysql':
            if period == 'month':
                return f"DATE_FORMAT({column}, '%Y-%m-01')"
            elif period == 'day':
                return f"DATE({column})"
            elif period == 'year':
                return f"DATE_FORMAT({column}, '%Y-01-01')"
            else:
                return f"DATE_FORMAT({column}, '%Y-%m-01')"
        elif dialect == 'sqlite':
            if period == 'month':
                return f"strftime('%Y-%m-01', {column})"
            elif period == 'day':
                return f"date({column})"
            elif period == 'year':
                return f"strftime('%Y-01-01', {column})"
            else:
                return f"strftime('%Y-%m-01', {column})"
        else:
            # Fallback to duckdb syntax
            return f"date_trunc('{period}', {column})"

    def _build_seed_queries(self) -> dict:
        """
        Build dialect-appropriate seed queries by auto-detecting financial tables
        from the domain profile (if provided).

        Returns a dict with keys:
            - cash_balance_query
            - ar_outstanding_query
            - ap_outstanding_query
            - monthly_revenue_query
            - monthly_expense_query
            - ar_collection_rate_query
        """
        queries = {}

        # If no profile or no fact tables, use hardcoded defaults
        if not self.domain_profile or not hasattr(self.domain_profile, 'fact_tables'):
            return self._get_default_seed_queries()

        detected_tables = {
            'cash': None,
            'balance': None,
            'ar': None,
            'ap': None,
            'revenue': None,
            'expense': None,
        }

        # Auto-detect tables from fact_tables — DomainProfile.fact_tables is list[str]
        fact_tables = self.domain_profile.fact_tables  # list[str]

        for table_name in fact_tables:
            table_lower = table_name.lower()

            # Cash/Balance tables
            if 'balance' in table_lower or 'cash' in table_lower:
                if detected_tables['balance'] is None:
                    detected_tables['balance'] = table_name
                if detected_tables['cash'] is None:
                    detected_tables['cash'] = table_name

            # AR tables
            if 'receivable' in table_lower or 'ar_' in table_lower:
                detected_tables['ar'] = table_name

            # AP tables
            if 'payable' in table_lower or 'ap_' in table_lower:
                detected_tables['ap'] = table_name

            # Revenue tables (look for sales, revenue, order patterns)
            if any(x in table_lower for x in ['sales', 'revenue', 'order']):
                detected_tables['revenue'] = table_name

            # Expense tables (look for expense, ledger patterns)
            if any(x in table_lower for x in ['expense', 'ledger']):
                detected_tables['expense'] = table_name

        # Build queries based on detected tables, or fall back to defaults
        if detected_tables['balance'] or detected_tables['cash']:
            cash_table = detected_tables['balance'] or detected_tables['cash']
            queries['cash_balance_query'] = f"""
                SELECT SUM(current_balance) AS total
                FROM {cash_table}
                WHERE is_active = TRUE
            """
        else:
            queries['cash_balance_query'] = self._get_default_seed_queries()['cash_balance_query']

        if detected_tables['ar']:
            ar_table = detected_tables['ar']
            queries['ar_outstanding_query'] = f"""
                SELECT SUM(total_amount - COALESCE(payment_amount, 0)) AS total
                FROM {ar_table}
                WHERE status = 'OUTSTANDING'
            """
            queries['ar_collection_rate_query'] = f"""
                SELECT SUM(payment_amount) / NULLIF(SUM(total_amount), 0) AS rate
                FROM {ar_table}
                WHERE invoice_date >= CURRENT_DATE - INTERVAL '6 months'
            """
        else:
            queries['ar_outstanding_query'] = self._get_default_seed_queries()['ar_outstanding_query']
            queries['ar_collection_rate_query'] = self._get_default_seed_queries()['ar_collection_rate_query']

        if detected_tables['ap']:
            ap_table = detected_tables['ap']
            queries['ap_outstanding_query'] = f"""
                SELECT SUM(total_amount - COALESCE(payment_amount, 0)) AS total
                FROM {ap_table}
                WHERE status = 'PENDING'
            """
        else:
            queries['ap_outstanding_query'] = self._get_default_seed_queries()['ap_outstanding_query']

        if detected_tables['revenue']:
            rev_table = detected_tables['revenue']
            date_col = self._find_date_column(rev_table, ['order_date', 'transaction_date', 'date'])
            amount_col = self._find_amount_column(rev_table, ['total_amount', 'amount', 'total'])
            if date_col and amount_col:
                date_trunc = self._get_date_trunc('month', date_col)
                queries['monthly_revenue_query'] = f"""
                    SELECT AVG(monthly_rev) AS avg_rev FROM (
                        SELECT {date_trunc} AS m,
                               SUM({amount_col}) AS monthly_rev
                        FROM {rev_table}
                        WHERE status NOT IN ('CANCELLED', 'DRAFT')
                          AND {date_col} >= CURRENT_DATE - INTERVAL '6 months'
                        GROUP BY m
                    )
                """
            else:
                queries['monthly_revenue_query'] = self._get_default_seed_queries()['monthly_revenue_query']
        else:
            queries['monthly_revenue_query'] = self._get_default_seed_queries()['monthly_revenue_query']

        if detected_tables['expense']:
            exp_table = detected_tables['expense']
            date_col = self._find_date_column(exp_table, ['entry_date', 'transaction_date', 'date'])
            amount_col = self._find_amount_column(exp_table, ['debit_amount', 'amount', 'expense_amount'])
            if date_col and amount_col:
                date_trunc = self._get_date_trunc('month', date_col)
                queries['monthly_expense_query'] = f"""
                    SELECT AVG(monthly_exp) AS avg_exp FROM (
                        SELECT {date_trunc} AS m,
                               SUM({amount_col}) AS monthly_exp
                        FROM {exp_table}
                        WHERE {date_col} >= CURRENT_DATE - INTERVAL '6 months'
                        GROUP BY m
                    )
                """
            else:
                queries['monthly_expense_query'] = self._get_default_seed_queries()['monthly_expense_query']
        else:
            queries['monthly_expense_query'] = self._get_default_seed_queries()['monthly_expense_query']

        logger.info(f"Built seed queries from detected tables: {list(detected_tables.values())}")
        return queries

    def _find_date_column(self, table_name: str, candidates: list) -> Optional[str]:
        """
        Find a likely date column in a table from candidates.

        Args:
            table_name: Table to search
            candidates: List of column name patterns to try

        Returns:
            Column name if found, else None.
        """
        if not self.domain_profile or not hasattr(self.domain_profile, 'fact_tables'):
            return None

        table_info = self.domain_profile.fact_tables.get(table_name, {})
        if not table_info or 'columns' not in table_info:
            return None

        columns = table_info.get('columns', {})
        for candidate in candidates:
            if candidate in columns:
                return candidate

        # Fallback: look for any column with 'date' in name
        for col_name in columns.keys():
            if 'date' in col_name.lower():
                return col_name

        return None

    def _find_amount_column(self, table_name: str, candidates: list) -> Optional[str]:
        """
        Find a likely amount column in a table from candidates.

        Args:
            table_name: Table to search
            candidates: List of column name patterns to try

        Returns:
            Column name if found, else None.
        """
        if not self.domain_profile or not hasattr(self.domain_profile, 'fact_tables'):
            return None

        table_info = self.domain_profile.fact_tables.get(table_name, {})
        if not table_info or 'columns' not in table_info:
            return None

        columns = table_info.get('columns', {})
        for candidate in candidates:
            if candidate in columns:
                return candidate

        # Fallback: look for any numeric column with 'amount' in name
        for col_name in columns.keys():
            if 'amount' in col_name.lower():
                return col_name

        return None

    def _get_default_seed_queries(self) -> dict:
        """
        Return hardcoded default seed queries (backward compatible).
        """
        date_trunc = self._get_date_trunc('month', 'order_date')
        ledger_date_trunc = self._get_date_trunc('month', 'entry_date')

        return {
            'cash_balance_query': """
                SELECT SUM(current_balance) AS total
                FROM bank_accounts WHERE is_active = TRUE
            """,
            'ar_outstanding_query': """
                SELECT SUM(total_amount - COALESCE(payment_amount, 0)) AS total
                FROM accounts_receivable WHERE status = 'OUTSTANDING'
            """,
            'ap_outstanding_query': """
                SELECT SUM(total_amount - COALESCE(payment_amount, 0)) AS total
                FROM accounts_payable WHERE status = 'PENDING'
            """,
            'monthly_revenue_query': f"""
                SELECT AVG(monthly_rev) AS avg_rev FROM (
                    SELECT {date_trunc} AS m,
                           SUM(total_amount) AS monthly_rev
                    FROM sales_orders
                    WHERE status NOT IN ('CANCELLED', 'DRAFT')
                      AND order_date >= CURRENT_DATE - INTERVAL '6 months'
                    GROUP BY m
                )
            """,
            'monthly_expense_query': f"""
                SELECT AVG(monthly_exp) AS avg_exp FROM (
                    SELECT {ledger_date_trunc} AS m,
                           SUM(debit_amount) AS monthly_exp
                    FROM general_ledger gl
                    JOIN chart_of_accounts coa ON gl.account_id = coa.account_id
                    WHERE coa.account_type = 'EXPENSE'
                      AND entry_date >= CURRENT_DATE - INTERVAL '6 months'
                    GROUP BY m
                )
            """,
            'ar_collection_rate_query': """
                SELECT SUM(payment_amount) / NULLIF(SUM(total_amount), 0) AS rate
                FROM accounts_receivable
                WHERE invoice_date >= CURRENT_DATE - INTERVAL '6 months'
            """,
        }

    def seed_state(self) -> dict:
        """
        Extract current financial state from DuckDB using dynamic or default queries.

        Returns a dict with all the initial values needed to seed the
        MESA simulation agents.
        """
        state = {
            "cash_balance": 0.0,
            "ar_outstanding": 0.0,
            "ap_outstanding": 0.0,
            "monthly_revenue_rate": 0.0,
            "monthly_expense_rate": 0.0,
            "ar_collection_rate": 0.85,
            "ap_payment_rate": 0.90,
        }

        # Build queries (dynamic from profile or hardcoded defaults)
        queries = self._build_seed_queries()

        # Current cash position
        try:
            df = self.db.execute(queries['cash_balance_query'])
            if len(df) > 0 and df.iloc[0]["total"] is not None:
                state["cash_balance"] = float(df.iloc[0]["total"])
        except Exception as exc:
            logger.warning(f"Could not seed cash balance: {exc}")

        # AR outstanding
        try:
            df = self.db.execute(queries['ar_outstanding_query'])
            if len(df) > 0 and df.iloc[0]["total"] is not None:
                state["ar_outstanding"] = float(df.iloc[0]["total"])
        except Exception as exc:
            logger.warning(f"Could not seed AR outstanding: {exc}")

        # AP outstanding
        try:
            df = self.db.execute(queries['ap_outstanding_query'])
            if len(df) > 0 and df.iloc[0]["total"] is not None:
                state["ap_outstanding"] = float(df.iloc[0]["total"])
        except Exception as exc:
            logger.warning(f"Could not seed AP outstanding: {exc}")

        # Monthly revenue run rate (last 6 months average)
        try:
            df = self.db.execute(queries['monthly_revenue_query'])
            if len(df) > 0 and df.iloc[0]["avg_rev"] is not None:
                state["monthly_revenue_rate"] = float(df.iloc[0]["avg_rev"])
        except Exception as exc:
            logger.warning(f"Could not seed revenue rate: {exc}")

        # Monthly expense run rate (last 6 months average)
        try:
            df = self.db.execute(queries['monthly_expense_query'])
            if len(df) > 0 and df.iloc[0]["avg_exp"] is not None:
                state["monthly_expense_rate"] = float(df.iloc[0]["avg_exp"])
        except Exception as exc:
            logger.warning(f"Could not seed expense rate: {exc}")

        # Historical AR collection rate
        try:
            df = self.db.execute(queries['ar_collection_rate_query'])
            if len(df) > 0 and df.iloc[0]["rate"] is not None:
                state["ar_collection_rate"] = min(float(df.iloc[0]["rate"]), 1.0)
        except Exception as exc:
            logger.warning(f"Could not seed AR collection rate: {exc}")

        logger.info(f"Simulation seeded from DuckDB: {state}")
        return state

    def check_simulation_suitability(self) -> dict:
        """
        Check if the database contains the financial structure needed for simulation.

        Returns a dict with keys:
            - suitable (bool): Whether simulation can proceed
            - message (str): Human-readable explanation
            - detected_tables (dict): Tables that were detected

        When not suitable, the message explains what's missing.
        """
        detected_tables = {
            'cash': None,
            'balance': None,
            'ar': None,
            'ap': None,
            'revenue': None,
            'expense': None,
        }

        # If no profile, check for hardcoded table names
        if not self.domain_profile or not hasattr(self.domain_profile, 'fact_tables'):
            # Try to detect using hardcoded table names
            hardcoded_tables = [
                'bank_accounts', 'accounts_receivable', 'accounts_payable',
                'sales_orders', 'general_ledger'
            ]
            existing_tables = set()
            try:
                for table in hardcoded_tables:
                    try:
                        self.db.execute(f"SELECT 1 FROM {table} LIMIT 1")
                        existing_tables.add(table)
                    except Exception:
                        pass
            except Exception as exc:
                logger.warning(f"Could not check hardcoded tables: {exc}")

            has_required = all(t in existing_tables for t in [
                'accounts_receivable', 'accounts_payable'
            ])

            if has_required:
                return {
                    'suitable': True,
                    'message': 'Database contains required financial tables for simulation.',
                    'detected_tables': {
                        'cash': 'bank_accounts' if 'bank_accounts' in existing_tables else None,
                        'ar': 'accounts_receivable' if 'accounts_receivable' in existing_tables else None,
                        'ap': 'accounts_payable' if 'accounts_payable' in existing_tables else None,
                        'revenue': 'sales_orders' if 'sales_orders' in existing_tables else None,
                        'expense': 'general_ledger' if 'general_ledger' in existing_tables else None,
                    }
                }
            else:
                return {
                    'suitable': False,
                    'message': 'This database does not contain the financial structure needed for simulation. The simulation tool requires balance sheets, receivables, and payables data.',
                    'detected_tables': detected_tables,
                }

        # Check what tables exist from profile
        fact_tables = self.domain_profile.fact_tables

        for table_name in fact_tables:
            table_lower = table_name.lower()

            if 'balance' in table_lower or 'cash' in table_lower:
                if detected_tables['balance'] is None:
                    detected_tables['balance'] = table_name
                if detected_tables['cash'] is None:
                    detected_tables['cash'] = table_name

            if 'receivable' in table_lower or 'ar_' in table_lower:
                detected_tables['ar'] = table_name

            if 'payable' in table_lower or 'ap_' in table_lower:
                detected_tables['ap'] = table_name

            if any(x in table_lower for x in ['sales', 'revenue', 'order']):
                detected_tables['revenue'] = table_name

            if any(x in table_lower for x in ['expense', 'ledger']):
                detected_tables['expense'] = table_name

        # Check if we have the required tables (AR, AP, and either balance or cash)
        has_ar = detected_tables['ar'] is not None
        has_ap = detected_tables['ap'] is not None
        has_balance = detected_tables['balance'] is not None or detected_tables['cash'] is not None

        suitable = has_ar and has_ap and has_balance

        if suitable:
            message = f'Database contains required financial tables: AR ({detected_tables["ar"]}), AP ({detected_tables["ap"]}), Balance/Cash.'
        else:
            missing = []
            if not has_ar:
                missing.append('Accounts Receivable table')
            if not has_ap:
                missing.append('Accounts Payable table')
            if not has_balance:
                missing.append('Balance/Cash table')

            message = f'This database does not contain the financial structure needed for simulation. The simulation tool requires balance sheets, receivables, and payables data. Missing: {", ".join(missing)}.'

        return {
            'suitable': suitable,
            'message': message,
            'detected_tables': detected_tables,
        }

    def simulate(
        self,
        scenario: dict,
        months: int = 12,
        description: str = "",
    ) -> dict:
        """
        Run a MESA simulation with the given scenario parameters.

        Args:
            scenario:    Dict of scenario overrides. Keys:
                         - ar_collection_rate (float 0-1)
                         - revenue_growth (float, e.g., -0.1 = 10% decline)
                         - expense_increase (float, e.g., 0.15 = 15% increase)
                         - new_hire_count (int)
                         - avg_salary (float)
                         - cash_floor (float, minimum cash threshold)
                         - monthly_budget_cap (float)
                         - ap_payment_rate (float 0-1)
                         - hire_start_month (int)
            months:      Number of months to simulate (default 12).
            description: Human-readable scenario description.

        Returns:
            Dict with monthly_projections, risk_flags, summary, chart_code.
            All values are JSON-serializable.
        """
        # Guard: mesa must be installed
        if mesa is None:
            raise ImportError(
                "MESA simulation requires the 'mesa' package. "
                "Install it with: pip install mesa\n"
                "This package is not included in the default requirements "
                "because it is optional — only needed for scenario simulation."
            )

        # Seed from DuckDB
        seed = self.seed_state()

        # Create and run the simulation model
        model = _FinancialModel(seed, scenario, months)
        model.run()

        # Build results
        projections = model.get_projections()
        risk_flags = model.risk_flags

        # Generate summary
        summary = self._generate_summary(
            seed, scenario, projections, risk_flags, description
        )

        # Generate chart code
        chart_code = self._generate_chart_code(projections, description)

        return {
            "description": description or "Custom scenario simulation",
            "scenario": scenario,
            "months_simulated": months,
            "seed_state": seed,
            "monthly_projections": projections,
            "risk_flags": risk_flags,
            "risk_count": len(risk_flags),
            "summary": summary,
            "chart_code": chart_code,
        }

    def _generate_summary(
        self, seed: dict, scenario: dict, projections: list,
        risk_flags: list, description: str,
    ) -> str:
        """Create a text summary of simulation results."""
        if not projections:
            return "Simulation produced no projections."

        first = projections[0]
        last = projections[-1]

        cash_start = seed["cash_balance"]
        cash_end = last.get("cash", 0)
        cash_change = cash_end - cash_start
        cash_pct = (cash_change / max(abs(cash_start), 1)) * 100

        critical_risks = [r for r in risk_flags if r.get("severity") == "CRITICAL"]
        high_risks = [r for r in risk_flags if r.get("severity") == "HIGH"]

        lines = [
            f"Scenario: {description or 'Custom simulation'}",
            f"",
            f"Starting cash: ${cash_start:,.2f}",
            f"Ending cash (month {len(projections)}): ${cash_end:,.2f}",
            f"Cash change: {'↑' if cash_change >= 0 else '↓'} ${abs(cash_change):,.2f} ({cash_pct:+.1f}%)",
            f"",
            f"Final AR outstanding: ${last.get('ar_outstanding', 0):,.2f}",
            f"Final AP outstanding: ${last.get('ap_outstanding', 0):,.2f}",
            f"",
            f"Risk flags: {len(risk_flags)} total "
            f"({len(critical_risks)} critical, {len(high_risks)} high)",
        ]

        if critical_risks:
            lines.append(f"\n⚠️ CRITICAL RISKS:")
            for r in critical_risks[:3]:
                lines.append(f"  Month {r['month']}: {r['message']}")

        return "\n".join(lines)

    def _generate_chart_code(self, projections: list, description: str) -> str:
        """Generate Plotly chart code for simulation visualization."""
        months = [p["month"] for p in projections]
        cash = [round(p.get("cash", 0), 2) for p in projections]
        revenue = [round(p.get("revenue", 0), 2) for p in projections]
        expenses = [round(p.get("expenses", 0), 2) for p in projections]

        return f"""
import plotly.graph_objects as go
from plotly.subplots import make_subplots

months = {months}
cash = {cash}
revenue = {revenue}
expenses = {expenses}

fig = make_subplots(rows=2, cols=1, shared_xaxes=True,
                    subplot_titles=('Cash Position', 'Revenue vs Expenses'))

fig.add_trace(go.Scatter(
    x=months, y=cash, mode='lines+markers', name='Cash',
    line=dict(color='#4CAF50', width=3),
    fill='tozeroy', fillcolor='rgba(76,175,80,0.1)',
), row=1, col=1)

fig.add_trace(go.Bar(x=months, y=revenue, name='Revenue',
    marker_color='#4F8EF7', opacity=0.8), row=2, col=1)
fig.add_trace(go.Bar(x=months, y=expenses, name='Expenses',
    marker_color='#FF6B6B', opacity=0.8), row=2, col=1)

fig.update_layout(
    title='{description or "Financial Scenario Simulation"}',
    template='plotly_dark',
    barmode='group',
    height=600,
)
fig.update_xaxes(title_text='Month', row=2, col=1)
fig.update_yaxes(title_text='Amount ($)', row=1, col=1)
fig.update_yaxes(title_text='Amount ($)', row=2, col=1)
"""

try:
    import mesa
except ImportError:
    mesa = None  # Simulation unavailable; caught in FinancialSimulator.simulate()

class CatalystShock:
    """Pro: Scheduled event that automatically shifts financial parameters."""
    def __init__(self, month: int, event_type: str, magnitude: float, description: str):
        self.month = month
        self.event_type = event_type
        self.magnitude = magnitude
        self.description = description


_MesaModel = mesa.Model if mesa is not None else object


class _FinancialModel(_MesaModel):
    """
    Advanced MESA ABM model for financial simulation.
    Uses CatalystShocks, mesa.DataCollector, and dynamic scheduling.
    """

    def __init__(self, seed: dict, scenario: dict, months: int):
        super().__init__()
        self.scenario = scenario
        self.months = months
        self.current_month = 0
        self.risk_flags: list[dict] = []
        self.monthly_state: dict = {}
        
        # Determine MESA version compatibility
        self._is_mesa3 = hasattr(self, "agents")

        # Import agents
        from simulation.agents import (
            CashAgent, RevenueAgent, ARAgent, APAgent,
            ExpenseAgent, BudgetGuardAgent,
        )

        # Create agents seeded from DuckDB data
        self._cash_agent = CashAgent(self, seed["cash_balance"])
        self._revenue_agent = RevenueAgent(self, seed["monthly_revenue_rate"])
        self._ar_agent = ARAgent(
            self, seed["ar_outstanding"], seed["ar_collection_rate"]
        )
        self._ap_agent = APAgent(
            self, seed["ap_outstanding"], seed["ap_payment_rate"]
        )
        self._expense_agent = ExpenseAgent(self, seed["monthly_expense_rate"])
        self._budget_guard = BudgetGuardAgent(self)

        # Ordered agent execution via Fallback List
        self._ordered_agents = [
            self._revenue_agent,
            self._expense_agent,
            self._ar_agent,
            self._ap_agent,
            self._cash_agent,
            self._budget_guard,
        ]

        # Catalyst shocks to inject at specific ticks
        self.catalyst_shocks: list[CatalystShock] = []
        self._generate_catalysts()

        # Mesa native data collection
        self.datacollector = mesa.DataCollector(
            model_reporters={
                "cash_position": lambda m: getattr(m._cash_agent, "balance", 0),
                "total_revenue": lambda m: m.monthly_state.get("revenue", 0),
                "total_expenses": lambda m: m.monthly_state.get("expenses_paid", 0),
                "ar_outstanding": lambda m: getattr(m._ar_agent, "outstanding", 0),
                "ap_outstanding": lambda m: getattr(m._ap_agent, "outstanding", 0),
                "shock_count": lambda m: len([s for s in m.catalyst_shocks if s.month <= m.current_month])
            }
        )

    def _generate_catalysts(self):
        """Auto-generate financial catalyst shocks from scenario constraints."""
        scenario = self.scenario

        # --- Scenario 1: Revenue Decline → AR Collection Crunch ---
        if scenario.get("revenue_growth", 0) < -0.05:
            self.catalyst_shocks.append(CatalystShock(
                month=max(2, int(self.months * 0.3)),
                event_type="market_consolidation",
                magnitude=-0.15,
                description="Revenue decline detected: cascading AR collection crunch"
            ))

        # --- Scenario 2: Expense Pressure → Vendor Rate Hike ---
        if scenario.get("expense_increase", 0) > 0.08:
            self.catalyst_shocks.append(CatalystShock(
                month=max(3, int(self.months * 0.5)),
                event_type="vendor_rate_hike",
                magnitude=0.1,
                description="Expense surge detected: supply chain cost escalation on AP"
            ))

        # --- Scenario 3: Liquidity Stress → Cash Floor Breach ---
        if scenario.get("ar_collection_rate", 1.0) < 0.7:
            self.catalyst_shocks.append(CatalystShock(
                month=max(4, int(self.months * 0.4)),
                event_type="liquidity_crunch",
                magnitude=-0.10,
                description="Low AR collection rate: liquidity crunch reducing cash reserves"
            ))

    def _inject_catalyst(self, shock: CatalystShock):
        """Inject a financial shock at this tick to alter agent dynamics."""
        logger.info(
            f"💥 CatalystShock injected at month {self.current_month}: "
            f"{shock.event_type} (magnitude={shock.magnitude:.2f})"
        )

        # Apply structural mutations to agent parameters directly
        if shock.event_type == "market_consolidation":
            # AR drops dramatically during a revenue crunch
            self._ar_agent.base_collection_rate *= (1 + shock.magnitude)
        elif shock.event_type == "vendor_rate_hike":
            # Expenses balloon from supply chain cost pressure
            self._expense_agent.base_expenses *= (1 + shock.magnitude)
        elif shock.event_type == "liquidity_crunch":
            # Cash position takes a direct hit from poor collections
            self._cash_agent.balance *= (1 + shock.magnitude)

        self.risk_flags.append({
            "month": self.current_month,
            "type": "CATALYST_SHOCK",
            "message": f"Financial Catalyst: {shock.event_type} — {shock.description}",
            "severity": "HIGH",
        })

    def run(self):
        """Run the full simulation. Uses step-based progression + Datacollection."""
        for month in range(1, self.months + 1):
            self.current_month = month
            self.monthly_state = {}
            
            # 1. Inject scheduled catalyst shocks
            for shock in self.catalyst_shocks:
                if shock.month == self.current_month:
                    self._inject_catalyst(shock)

            # 2. Step each agent sequentially
            if self._is_mesa3 and hasattr(self.agents, "do"):
                # MESA 3.x native dispatch
                for agent in self._ordered_agents:
                    agent.step()
            else:
                # Execution fallback
                for agent in self._ordered_agents:
                    agent.step()

            # 3. Collect Data
            self.datacollector.collect(self)

    def get_projections(self) -> list[dict]:
        """Compile projection from the Mesa DataCollector dataframe."""
        df = self.datacollector.get_model_vars_dataframe()
        clean = []
        for index, row in df.iterrows():
            clean.append({
                "month": index + 1,
                "cash": round(row.get("cash_position", 0), 2),
                "revenue": round(row.get("total_revenue", 0), 2),
                "expenses": round(row.get("total_expenses", 0), 2),
                "ar_outstanding": round(row.get("ar_outstanding", 0), 2),
                "ap_outstanding": round(row.get("ap_outstanding", 0), 2),
            })
        return clean
