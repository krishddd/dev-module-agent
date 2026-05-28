"""
Industrial-Grade Financial Database Schema — 26 Tables
=======================================================
"""

SCHEMA_SQL = """
-- 1. Company hierarchy
CREATE TABLE companies (
    company_id INTEGER PRIMARY KEY, company_code VARCHAR(10) NOT NULL UNIQUE,
    company_name VARCHAR(200) NOT NULL, parent_id INTEGER REFERENCES companies(company_id),
    country VARCHAR(3) NOT NULL, base_currency VARCHAR(3) DEFAULT 'USD',
    incorporation_date DATE, tax_id VARCHAR(50), industry VARCHAR(50),
    annual_revenue_target DECIMAL(15,2), is_active BOOLEAN DEFAULT TRUE
);
-- 2. Departments
CREATE TABLE departments (
    dept_id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(company_id),
    dept_code VARCHAR(20) NOT NULL, dept_name VARCHAR(100) NOT NULL,
    parent_dept_id INTEGER REFERENCES departments(dept_id),
    manager_name VARCHAR(100), budget_code VARCHAR(20), is_active BOOLEAN DEFAULT TRUE,
    UNIQUE(company_id, dept_code)
);
-- 3. Cost centers
CREATE TABLE cost_centers (
    cc_id INTEGER PRIMARY KEY, cc_code VARCHAR(20) NOT NULL UNIQUE,
    cc_name VARCHAR(100) NOT NULL, dept_id INTEGER REFERENCES departments(dept_id),
    company_id INTEGER NOT NULL REFERENCES companies(company_id),
    allocation_pct DECIMAL(5,2) DEFAULT 100, is_active BOOLEAN DEFAULT TRUE
);
-- 4. Chart of accounts
CREATE TABLE chart_of_accounts (
    account_id INTEGER PRIMARY KEY, account_code VARCHAR(20) NOT NULL UNIQUE,
    account_name VARCHAR(200) NOT NULL, account_type VARCHAR(20) NOT NULL,
    account_category VARCHAR(50) NOT NULL, parent_account_id INTEGER,
    is_header BOOLEAN DEFAULT FALSE, normal_balance VARCHAR(6) DEFAULT 'DEBIT',
    is_active BOOLEAN DEFAULT TRUE
);
-- 5. Fiscal periods
CREATE TABLE fiscal_periods (
    period_id INTEGER PRIMARY KEY, fiscal_year INTEGER NOT NULL,
    fiscal_quarter INTEGER NOT NULL, fiscal_month INTEGER NOT NULL,
    period_start DATE NOT NULL, period_end DATE NOT NULL,
    is_closed BOOLEAN DEFAULT FALSE, UNIQUE(fiscal_year, fiscal_month)
);
-- 6. Employees
CREATE TABLE employees (
    employee_id INTEGER PRIMARY KEY, emp_code VARCHAR(20) NOT NULL UNIQUE,
    first_name VARCHAR(50) NOT NULL, last_name VARCHAR(50) NOT NULL,
    email VARCHAR(100), dept_id INTEGER REFERENCES departments(dept_id),
    job_title VARCHAR(100), job_level VARCHAR(20), hire_date DATE NOT NULL,
    termination_date DATE, annual_salary DECIMAL(15,2),
    bonus_pct DECIMAL(5,2) DEFAULT 0, currency VARCHAR(3) DEFAULT 'USD',
    manager_id INTEGER REFERENCES employees(employee_id),
    is_active BOOLEAN DEFAULT TRUE
);
-- 7. Vendors
CREATE TABLE vendors (
    vendor_id INTEGER PRIMARY KEY, vendor_code VARCHAR(20) NOT NULL UNIQUE,
    vendor_name VARCHAR(200) NOT NULL, country VARCHAR(3),
    payment_terms INTEGER DEFAULT 30, category VARCHAR(50),
    risk_rating VARCHAR(10) DEFAULT 'MEDIUM', tax_id VARCHAR(50),
    bank_account VARCHAR(50), is_active BOOLEAN DEFAULT TRUE
);
-- 8. Customers
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY, customer_code VARCHAR(20) NOT NULL UNIQUE,
    customer_name VARCHAR(200) NOT NULL, country VARCHAR(3),
    industry VARCHAR(50), segment VARCHAR(20) DEFAULT 'ENTERPRISE',
    credit_limit DECIMAL(15,2), credit_rating VARCHAR(5),
    payment_terms INTEGER DEFAULT 30, account_manager VARCHAR(100),
    acquisition_date DATE, lifetime_value DECIMAL(15,2) DEFAULT 0,
    is_active BOOLEAN DEFAULT TRUE
);
-- 9. Bank accounts
CREATE TABLE bank_accounts (
    bank_acct_id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(company_id),
    bank_name VARCHAR(100) NOT NULL, account_number VARCHAR(30) NOT NULL,
    routing_number VARCHAR(20), swift_code VARCHAR(15),
    currency VARCHAR(3) DEFAULT 'USD', account_type VARCHAR(20) DEFAULT 'CHECKING',
    current_balance DECIMAL(15,2) DEFAULT 0, is_active BOOLEAN DEFAULT TRUE
);
-- 10. Product catalog
CREATE TABLE products (
    product_id INTEGER PRIMARY KEY, product_code VARCHAR(30) NOT NULL UNIQUE,
    product_name VARCHAR(200) NOT NULL, product_type VARCHAR(30) NOT NULL,
    category VARCHAR(50), unit_price DECIMAL(15,2) NOT NULL,
    cost_price DECIMAL(15,2), currency VARCHAR(3) DEFAULT 'USD',
    revenue_account_id INTEGER REFERENCES chart_of_accounts(account_id),
    is_recurring BOOLEAN DEFAULT FALSE, billing_frequency VARCHAR(20),
    is_active BOOLEAN DEFAULT TRUE
);
-- 11. Tax jurisdictions
CREATE TABLE tax_jurisdictions (
    tax_id INTEGER PRIMARY KEY, jurisdiction_code VARCHAR(20) NOT NULL UNIQUE,
    jurisdiction_name VARCHAR(100) NOT NULL, country VARCHAR(3),
    tax_type VARCHAR(30) NOT NULL, rate DECIMAL(6,4) NOT NULL,
    effective_from DATE, effective_to DATE, is_active BOOLEAN DEFAULT TRUE
);
-- 12. General Ledger
CREATE TABLE general_ledger (
    gl_entry_id INTEGER PRIMARY KEY, journal_number VARCHAR(20) NOT NULL,
    entry_date DATE NOT NULL, period_id INTEGER REFERENCES fiscal_periods(period_id),
    account_id INTEGER NOT NULL REFERENCES chart_of_accounts(account_id),
    dept_id INTEGER REFERENCES departments(dept_id),
    cc_id INTEGER REFERENCES cost_centers(cc_id),
    company_id INTEGER NOT NULL REFERENCES companies(company_id),
    debit_amount DECIMAL(15,2) DEFAULT 0, credit_amount DECIMAL(15,2) DEFAULT 0,
    currency VARCHAR(3) DEFAULT 'USD', description VARCHAR(500),
    source VARCHAR(50), reference_type VARCHAR(20), reference_id INTEGER,
    posted_by VARCHAR(50), posted_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
-- 13. Sales Orders
CREATE TABLE sales_orders (
    so_id INTEGER PRIMARY KEY, so_number VARCHAR(30) NOT NULL UNIQUE,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    company_id INTEGER NOT NULL REFERENCES companies(company_id),
    order_date DATE NOT NULL, delivery_date DATE,
    sales_rep VARCHAR(100), dept_id INTEGER REFERENCES departments(dept_id),
    subtotal DECIMAL(15,2) NOT NULL, discount_pct DECIMAL(5,2) DEFAULT 0,
    discount_amount DECIMAL(15,2) DEFAULT 0, tax_amount DECIMAL(15,2) DEFAULT 0,
    total_amount DECIMAL(15,2) NOT NULL, currency VARCHAR(3) DEFAULT 'USD',
    status VARCHAR(20) DEFAULT 'DRAFT', payment_status VARCHAR(20) DEFAULT 'UNPAID',
    notes VARCHAR(500)
);
-- 14. Sales Order Lines
CREATE TABLE sales_order_lines (
    sol_id INTEGER PRIMARY KEY, so_id INTEGER NOT NULL REFERENCES sales_orders(so_id),
    line_number INTEGER NOT NULL, product_id INTEGER REFERENCES products(product_id),
    description VARCHAR(200), quantity DECIMAL(10,2) NOT NULL,
    unit_price DECIMAL(15,2) NOT NULL, discount_pct DECIMAL(5,2) DEFAULT 0,
    line_total DECIMAL(15,2) NOT NULL, tax_jurisdiction_id INTEGER REFERENCES tax_jurisdictions(tax_id)
);
-- 15. Purchase Orders
CREATE TABLE purchase_orders (
    po_id INTEGER PRIMARY KEY, po_number VARCHAR(30) NOT NULL UNIQUE,
    vendor_id INTEGER NOT NULL REFERENCES vendors(vendor_id),
    company_id INTEGER NOT NULL REFERENCES companies(company_id),
    order_date DATE NOT NULL, expected_delivery DATE,
    requestor VARCHAR(100), dept_id INTEGER REFERENCES departments(dept_id),
    subtotal DECIMAL(15,2) NOT NULL, tax_amount DECIMAL(15,2) DEFAULT 0,
    total_amount DECIMAL(15,2) NOT NULL, currency VARCHAR(3) DEFAULT 'USD',
    status VARCHAR(20) DEFAULT 'DRAFT', approval_status VARCHAR(20) DEFAULT 'PENDING',
    approved_by VARCHAR(100), approved_date DATE, notes VARCHAR(500)
);
-- 16. Purchase Order Lines
CREATE TABLE purchase_order_lines (
    pol_id INTEGER PRIMARY KEY, po_id INTEGER NOT NULL REFERENCES purchase_orders(po_id),
    line_number INTEGER NOT NULL, description VARCHAR(200),
    quantity DECIMAL(10,2) NOT NULL, unit_price DECIMAL(15,2) NOT NULL,
    line_total DECIMAL(15,2) NOT NULL, gl_account_id INTEGER REFERENCES chart_of_accounts(account_id),
    cost_center_id INTEGER REFERENCES cost_centers(cc_id)
);
-- 17. Accounts Payable
CREATE TABLE accounts_payable (
    ap_id INTEGER PRIMARY KEY, invoice_number VARCHAR(50) NOT NULL,
    vendor_id INTEGER NOT NULL REFERENCES vendors(vendor_id),
    company_id INTEGER NOT NULL REFERENCES companies(company_id),
    po_id INTEGER REFERENCES purchase_orders(po_id),
    invoice_date DATE NOT NULL, due_date DATE NOT NULL,
    amount DECIMAL(15,2) NOT NULL, tax_amount DECIMAL(15,2) DEFAULT 0,
    total_amount DECIMAL(15,2) NOT NULL, currency VARCHAR(3) DEFAULT 'USD',
    status VARCHAR(20) DEFAULT 'PENDING', payment_date DATE,
    payment_amount DECIMAL(15,2), payment_method VARCHAR(20),
    department_id INTEGER REFERENCES departments(dept_id),
    gl_account_id INTEGER REFERENCES chart_of_accounts(account_id),
    description VARCHAR(500), three_way_match BOOLEAN DEFAULT FALSE
);
-- 18. Accounts Receivable
CREATE TABLE accounts_receivable (
    ar_id INTEGER PRIMARY KEY, invoice_number VARCHAR(50) NOT NULL,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    company_id INTEGER NOT NULL REFERENCES companies(company_id),
    so_id INTEGER REFERENCES sales_orders(so_id),
    invoice_date DATE NOT NULL, due_date DATE NOT NULL,
    amount DECIMAL(15,2) NOT NULL, tax_amount DECIMAL(15,2) DEFAULT 0,
    total_amount DECIMAL(15,2) NOT NULL, currency VARCHAR(3) DEFAULT 'USD',
    status VARCHAR(20) DEFAULT 'OUTSTANDING', payment_date DATE,
    payment_amount DECIMAL(15,2), payment_method VARCHAR(20),
    sales_rep VARCHAR(100), description VARCHAR(500),
    dunning_level INTEGER DEFAULT 0
);
-- 19. Payment Transactions
CREATE TABLE payment_transactions (
    payment_id INTEGER PRIMARY KEY, payment_ref VARCHAR(30) NOT NULL UNIQUE,
    payment_date DATE NOT NULL, payment_type VARCHAR(20) NOT NULL,
    source_type VARCHAR(5) NOT NULL, source_id INTEGER NOT NULL,
    bank_acct_id INTEGER REFERENCES bank_accounts(bank_acct_id),
    amount DECIMAL(15,2) NOT NULL, currency VARCHAR(3) DEFAULT 'USD',
    fx_rate DECIMAL(12,6) DEFAULT 1, payment_method VARCHAR(20),
    status VARCHAR(20) DEFAULT 'COMPLETED', cleared_date DATE,
    company_id INTEGER NOT NULL REFERENCES companies(company_id)
);
-- 20. Fixed Assets
CREATE TABLE fixed_assets (
    asset_id INTEGER PRIMARY KEY, asset_code VARCHAR(30) NOT NULL UNIQUE,
    asset_name VARCHAR(200) NOT NULL, asset_class VARCHAR(50) NOT NULL,
    company_id INTEGER NOT NULL REFERENCES companies(company_id),
    dept_id INTEGER REFERENCES departments(dept_id),
    purchase_date DATE NOT NULL, in_service_date DATE,
    purchase_cost DECIMAL(15,2) NOT NULL, salvage_value DECIMAL(15,2) DEFAULT 0,
    useful_life_months INTEGER NOT NULL, depreciation_method VARCHAR(20) DEFAULT 'STRAIGHT_LINE',
    accumulated_depreciation DECIMAL(15,2) DEFAULT 0,
    net_book_value DECIMAL(15,2), disposal_date DATE,
    disposal_proceeds DECIMAL(15,2), status VARCHAR(20) DEFAULT 'ACTIVE',
    gl_asset_account INTEGER REFERENCES chart_of_accounts(account_id),
    gl_depreciation_account INTEGER REFERENCES chart_of_accounts(account_id),
    location VARCHAR(100), serial_number VARCHAR(50)
);
-- 21. Budgets
CREATE TABLE budgets (
    budget_id INTEGER PRIMARY KEY, fiscal_year INTEGER NOT NULL,
    period_id INTEGER REFERENCES fiscal_periods(period_id),
    dept_id INTEGER REFERENCES departments(dept_id),
    account_id INTEGER REFERENCES chart_of_accounts(account_id),
    company_id INTEGER NOT NULL REFERENCES companies(company_id),
    budget_version VARCHAR(20) DEFAULT 'APPROVED',
    budgeted_amount DECIMAL(15,2) NOT NULL, actual_amount DECIMAL(15,2) DEFAULT 0,
    forecast_amount DECIMAL(15,2), variance DECIMAL(15,2) DEFAULT 0,
    currency VARCHAR(3) DEFAULT 'USD', notes VARCHAR(500)
);
-- 22. Projects
CREATE TABLE projects (
    project_id INTEGER PRIMARY KEY, project_code VARCHAR(30) NOT NULL UNIQUE,
    project_name VARCHAR(200) NOT NULL, company_id INTEGER NOT NULL,
    dept_id INTEGER REFERENCES departments(dept_id),
    project_manager VARCHAR(100), client_customer_id INTEGER REFERENCES customers(customer_id),
    start_date DATE, end_date DATE, budget DECIMAL(15,2),
    actual_cost DECIMAL(15,2) DEFAULT 0, revenue_recognized DECIMAL(15,2) DEFAULT 0,
    status VARCHAR(20) DEFAULT 'ACTIVE', project_type VARCHAR(30),
    completion_pct DECIMAL(5,2) DEFAULT 0
);
-- 23. Expense Claims
CREATE TABLE expense_claims (
    claim_id INTEGER PRIMARY KEY, claim_number VARCHAR(30) NOT NULL UNIQUE,
    employee_id INTEGER NOT NULL REFERENCES employees(employee_id),
    company_id INTEGER NOT NULL REFERENCES companies(company_id),
    submission_date DATE NOT NULL, approval_date DATE, approved_by VARCHAR(100),
    total_amount DECIMAL(15,2) NOT NULL, currency VARCHAR(3) DEFAULT 'USD',
    status VARCHAR(20) DEFAULT 'SUBMITTED', category VARCHAR(50),
    description VARCHAR(500), receipt_count INTEGER DEFAULT 0,
    gl_account_id INTEGER REFERENCES chart_of_accounts(account_id),
    project_id INTEGER REFERENCES projects(project_id),
    reimbursement_date DATE
);
-- 24. Intercompany Transactions
CREATE TABLE intercompany_transactions (
    ic_id INTEGER PRIMARY KEY, ic_ref VARCHAR(30) NOT NULL UNIQUE,
    from_company_id INTEGER NOT NULL REFERENCES companies(company_id),
    to_company_id INTEGER NOT NULL REFERENCES companies(company_id),
    transaction_date DATE NOT NULL, amount DECIMAL(15,2) NOT NULL,
    currency VARCHAR(3) DEFAULT 'USD', description VARCHAR(500),
    status VARCHAR(20) DEFAULT 'PENDING', type VARCHAR(30),
    from_gl_account INTEGER REFERENCES chart_of_accounts(account_id),
    to_gl_account INTEGER REFERENCES chart_of_accounts(account_id),
    elimination_status VARCHAR(20) DEFAULT 'NOT_ELIMINATED'
);
-- 25. Audit Log
CREATE TABLE audit_log (
    audit_id INTEGER PRIMARY KEY, event_timestamp TIMESTAMP NOT NULL,
    user_name VARCHAR(100) NOT NULL, action VARCHAR(30) NOT NULL,
    table_name VARCHAR(50) NOT NULL, record_id INTEGER,
    old_value VARCHAR(500), new_value VARCHAR(500),
    ip_address VARCHAR(45), company_id INTEGER REFERENCES companies(company_id)
);
-- 26. Exchange Rates
CREATE TABLE exchange_rates (
    rate_id INTEGER PRIMARY KEY, rate_date DATE NOT NULL,
    from_currency VARCHAR(3) NOT NULL, to_currency VARCHAR(3) NOT NULL,
    exchange_rate DECIMAL(12,6) NOT NULL, rate_type VARCHAR(10) DEFAULT 'SPOT',
    UNIQUE(rate_date, from_currency, to_currency, rate_type)
);
"""
