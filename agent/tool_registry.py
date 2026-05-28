"""
Defines the functional schemas for the LLM to understand ReAct tools.
The agent loop uses these dictionaries to identify tool signatures.
"""

TOOL_REGISTRY = [
    {
        "name": "run_sql",
        "description": "Executes a natural language question against the historical financial database.",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "A clear, specific natural language question asking for historical financial data (e.g., 'What was total revenue by department in Q1 2025?')"
                }
            },
            "required": ["question"]
        }
    },
    {
        "name": "run_forecast",
        "description": "Projects historical trends forward up to 12 months using Prophet.",
        "parameters": {
            "type": "object",
            "properties": {
                "metric": {
                    "type": "string",
                    "description": "The metric to forecast. Options: revenue, ar_collections, ap_payments, expenses, cash_flow, profit.",
                    "enum": ["revenue", "ar_collections", "ap_payments", "expenses", "cash_flow", "profit"]
                },
                "periods": {
                    "type": "integer",
                    "description": "Number of months to forecast (1 to 12)."
                }
            },
            "required": ["metric", "periods"]
        }
    },
    {
        "name": "run_simulation",
        "description": "Runs an agent-based MESA simulation to map out what-if scenarios.",
        "parameters": {
            "type": "object",
            "properties": {
                "scenario": {
                    "type": "object",
                    "description": "Dictionary of scenario changes (ar_collection_rate, revenue_growth, expense_increase, new_hire_count).",
                    "properties": {
                        "ar_collection_rate": {"type": "number"},
                        "revenue_growth": {"type": "number"},
                        "expense_increase": {"type": "number"},
                        "new_hire_count": {"type": "integer"}
                    }
                },
                "months": {
                    "type": "integer",
                    "description": "Number of months to simulate."
                }
            },
            "required": ["scenario", "months"]
        }
    }
]
