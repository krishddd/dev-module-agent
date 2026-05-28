"""
Industrial-Grade Financial Database Generator
==============================================
Creates 26 interconnected tables with 800K+ rows of realistic synthetic data.

Tables: companies, departments, cost_centers, chart_of_accounts,
fiscal_periods, employees, vendors, customers, bank_accounts, products,
tax_jurisdictions, general_ledger, sales_orders, sales_order_lines,
purchase_orders, purchase_order_lines, accounts_payable, accounts_receivable,
payment_transactions, fixed_assets, budgets, projects, expense_claims,
intercompany_transactions, audit_log, exchange_rates
"""
import duckdb, os, sys, logging, time, uuid

# Add project root to path
sys.path.insert(0, os.path.dirname(__file__))


def _configure_stdio_utf8():
    """Avoid UnicodeEncodeError on Windows cp1252 consoles when printing summaries."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except (OSError, ValueError, AttributeError):
                pass


_configure_stdio_utf8()

from database.schema_ddl import SCHEMA_SQL
from database.populate_master import populate_master_data
from database.populate_transactions import populate_transactions

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def generate_financial_db(db_path=None, verbose=True):
    """Generate the complete 26-table financial database."""
    if db_path is None and os.getenv("FINANCIAL_DB_UNIQUE"):
        db_path = os.path.join(os.path.dirname(__file__) or ".", f"financial_{uuid.uuid4().hex[:10]}.duckdb")
    db_path = db_path or os.getenv("DB_PATH", "./financial.duckdb")

    if os.path.exists(db_path):
        try:
            os.remove(db_path)
        except OSError:
            db_path = os.path.join(os.path.dirname(db_path) or ".", f"financial_{uuid.uuid4().hex[:10]}.duckdb")
        if verbose:
            print(f"  Removed existing: {db_path}")

    conn = duckdb.connect(db_path)
    start = time.time()

    if verbose:
        print("\n" + "="*65)
        print("  GENERATING INDUSTRIAL-GRADE FINANCIAL DATABASE")
        print("="*65)

    # 1. Create schema
    if verbose: print("\n  [1/3] Creating 26-table schema...")
    conn.execute(SCHEMA_SQL)

    # 2. Populate master data
    if verbose: print("  [2/3] Populating master data (companies, employees, vendors, customers...)")
    populate_master_data(conn)

    # 3. Populate transactions
    if verbose: print("  [3/3] Populating transaction data (GL, SO, PO, AP, AR, payments...)")
    populate_transactions(conn)

    elapsed = time.time() - start

    if verbose:
        print("\n" + "="*65)
        print("  DATABASE GENERATED SUCCESSFULLY")
        print("="*65)
        tables = conn.execute("SHOW TABLES").fetchdf()
        total = 0
        for _, row in tables.iterrows():
            tname = row.iloc[0]
            count = conn.execute(f"SELECT COUNT(*) FROM {tname}").fetchone()[0]
            total += count
            print(f"  {tname:.<45} {count:>10,} rows")
        sep = "-" * 55
        print(f"  {sep}")
        print(f"  {'TOTAL':.<45} {total:>10,} rows")
        print(f"  {sep}")
        print(f"  Tables: {len(tables)}")
        print(f"  Time: {elapsed:.1f}s")
        print(f"  Size: {os.path.getsize(db_path)/1024/1024:.1f} MB")
        print("="*65 + "\n")

    conn.close()
    return db_path


if __name__ == "__main__":
    generate_financial_db(verbose=True)
