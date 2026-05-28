"""
Industrial-Grade Financial DB — Data Population (Part 2: Transactions)
======================================================================
Populates: exchange_rates, general_ledger, sales_orders, sales_order_lines,
purchase_orders, purchase_order_lines, accounts_payable, accounts_receivable,
payment_transactions, fixed_assets, budgets, projects, expense_claims,
intercompany_transactions, audit_log
"""
import math
import random as _random_mod
import logging
from datetime import date, timedelta
from faker import Faker

fake = Faker()
Faker.seed(99)
rng = _random_mod.Random(99)

# ── Fix Faker v40 monkey-patch ──────────────────────────────────────────────
# Faker v40 on Python 3.11 replaces random.Random.choice with a version that
# returns None.  Restore the original CPython implementation at the CLASS level
# so every Random instance (including Faker's internal ones) is fixed.
def _fixed_choice(self, seq):
    """Restored random.Random.choice — index via randbelow."""
    if not seq:
        raise IndexError('Cannot choose from an empty sequence')
    return seq[self._randbelow(len(seq))]

_random_mod.Random.choice = _fixed_choice
# ────────────────────────────────────────────────────────────────────────────

logger = logging.getLogger(__name__)

# Nexus Meridian dataset — entity counts (must match populate_master.py)
NUM_COMPANIES = 12
DEPTS_PER_COMPANY = 12
MAX_DEPT_ID = NUM_COMPANIES * DEPTS_PER_COMPANY
NUM_CUSTOMERS = 75
NUM_VENDORS = 60
NUM_EMPLOYEES = 800
NUM_BANK_ACCOUNTS = 26
NUM_PRODUCTS = 35
# Relative transaction intensity by subsidiary (sum ~4.2; HQ is low-touch)
_CO_SCALE = [0.35, 1.0, 0.78, 0.62, 0.58, 0.42, 0.72, 0.48, 0.38, 0.45, 0.32, 0.55]
# Revenue pattern multiplier by industry profile
_CO_INDUSTRY_REV = [0.22, 1.15, 0.92, 1.05, 0.88, 1.02, 1.2, 0.9, 0.82, 0.95, 0.68, 1.08]


def _seasonal_sales(month):
    """Quarter-end uplift, year-end budget flush, slight summer dip."""
    q_end = 1.0 + 0.2 * (month in (3, 6, 9, 12))
    year_end = 1.0 + 0.12 * (month in (11, 12))
    summer = 1.0 - 0.05 * (month in (7, 8))
    return q_end * year_end * summer


def _seasonal_expense(month):
    """Hiring cycles and annual renewals cluster in Q1/Q4."""
    return 1.0 + 0.08 * (month in (1, 2, 10, 11, 12)) - 0.04 * (month in (7, 8))


def _pick(lst):
    """Safe list pick using randint only — avoids Faker's broken .choice()."""
    return lst[rng.randint(0, len(lst) - 1)]


def _picks(lst, k):
    """Safe sample without replacement."""
    copy = list(lst)
    result = []
    for _ in range(min(k, len(copy))):
        idx = rng.randint(0, len(copy) - 1)
        result.append(copy.pop(idx))
    return result


def _weighted_pick(population, weights):
    """Safe weighted selection using rng.random() — replaces rng.choices()."""
    total = sum(weights)
    r = rng.random() * total
    cumulative = 0
    for item, w in zip(population, weights):
        cumulative += w
        if r <= cumulative:
            return item
    return population[-1]  # fallback for float rounding


def _safe_sample(lst, k):
    """Safe sample without replacement — replaces rng.sample()."""
    return _picks(lst, k)


def populate_transactions(conn):
    """Populate all transactional data tables."""
    _exchange_rates(conn)
    _sales_orders(conn)
    _purchase_orders(conn)
    _general_ledger(conn)
    _accounts_payable(conn)
    _accounts_receivable(conn)
    _payment_transactions(conn)
    _fixed_assets(conn)
    _budgets(conn)
    _projects(conn)
    _expense_claims(conn)
    _intercompany(conn)
    _audit_log(conn)
    logger.info("Transaction data populated")


def _exchange_rates(conn):
    rates = []
    rid = 1
    base = {('EUR','USD'):1.08,('GBP','USD'):1.26,('USD','INR'):83.5,
            ('USD','JPY'):150.2,('USD','SGD'):1.35,('USD','BRL'):4.95,
            ('EUR','GBP'):0.86,('USD','EUR'):0.93,('GBP','EUR'):1.16,
            ('AUD','USD'):0.65,('USD','CAD'):1.36,('USD','CHF'):0.88,
            ('NZD','USD'):0.59,('USD','MXN'):17.2,('USD','ZAR'):18.5,
            ('USD','KRW'):1320.0,('USD','SEK'):10.5,('USD','NOK'):10.8,
            ('USD','DKK'):6.9,('USD','PLN'):4.0,('USD','CZK'):23.0,
            ('EUR','CHF'):0.94,('GBP','CHF'):1.11,('EUR','JPY'):162.0,
            ('EUR','CAD'):1.47,('GBP','JPY'):189.0,('AUD','EUR'):0.59,
            ('CAD','EUR'):0.68,('CHF','USD'):1.14,('SGD','EUR'):0.69,
            ('HKD','USD'):0.128,('CNY','USD'):0.138,('TWD','USD'):0.031,
            ('THB','USD'):0.027,('MYR','USD'):0.21,('IDR','USD'):0.000063,
            ('PHP','USD'):0.018,('VND','USD'):0.000039,('TRY','USD'):0.031,
            ('SAR','USD'):0.27,('AED','USD'):0.27,('ILS','USD'):0.27}
    start = date(2020, 1, 1)
    for d in range(365*6+90):
        dt = start + timedelta(days=d)
        if dt > date(2026, 3, 28) or dt.weekday() >= 5:
            continue
        for (fc, tc), b in list(base.items()):
            drift = rng.gauss(0, 0.0015)
            rate = round(b * (1 + drift), 6)
            base[(fc, tc)] = rate
            rates.append((rid, dt, fc, tc, rate, 'SPOT'))
            rid += 1
    conn.executemany("INSERT INTO exchange_rates VALUES (?,?,?,?,?,?)", rates)
    logger.info(f"Exchange rates: {len(rates)} rows")


def _sales_orders(conn):
    statuses = ['CONFIRMED','CONFIRMED','CONFIRMED','SHIPPED','DELIVERED',
                'DELIVERED','DRAFT','CANCELLED']
    pay_statuses = ['PAID','PAID','PAID','UNPAID','PARTIAL']
    reps = [fake.name() for _ in range(14)]
    sos = []
    sols = []
    soid = 1
    solid = 1
    products_by_type = {
        'SW': [1, 2, 3, 25, 33],
        'HW': [4, 5, 23, 24, 27],
        'SAAS': [6, 7, 8, 9, 10, 26],
        'SVC': [11, 12, 13, 14, 15, 16, 17, 18, 19, 28, 29, 31, 34, 35],
        'MSP': [20, 21, 22, 32],
        'CONS': [30],
    }
    prod_prices = {
        1:150000, 2:45000, 3:15000, 4:25000, 5:8000, 6:12000, 7:4500, 8:1500, 9:120000,
        10:45000, 11:2500, 12:10000, 13:60000, 14:30000, 15:12000, 16:5000, 17:1500,
        18:75000, 19:250000, 20:8000, 21:20000, 22:45000, 23:18500, 24:6200, 25:88000,
        26:9500, 27:4200, 28:3200, 29:18500, 30:45000, 31:28000, 32:52000, 33:67500,
        34:15500, 35:48000,
    }

    for year in range(2021, 2027):
        for month in range(1, 13):
            if year == 2026 and month > 3:
                break
            growth = 1 + 0.11 * (year - 2021)
            seasonal = _seasonal_sales(month)
            for cid in range(1, NUM_COMPANIES + 1):
                scale = _CO_SCALE[cid - 1] * _CO_INDUSTRY_REV[cid - 1]
                n = int(max(2, rng.gauss(12, 3.5) * scale * seasonal * 1.25 * 3.0))
                for _ in range(n):
                    cust = rng.randint(1, NUM_CUSTOMERS)
                    dept = rng.randint((cid - 1) * DEPTS_PER_COMPANY + 1, cid * DEPTS_PER_COMPANY)
                    day = rng.randint(1, 28)
                    odate = date(year, month, day)
                    ddate = odate + timedelta(days=rng.randint(5, 45))
                    status = _pick(statuses)
                    ptypes_list = ['SW', 'HW', 'SAAS', 'SVC', 'MSP', 'CONS']
                    weights = [18, 12, 28, 22, 18, 2]
                    ptype = _weighted_pick(ptypes_list, weights)
                    n_lines = rng.randint(1, 5)
                    subtotal = 0
                    so_lines = []
                    for ln in range(1, n_lines + 1):
                        prod_list = products_by_type[ptype]
                        pid = prod_list[rng.randint(0, len(prod_list) - 1)]
                        qty = rng.randint(1, 22) if ptype in ('SVC', 'HW', 'CONS') else rng.randint(1, 6)
                        up = prod_prices[pid] * growth * rng.uniform(0.88, 1.12)
                        up = round(up, 2)
                        disc = round(_pick([0, 0, 0, 5, 10, 15]), 2)
                        lt = round(qty * up * (1 - disc / 100), 2)
                        subtotal += lt
                        tax_jur = _pick([1, 5, 6, 8, 10, 12, 13, 14])
                        so_lines.append((solid, soid, ln, pid, None, qty, up, disc, lt, tax_jur))
                        solid += 1
                    disc_pct = _pick([0, 0, 0, 5, 10])
                    disc_amt = round(subtotal * disc_pct / 100, 2)
                    tax = round((subtotal - disc_amt) * rng.uniform(0.05, 0.19), 2)
                    total = round(subtotal - disc_amt + tax, 2)
                    ps = _pick(pay_statuses) if status != 'CANCELLED' else 'UNPAID'
                    sos.append((soid, f"SO-{soid:06d}", cust, cid, odate, ddate,
                                _pick(reps), dept, round(subtotal, 2), disc_pct,
                                disc_amt, tax, total, 'USD', status, ps, None))
                    sols.extend(so_lines)
                    soid += 1
    conn.executemany("INSERT INTO sales_orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", sos)
    conn.executemany("INSERT INTO sales_order_lines VALUES (?,?,?,?,?,?,?,?,?,?)", sols)
    logger.info(f"Sales orders: {len(sos)}, lines: {len(sols)}")


def _purchase_orders(conn):
    statuses = ['APPROVED','APPROVED','APPROVED','RECEIVED','CLOSED','DRAFT','CANCELLED']
    approvers = [fake.name() for _ in range(5)]
    pos = []
    pols = []
    poid = 1
    polid = 1
    exp_accts = [5100,5200,5300,5400,5500,6200,6210,6300,6400,6500,6700,6710,6800,6900]

    for year in range(2021, 2027):
        for month in range(1, 13):
            if year == 2026 and month > 3:
                break
            seas = _seasonal_expense(month)
            for cid in range(1, NUM_COMPANIES + 1):
                scale = _CO_SCALE[cid - 1] * seas
                n = int(max(2, rng.gauss(13, 4) * scale * 1.15 * 2.8))
                for _ in range(n):
                    vid = rng.randint(1, NUM_VENDORS)
                    dept = rng.randint((cid - 1) * DEPTS_PER_COMPANY + 1, cid * DEPTS_PER_COMPANY)
                    day = rng.randint(1, 28)
                    odate = date(year, month, day)
                    edd = odate + timedelta(days=rng.randint(7, 60))
                    status = _pick(statuses)
                    n_lines = rng.randint(1, 5)
                    subtotal = 0
                    po_lines = []
                    for ln in range(1, n_lines + 1):
                        desc = fake.bs()[:80]
                        qty = round(rng.uniform(1, 100), 2)
                        up = round(rng.gauss(5000, 3000), 2)
                        up = max(100, up)
                        lt = round(qty * up, 2)
                        subtotal += lt
                        cc = rng.randint((cid - 1) * DEPTS_PER_COMPANY + 1, cid * DEPTS_PER_COMPANY)
                        po_lines.append((polid, poid, ln, desc, qty, up, lt,
                                         _pick(exp_accts), cc))
                        polid += 1
                    tax = round(subtotal * rng.uniform(0, 0.20), 2)
                    total = round(subtotal + tax, 2)
                    appr = 'APPROVED' if status != 'DRAFT' else 'PENDING'
                    appr_by = _pick(approvers) if appr == 'APPROVED' else None
                    appr_dt = odate + timedelta(days=rng.randint(1,5)) if appr_by else None
                    pos.append((poid, f"PO-{poid:06d}", vid, cid, odate, edd,
                                fake.name(), dept, round(subtotal,2), tax, total,
                                'USD', status, appr, appr_by, appr_dt, None))
                    pols.extend(po_lines)
                    poid += 1
    conn.executemany("INSERT INTO purchase_orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", pos)
    conn.executemany("INSERT INTO purchase_order_lines VALUES (?,?,?,?,?,?,?,?,?)", pols)
    logger.info(f"Purchase orders: {len(pos)}, lines: {len(pols)}")


def _general_ledger(conn):
    logger.info("GL: building journal entries (batched inserts)...")
    rev_accts = [4110,4120,4130,4210,4220,4230,4240,4300,4400,4900,4910,4920]
    exp_accts = [5100,5200,5300,5400,5500,6100,6110,6120,6130,6140,6200,6210,
                 6220,6230,6300,6310,6320,6330,6400,6500,6510,6520,6600,6610,
                 6700,6710,6720,6800,6810,6900,7000,7100,7200,7300]
    sources = ['AP','AR','PAYROLL','MANUAL','DEPRECIATION','TAX','FX','IC','EXPENSE']
    posters = ['system','j.wilson','s.chen','m.garcia','auto_batch','k.patel',
               'r.taylor','l.anderson','n.okonkwo','h.park','y.nakamura']
    rev_descs = [
        'License revenue — enterprise renewal', 'SaaS MRR recognition — tier 2',
        'Professional services milestone', 'Managed services monthly fee',
        'Hardware shipment — distributor channel', 'Subscription uplift — annual commit',
        'Training delivery — public sector', 'Implementation services — phase 2',
        'Support & maintenance contract', 'Usage-based API revenue',
        'Consulting retainer — FinTech vertical', 'Nexus Meridian cross-sell bundle',
    ]
    exp_descs = [
        'Cloud infrastructure — compute & storage', 'Payroll accrual — monthly close',
        'Marketing programs — digital campaigns', 'Travel & entertainment — sales',
        'Professional fees — statutory audit', 'R&D materials — lab operations',
        'Facilities rent — regional HQ', 'Software licenses — engineering toolchain',
        'Insurance renewal — general liability', 'Telecom & network services',
        'Freight & logistics — inbound materials', 'Employee benefits — health plan',
        'Depreciation — machinery & tooling', 'Cybersecurity monitoring retainer',
        'Legal counsel — contract review', 'Utilities — manufacturing plant',
    ]
    _GL_SQL = (
        "INSERT INTO general_ledger VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    )
    _BATCH = 28000
    batch = []
    total_gl = 0
    eid = 1
    jnum = 10000

    def _flush_gl():
        nonlocal total_gl
        if not batch:
            return
        conn.executemany(_GL_SQL, batch)
        total_gl += len(batch)
        batch.clear()

    for year in range(2021, 2027):
        for month in range(1, 13):
            if year == 2026 and month > 3:
                break
            period_id = (year - 2020) * 12 + month
            ms = date(year, month, 1)
            me = date(year, month+1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
            dim = (me - ms).days + 1
            seasonal = _seasonal_sales(month)
            exp_seas = _seasonal_expense(month)
            growth = 1 + 0.095 * (year - 2021)

            for cid in range(1, NUM_COMPANIES + 1):
                cs = _CO_SCALE[cid - 1] * max(0.35, _CO_INDUSTRY_REV[cid - 1])
                # Revenue entries (means tuned for volume + realism)
                for _ in range(int(max(1, rng.gauss(72, 11) * cs * seasonal))):
                    jnum += 1
                    day = rng.randint(1, dim)
                    ed = date(year, month, min(day, dim))
                    acct = _pick(rev_accts)
                    base = rng.gauss(52000, 19000) * seasonal * growth * math.sqrt(max(0.08, cs))
                    amt = round(max(800, base), 2)
                    dept = rng.randint((cid - 1) * DEPTS_PER_COMPANY + 1, cid * DEPTS_PER_COMPANY)
                    cc = rng.randint((cid - 1) * DEPTS_PER_COMPANY + 1, cid * DEPTS_PER_COMPANY)
                    rd = _pick(rev_descs)
                    batch.append((eid, f"JV-{jnum}", ed, period_id, 1110, dept, cc,
                                  cid, amt, 0, 'USD', rd, 'AR', None,
                                  None, _pick(posters), None))
                    eid += 1
                    batch.append((eid, f"JV-{jnum}", ed, period_id, acct, dept, cc,
                                  cid, 0, amt, 'USD', rd, 'AR', None,
                                  None, _pick(posters), None))
                    eid += 1
                    if len(batch) >= _BATCH:
                        _flush_gl()
                # Expense entries
                for _ in range(int(max(1, rng.gauss(92, 13) * cs * exp_seas))):
                    jnum += 1
                    day = rng.randint(1, dim)
                    ed = date(year, month, min(day, dim))
                    acct = _pick(exp_accts)
                    base = rng.gauss(26500, 12500) * growth * math.sqrt(max(0.08, cs))
                    amt = round(max(450, base), 2)
                    dept = rng.randint((cid - 1) * DEPTS_PER_COMPANY + 1, cid * DEPTS_PER_COMPANY)
                    cc = rng.randint((cid - 1) * DEPTS_PER_COMPANY + 1, cid * DEPTS_PER_COMPANY)
                    src = _pick(sources)
                    xd = _pick(exp_descs)
                    batch.append((eid, f"JV-{jnum}", ed, period_id, acct, dept, cc,
                                  cid, amt, 0, 'USD', xd, src, None,
                                  None, _pick(posters), None))
                    eid += 1
                    batch.append((eid, f"JV-{jnum}", ed, period_id, 1110, dept, cc,
                                  cid, 0, amt, 'USD', f"{xd} — cash disbursement", src, None,
                                  None, _pick(posters), None))
                    eid += 1
                    if len(batch) >= _BATCH:
                        _flush_gl()
    _flush_gl()
    logger.info(f"GL entries: {total_gl}")


def _accounts_payable(conn):
    statuses = ['PAID','PAID','PAID','PENDING','OVERDUE','PARTIAL']
    methods = ['WIRE','ACH','CHECK','WIRE','ACH']
    exp_accts = [5100,5200,5400,6200,6300,6500,6700,6800]
    ap_descs = [
        'Vendor invoice — cloud services period', 'Annual support renewal',
        'Raw materials shipment — lot release', 'Professional services — milestone 3',
        'Logistics charges — inbound freight', 'Marketing spend — campaign invoice',
        'Contract manufacturing — build slot', 'Utilities — industrial meter read',
        'Temporary labor — peak season', 'Equipment lease — monthly schedule',
    ]
    aps = []
    apid = 1
    for year in range(2021, 2027):
        for month in range(1, 13):
            if year == 2026 and month > 3: break
            seas = _seasonal_expense(month)
            for cid in range(1, NUM_COMPANIES + 1):
                scale = _CO_SCALE[cid - 1] * seas
                for _ in range(int(max(1, rng.gauss(32, 8) * scale * 1.85))):
                    vid = rng.randint(1, NUM_VENDORS)
                    day = rng.randint(1, 28)
                    idate = date(year, month, day)
                    terms = _pick([15,30,30,45,60])
                    due = idate + timedelta(days=terms)
                    amt = round(max(500, rng.gauss(17500, 9200)), 2)
                    tax = round(amt * _pick([0,0.05,0.10,0.18,0.20]),2)
                    total = round(amt + tax, 2)
                    status = _pick(statuses)
                    pd_date = None; pd_amt = None; pd_method = None
                    if status == 'PAID':
                        pd_date = idate + timedelta(days=rng.randint(3, terms))
                        pd_amt = total; pd_method = _pick(methods)
                    elif status == 'PARTIAL':
                        pd_date = idate + timedelta(days=rng.randint(5, terms))
                        pd_amt = round(total * rng.uniform(0.3, 0.7), 2)
                        pd_method = _pick(methods)
                    dept = rng.randint((cid - 1) * DEPTS_PER_COMPANY + 1, cid * DEPTS_PER_COMPANY)
                    poid = rng.randint(1, max(1, apid//2))
                    aps.append((apid, f"INV-AP-{apid:07d}", vid, cid, poid,
                                idate, due, amt, tax, total, 'USD', status,
                                pd_date, pd_amt, pd_method, dept,
                                _pick(exp_accts), _pick(ap_descs), True))
                    apid += 1
    conn.executemany(
        "INSERT INTO accounts_payable VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", aps)
    logger.info(f"AP invoices: {len(aps)}")


def _accounts_receivable(conn):
    statuses = ['COLLECTED','COLLECTED','COLLECTED','OUTSTANDING','OVERDUE','PARTIAL']
    methods = ['WIRE','ACH','CREDIT_CARD','WIRE','ACH']
    reps = [fake.name() for _ in range(12)]
    ar_descs = [
        'Customer invoice — product shipment', 'SaaS billing — quarterly true-up',
        'Services milestone billing', 'Hardware & license bundle',
        'Support renewal — enterprise tier', 'Implementation balance due',
        'Usage overage — API platform', 'Training & certification fees',
    ]
    ars = []
    arid = 1
    for year in range(2021, 2027):
        for month in range(1, 13):
            if year == 2026 and month > 3: break
            seasonal = _seasonal_sales(month)
            for cid in range(1, NUM_COMPANIES + 1):
                scale = _CO_SCALE[cid - 1] * _CO_INDUSTRY_REV[cid - 1] * seasonal
                for _ in range(int(max(1, rng.gauss(24, 6) * scale * 1.85))):
                    custid = rng.randint(1, NUM_CUSTOMERS)
                    day = rng.randint(1, 28)
                    idate = date(year, month, day)
                    terms = _pick([15,30,45,60])
                    due = idate + timedelta(days=terms)
                    amt = round(max(1800, rng.gauss(48500, 26500)), 2)
                    tax = round(amt * _pick([0,0.05,0.10,0.18]),2)
                    total = round(amt + tax, 2)
                    status = _pick(statuses)
                    pd_date = None; pd_amt = None; pd_method = None
                    dunning = 0
                    if status == 'COLLECTED':
                        pd_date = idate + timedelta(days=rng.randint(5, terms+15))
                        pd_amt = total; pd_method = _pick(methods)
                    elif status == 'PARTIAL':
                        pd_date = idate + timedelta(days=rng.randint(10, terms))
                        pd_amt = round(total * rng.uniform(0.4, 0.8), 2)
                        pd_method = _pick(methods); dunning = 1
                    elif status == 'OVERDUE':
                        dunning = rng.randint(1, 3)
                    soid = rng.randint(1, max(1, arid))
                    ars.append((arid, f"INV-AR-{arid:07d}", custid, cid, soid,
                                idate, due, amt, tax, total, 'USD', status,
                                pd_date, pd_amt, pd_method, _pick(reps),
                                _pick(ar_descs), dunning))
                    arid += 1
    conn.executemany(
        "INSERT INTO accounts_receivable VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", ars)
    logger.info(f"AR invoices: {len(ars)}")


def _payment_transactions(conn):
    methods = ['WIRE','ACH','CHECK','CREDIT_CARD','DIRECT_DEBIT']
    txns = []
    pid = 1
    for year in range(2021, 2027):
        for month in range(1, 13):
            if year == 2026 and month > 3: break
            for cid in range(1, NUM_COMPANIES + 1):
                scale = _CO_SCALE[cid - 1]
                for _ in range(int(max(1, rng.gauss(38, 9) * scale * 1.85))):
                    day = rng.randint(1, 28)
                    pdate = date(year, month, day)
                    ptype = _pick(['OUTGOING','OUTGOING','INCOMING','INCOMING','INCOMING'])
                    stype = 'AP' if ptype == 'OUTGOING' else 'AR'
                    sid = rng.randint(1, max(1, pid))
                    ba = rng.randint(1, NUM_BANK_ACCOUNTS)
                    amt = round(max(500, rng.gauss(24200, 14800) * math.sqrt(scale)), 2)
                    fx = round(rng.uniform(0.95, 1.05), 6) if rng.random() < 0.3 else 1.0
                    status = _pick(['COMPLETED','COMPLETED','COMPLETED','PENDING','CLEARED'])
                    cd = pdate + timedelta(days=rng.randint(1,5)) if status == 'CLEARED' else None
                    txns.append((pid, f"PAY-{pid:07d}", pdate, ptype, stype, sid,
                                 ba, amt, 'USD', fx, _pick(methods), status, cd, cid))
                    pid += 1
    conn.executemany(
        "INSERT INTO payment_transactions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", txns)
    logger.info(f"Payment transactions: {len(txns)}")


def _fixed_assets(conn):
    classes = ['Buildings','Vehicles','IT Equipment','Machinery','Furniture',
               'Software','Leasehold Improvements']
    assets = []
    fa_w = [6, 14, 11, 12, 10, 7, 13, 8, 6, 7, 4, 6]
    for aid in range(1, 851):
        cid = _weighted_pick(range(1, NUM_COMPANIES + 1), fa_w)
        dept = rng.randint((cid - 1) * DEPTS_PER_COMPANY + 1, cid * DEPTS_PER_COMPANY)
        aclass = _pick(classes)
        cost = round(rng.gauss(50000, 30000), 2)
        if aclass == 'Buildings': cost *= 20
        elif aclass == 'Vehicles': cost *= 1.5
        cost = max(5000, cost)
        life = {'Buildings':360,'Vehicles':60,'IT Equipment':36,'Machinery':120,
                'Furniture':84,'Software':36,'Leasehold Improvements':120}[aclass]
        salvage = round(cost * rng.uniform(0.05, 0.15), 2)
        py = rng.randint(2015, 2025)
        pdate = date(py, rng.randint(1,12), rng.randint(1,28))
        months_in_service = (date(2026,3,28) - pdate).days // 30
        monthly_dep = (cost - salvage) / life
        accum = round(min(cost - salvage, monthly_dep * months_in_service), 2)
        nbv = round(cost - accum, 2)
        status = 'ACTIVE'
        disp_date = None; disp_proc = None
        if rng.random() < 0.08:
            status = 'DISPOSED'
            disp_date = pdate + timedelta(days=rng.randint(365, 2000))
            disp_proc = round(nbv * rng.uniform(0.3, 0.8), 2)
        assets.append((aid, f"FA-{aid:05d}", f"{aclass} - {fake.word().title()} {aid}",
                        aclass, cid, dept, pdate, pdate + timedelta(days=rng.randint(1,30)),
                        cost, salvage, life, 'STRAIGHT_LINE', accum, nbv,
                        disp_date, disp_proc, status, 1520, 6600,
                        fake.city(), f"SN-{aid:06d}"))
    conn.executemany("INSERT INTO fixed_assets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", assets)
    logger.info(f"Fixed assets: {len(assets)}")


def _budgets(conn):
    budget_accts = [
        4110, 4120, 4130, 4210, 4220, 4230, 4300, 4400,
        5100, 5200, 6100, 6200, 6300, 6400, 6500, 6700, 6800, 6900,
    ]
    budgets = []
    bid = 1
    for year in range(2021, 2027):
        for month in range(1, 13):
            if year == 2026 and month > 3: break
            pid = (year - 2020) * 12 + month
            for cid in range(1, NUM_COMPANIES + 1):
                scale = _CO_SCALE[cid - 1]
                for dept_off in range(12):
                    dept = (cid - 1) * DEPTS_PER_COMPANY + dept_off + 1
                    for acct in _safe_sample(budget_accts, rng.randint(10, min(16, len(budget_accts)))):
                        budgeted = round(max(5000, rng.gauss(90000, 35000) * scale), 2)
                        actual = round(budgeted * rng.gauss(0.95, 0.12), 2)
                        forecast = round(budgeted * rng.gauss(1.0, 0.08), 2)
                        var = round(budgeted - actual, 2)
                        budgets.append((bid, year, pid, dept, acct, cid, 'APPROVED',
                                        budgeted, actual, forecast, var, 'USD', None))
                        bid += 1
    conn.executemany("INSERT INTO budgets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", budgets)
    logger.info(f"Budget entries: {len(budgets)}")


def _projects(conn):
    proj_types = ['INTERNAL','CLIENT','R&D','INFRASTRUCTURE','COMPLIANCE']
    statuses = ['ACTIVE','ACTIVE','ACTIVE','COMPLETED','ON_HOLD','CANCELLED']
    projects = []
    pj_w = [5, 14, 11, 10, 9, 8, 12, 8, 6, 8, 5, 7]
    for pid in range(1, 451):
        cid = _weighted_pick(range(1, NUM_COMPANIES + 1), pj_w)
        dept = rng.randint((cid - 1) * DEPTS_PER_COMPANY + 1, cid * DEPTS_PER_COMPANY)
        custid = rng.randint(1, NUM_CUSTOMERS) if rng.random() < 0.6 else None
        sy = rng.randint(2022, 2025)
        start = date(sy, rng.randint(1,12), rng.randint(1,28))
        end = start + timedelta(days=rng.randint(60, 730))
        budget = round(rng.gauss(500000, 300000), 2)
        budget = max(50000, budget)
        status = _pick(statuses)
        comp = 100.0 if status == 'COMPLETED' else round(rng.uniform(5, 95), 2)
        actual = round(budget * comp / 100 * rng.uniform(0.8, 1.2), 2)
        rev = round(budget * rng.uniform(0.3, 1.5), 2) if custid else 0
        projects.append((pid, f"PRJ-{pid:04d}", f"Project {fake.catch_phrase()[:50]}",
                         cid, dept, fake.name(), custid, start,
                         end if status!='ACTIVE' else None, budget, actual, rev,
                         status, _pick(proj_types), comp))
    conn.executemany("INSERT INTO projects VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", projects)
    logger.info(f"Projects: {len(projects)}")


def _expense_claims(conn):
    categories = ['Travel','Meals','Transportation','Accommodation',
                  'Office Supplies','Training','Client Entertainment','Miscellaneous',
                  'Equipment','Conference Fees','Visa & Immigration','Wellness']
    statuses = ['APPROVED','APPROVED','APPROVED','SUBMITTED','REJECTED','REIMBURSED']
    claims = []
    clid = 1
    ec_w = [6, 14, 11, 10, 9, 8, 12, 8, 6, 8, 5, 7]
    for year in range(2022, 2027):
        for month in range(1, 13):
            if year == 2026 and month > 3: break
            for _ in range(rng.randint(240, 480)):
                eid = rng.randint(1, NUM_EMPLOYEES)
                cid = _weighted_pick(range(1, NUM_COMPANIES + 1), ec_w)
                sdate = date(year, month, rng.randint(1,28))
                amt = round(max(50, rng.gauss(800, 500)), 2)
                status = _pick(statuses)
                appr_date = sdate + timedelta(days=rng.randint(1,14)) if status != 'SUBMITTED' else None
                reimb = sdate + timedelta(days=rng.randint(14,45)) if status == 'REIMBURSED' else None
                proj = rng.randint(1, 450) if rng.random() < 0.4 else None
                cat = _pick(categories)
                gl = _pick([6400,6500,6800,6300])
                claims.append((clid, f"EXP-{clid:06d}", eid, cid, sdate, appr_date,
                                fake.name() if appr_date else None, amt, 'USD',
                                status, cat, f"{cat} expense claim",
                                rng.randint(1, 5), gl, proj, reimb))
                clid += 1
    conn.executemany("INSERT INTO expense_claims VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", claims)
    logger.info(f"Expense claims: {len(claims)}")


def _intercompany(conn):
    types = ['MANAGEMENT_FEE','COST_SHARING','IP_ROYALTY','LOAN','DIVIDEND','SERVICE_CHARGE']
    ics = []
    icid = 1
    for year in range(2022, 2027):
        for month in range(1, 13):
            if year == 2026 and month > 3: break
            for _ in range(rng.randint(28, 62)):
                fc = rng.randint(1, NUM_COMPANIES)
                tc = rng.randint(1, NUM_COMPANIES)
                while tc == fc: tc = rng.randint(1, NUM_COMPANIES)
                tdate = date(year, month, rng.randint(1, 28))
                amt = round(max(10000, rng.gauss(200000, 100000)), 2)
                status = _pick(['COMPLETED','COMPLETED','PENDING','ELIMINATED'])
                elim = 'ELIMINATED' if status == 'ELIMINATED' else 'NOT_ELIMINATED'
                ics.append((icid, f"IC-{icid:06d}", fc, tc, tdate, amt, 'USD',
                            f"IC transaction", status, _pick(types),
                            1230, 2130, elim))
                icid += 1
    conn.executemany(
        "INSERT INTO intercompany_transactions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", ics)
    logger.info(f"Intercompany txns: {len(ics)}")


def _audit_log(conn):
    actions = ['INSERT','UPDATE','UPDATE','UPDATE','DELETE','VIEW','EXPORT','APPROVE']
    tables = ['general_ledger','accounts_payable','accounts_receivable','budgets',
              'sales_orders','purchase_orders','employees','payment_transactions']
    users = [fake.user_name() for _ in range(24)]
    logs = []
    logid = 1
    for year in range(2023, 2027):
        for month in range(1, 13):
            if year == 2026 and month > 3: break
            for _ in range(rng.randint(5200, 10200)):
                day = rng.randint(1, 28)
                ts = f"{year}-{month:02d}-{day:02d} {rng.randint(8,18):02d}:{rng.randint(0,59):02d}:{rng.randint(0,59):02d}"
                cid = rng.randint(1, NUM_COMPANIES)
                logs.append((logid, ts, _pick(users), _pick(actions),
                             _pick(tables), rng.randint(1, 80000),
                             None, None, f"10.{rng.randint(1,255)}.{rng.randint(1,255)}.{rng.randint(1,255)}", cid))
                logid += 1
    conn.executemany("INSERT INTO audit_log VALUES (?,?,?,?,?,?,?,?,?,?)", logs)
    logger.info(f"Audit log entries: {len(logs)}")
