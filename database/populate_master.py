"""
Industrial-Grade Financial DB — Data Population (Part 1: Master Data)
=====================================================================
Populates: companies, departments, cost_centers, chart_of_accounts,
fiscal_periods, employees, vendors, customers, bank_accounts,
products, tax_jurisdictions
"""
import random as _rmod
import logging
from datetime import date, timedelta
from faker import Faker

fake = Faker()
Faker.seed(42)
rng = _rmod.Random(42)

# ── Fix Faker v40 monkey-patch ──────────────────────────────────────────────
# Faker v40 on Python 3.11 replaces random.Random.choice with a version that
# returns None.  Restore the original CPython implementation at the CLASS level.
def _fixed_choice(self, seq):
    if not seq:
        raise IndexError('Cannot choose from an empty sequence')
    return seq[self._randbelow(len(seq))]

_rmod.Random.choice = _fixed_choice
# ────────────────────────────────────────────────────────────────────────────

def _pick(lst):
    return lst[rng.randint(0, len(lst)-1)]

def _weighted_pick(population, weights):
    """Safe weighted selection using rng.random() — replaces rng.choices()."""
    total = sum(weights)
    r = rng.random() * total
    cumulative = 0
    for item, w in zip(population, weights):
        cumulative += w
        if r <= cumulative:
            return item
    return population[-1]

logger = logging.getLogger(__name__)


def populate_master_data(conn):
    """Populate all reference/master data tables."""
    _companies(conn)
    _departments(conn)
    _cost_centers(conn)
    _chart_of_accounts(conn)
    _fiscal_periods(conn)
    _employees(conn)
    _vendors(conn)
    _customers(conn)
    _bank_accounts(conn)
    _products(conn)
    _tax_jurisdictions(conn)
    logger.info("Master data populated")


def _companies(conn):
    # 12 entities under one diversified holding group — six industries represented twice+
    data = [
        (1,'NXM-HQ','Nexus Meridian Group Inc.',None,'USA','USD','2004-02-18','US-77-8899001','Diversified Holding',980000000),
        (2,'NXM-FT','CrimsonWave Financial Technologies LLC',1,'USA','USD','2007-09-12','US-44-2211009','FinTech',425000000),
        (3,'NXM-BT','HelixBio Therapeutics GmbH',1,'DEU','EUR','2009-11-03','DE-VAT-778812','BioTechnology',188000000),
        (4,'NXM-MF','Sterling Forge Manufacturing Ltd',1,'GBR','GBP','2011-05-22','GB-VAT-445566','Manufacturing',135000000),
        (5,'NXM-EN','VertexGrid Energy Systems Inc.',1,'USA','USD','2013-01-30','US-33-9988776','Energy',122000000),
        (6,'NXM-RT','CobaltStream Retail Solutions Pvt Ltd',1,'IND','INR','2014-08-14','IN-CIN-L99887','Retail Technology',62000000),
        (7,'NXM-SC','Pacific Ridge Semiconductor KK',1,'JPN','JPY','2015-04-07','JP-TAX-554433','Semiconductor',205000000),
        (8,'NXM-MT','HarborLight Medical Devices Pte Ltd',1,'SGP','SGD','2016-10-19','SG-UEN-201644','MedTech',78000000),
        (9,'NXM-IN','GranitePeak Industrial Automation Ltda',1,'BRA','BRL','2017-02-28','BR-CNPJ-77821','Industrial Automation',44000000),
        (10,'NXM-TC','Silverline Media & Telecom ULC',1,'CAN','CAD','2018-06-11','CA-BN-8877665','Media & Telecom',71000000),
        (11,'NXM-AG','Emerald Fields AgriTech Pty Ltd',1,'AUS','AUD','2019-03-25','AU-ABN-112233445','AgriTech',36000000),
        (12,'NXM-LOG','Aurora Continental Logistics LLC',1,'USA','USD','2020-11-09','US-55-6677889','Logistics',91000000),
    ]
    conn.executemany("INSERT INTO companies VALUES (?,?,?,?,?,?,?,?,?,?,TRUE)", data)


def _departments(conn):
    dept_templates = [
        ('FIN','Finance & Accounting'),('SAL','Sales'),('MKT','Marketing'),
        ('OPS','Operations'),('HRD','Human Resources'),('ITS','IT & Engineering'),
        ('LEG','Legal & Compliance'),('RND','Research & Development'),
        ('PRO','Procurement & Supply Chain'),('CSR','Customer Success'),
        ('QAT','Quality Assurance'),('EXE','Executive Office'),
    ]
    managers = [fake.name() for _ in range(12)]
    depts = []
    did = 1
    for cid in range(1, 13):
        for i, (code, name) in enumerate(dept_templates):
            parent = None
            if cid > 1 and code in ('FIN','EXE'):
                parent = 1
            depts.append((did, cid, f"{code}-{cid}", name, parent,
                          managers[i], f"BU-{cid}-{code}", True))
            did += 1
    conn.executemany("INSERT INTO departments VALUES (?,?,?,?,?,?,?,?)", depts)


def _cost_centers(conn):
    cc_names = [
        ('CC-ADM','General Admin'),('CC-MKT','Marketing Ops'),('CC-ENG','Engineering'),
        ('CC-INF','Infrastructure'),('CC-FAC','Facilities'),('CC-TRV','Travel'),
        ('CC-TRN','Training'),('CC-PRJ','Project Delivery'),('CC-SUP','Customer Support'),
        ('CC-SEC','Security'),('CC-DAT','Data Analytics'),('CC-CLD','Cloud Ops'),
    ]
    ccs = []
    ccid = 1
    for cid in range(1, 13):
        for code, name in cc_names:
            dept = rng.randint((cid-1)*12+1, cid*12)
            alloc = round(rng.uniform(50, 100), 2)
            ccs.append((ccid, f"{code}-{cid}", f"{name} ({cid})", dept, cid, alloc, True))
            ccid += 1
    conn.executemany("INSERT INTO cost_centers VALUES (?,?,?,?,?,?,?)", ccs)


def _chart_of_accounts(conn):
    accounts = [
        # ASSETS 1xxx
        (1000,'1000','Total Assets','ASSET','Balance Sheet',None,True,'DEBIT'),
        (1100,'1100','Cash & Equivalents','ASSET','Current Assets',1000,True,'DEBIT'),
        (1110,'1110','Operating Cash','ASSET','Current Assets',1100,False,'DEBIT'),
        (1120,'1120','Savings Account','ASSET','Current Assets',1100,False,'DEBIT'),
        (1130,'1130','Petty Cash','ASSET','Current Assets',1100,False,'DEBIT'),
        (1140,'1140','Short-term Investments','ASSET','Current Assets',1100,False,'DEBIT'),
        (1200,'1200','Accounts Receivable','ASSET','Current Assets',1000,True,'DEBIT'),
        (1210,'1210','Trade Receivables','ASSET','Current Assets',1200,False,'DEBIT'),
        (1220,'1220','Allowance Doubtful','ASSET','Current Assets',1200,False,'CREDIT'),
        (1230,'1230','Intercompany Receivable','ASSET','Current Assets',1200,False,'DEBIT'),
        (1300,'1300','Inventory','ASSET','Current Assets',1000,True,'DEBIT'),
        (1310,'1310','Raw Materials','ASSET','Current Assets',1300,False,'DEBIT'),
        (1320,'1320','Work in Progress','ASSET','Current Assets',1300,False,'DEBIT'),
        (1330,'1330','Finished Goods','ASSET','Current Assets',1300,False,'DEBIT'),
        (1400,'1400','Prepaid Expenses','ASSET','Current Assets',1000,False,'DEBIT'),
        (1410,'1410','Prepaid Insurance','ASSET','Current Assets',1000,False,'DEBIT'),
        (1420,'1420','Prepaid Rent','ASSET','Current Assets',1000,False,'DEBIT'),
        (1500,'1500','Fixed Assets','ASSET','Non-Current',1000,True,'DEBIT'),
        (1510,'1510','Land & Buildings','ASSET','Non-Current',1500,False,'DEBIT'),
        (1520,'1520','Equipment & Machinery','ASSET','Non-Current',1500,False,'DEBIT'),
        (1530,'1530','Vehicles','ASSET','Non-Current',1500,False,'DEBIT'),
        (1540,'1540','IT Equipment','ASSET','Non-Current',1500,False,'DEBIT'),
        (1550,'1550','Furniture & Fixtures','ASSET','Non-Current',1500,False,'DEBIT'),
        (1560,'1560','Accum Depreciation','ASSET','Non-Current',1500,False,'CREDIT'),
        (1600,'1600','Intangible Assets','ASSET','Non-Current',1000,True,'DEBIT'),
        (1610,'1610','Goodwill','ASSET','Non-Current',1600,False,'DEBIT'),
        (1620,'1620','Patents & IP','ASSET','Non-Current',1600,False,'DEBIT'),
        (1630,'1630','Software Licenses','ASSET','Non-Current',1600,False,'DEBIT'),
        # LIABILITIES 2xxx
        (2000,'2000','Total Liabilities','LIABILITY','Balance Sheet',None,True,'CREDIT'),
        (2100,'2100','Accounts Payable','LIABILITY','Current',2000,True,'CREDIT'),
        (2110,'2110','Trade Payables','LIABILITY','Current',2100,False,'CREDIT'),
        (2120,'2120','Accrued Expenses','LIABILITY','Current',2100,False,'CREDIT'),
        (2130,'2130','Intercompany Payable','LIABILITY','Current',2100,False,'CREDIT'),
        (2200,'2200','Short-term Loans','LIABILITY','Current',2000,False,'CREDIT'),
        (2300,'2300','Tax Payable','LIABILITY','Current',2000,True,'CREDIT'),
        (2310,'2310','Income Tax','LIABILITY','Current',2300,False,'CREDIT'),
        (2320,'2320','Sales Tax/VAT','LIABILITY','Current',2300,False,'CREDIT'),
        (2330,'2330','Payroll Tax','LIABILITY','Current',2300,False,'CREDIT'),
        (2400,'2400','Long-term Debt','LIABILITY','Non-Current',2000,False,'CREDIT'),
        (2410,'2410','Mortgage Payable','LIABILITY','Non-Current',2000,False,'CREDIT'),
        (2420,'2420','Bonds Payable','LIABILITY','Non-Current',2000,False,'CREDIT'),
        (2500,'2500','Deferred Revenue','LIABILITY','Current',2000,False,'CREDIT'),
        (2600,'2600','Employee Benefits Payable','LIABILITY','Current',2000,False,'CREDIT'),
        # EQUITY 3xxx
        (3000,'3000','Total Equity','EQUITY','Balance Sheet',None,True,'CREDIT'),
        (3100,'3100','Common Stock','EQUITY','Shareholders',3000,False,'CREDIT'),
        (3200,'3200','Retained Earnings','EQUITY','Shareholders',3000,False,'CREDIT'),
        (3300,'3300','Current Year P&L','EQUITY','Shareholders',3000,False,'CREDIT'),
        (3400,'3400','Treasury Stock','EQUITY','Shareholders',3000,False,'DEBIT'),
        (3500,'3500','Other Comprehensive Income','EQUITY','Shareholders',3000,False,'CREDIT'),
        # REVENUE 4xxx
        (4000,'4000','Total Revenue','REVENUE','Income Statement',None,True,'CREDIT'),
        (4100,'4100','Product Revenue','REVENUE','Operating',4000,True,'CREDIT'),
        (4110,'4110','Software License','REVENUE','Operating',4100,False,'CREDIT'),
        (4120,'4120','Hardware Sales','REVENUE','Operating',4100,False,'CREDIT'),
        (4130,'4130','SaaS Revenue','REVENUE','Operating',4100,False,'CREDIT'),
        (4200,'4200','Service Revenue','REVENUE','Operating',4000,True,'CREDIT'),
        (4210,'4210','Consulting','REVENUE','Operating',4200,False,'CREDIT'),
        (4220,'4220','Support & Maintenance','REVENUE','Operating',4200,False,'CREDIT'),
        (4230,'4230','Training','REVENUE','Operating',4200,False,'CREDIT'),
        (4240,'4240','Implementation','REVENUE','Operating',4200,False,'CREDIT'),
        (4300,'4300','Subscription Revenue','REVENUE','Operating',4000,False,'CREDIT'),
        (4400,'4400','Managed Services','REVENUE','Operating',4000,False,'CREDIT'),
        (4900,'4900','Other Income','REVENUE','Non-Operating',4000,False,'CREDIT'),
        (4910,'4910','Interest Income','REVENUE','Non-Operating',4000,False,'CREDIT'),
        (4920,'4920','FX Gains','REVENUE','Non-Operating',4000,False,'CREDIT'),
        # EXPENSES 5xxx-7xxx
        (5000,'5000','Cost of Revenue','EXPENSE','Income Statement',None,True,'DEBIT'),
        (5100,'5100','Direct Materials','EXPENSE','COGS',5000,False,'DEBIT'),
        (5200,'5200','Direct Labor','EXPENSE','COGS',5000,False,'DEBIT'),
        (5300,'5300','Manufacturing OH','EXPENSE','COGS',5000,False,'DEBIT'),
        (5400,'5400','Hosting & Infrastructure','EXPENSE','COGS',5000,False,'DEBIT'),
        (5500,'5500','Third-party Licenses','EXPENSE','COGS',5000,False,'DEBIT'),
        (6000,'6000','Operating Expenses','EXPENSE','Income Statement',None,True,'DEBIT'),
        (6100,'6100','Salaries & Wages','EXPENSE','Personnel',6000,False,'DEBIT'),
        (6110,'6110','Employee Benefits','EXPENSE','Personnel',6000,False,'DEBIT'),
        (6120,'6120','Payroll Taxes','EXPENSE','Personnel',6000,False,'DEBIT'),
        (6130,'6130','Stock Compensation','EXPENSE','Personnel',6000,False,'DEBIT'),
        (6140,'6140','Contractor Costs','EXPENSE','Personnel',6000,False,'DEBIT'),
        (6200,'6200','Rent & Facilities','EXPENSE','Overhead',6000,False,'DEBIT'),
        (6210,'6210','Utilities','EXPENSE','Overhead',6000,False,'DEBIT'),
        (6220,'6220','Insurance','EXPENSE','Overhead',6000,False,'DEBIT'),
        (6230,'6230','Maintenance','EXPENSE','Overhead',6000,False,'DEBIT'),
        (6300,'6300','Marketing & Advertising','EXPENSE','Sales & Marketing',6000,False,'DEBIT'),
        (6310,'6310','Sales Commissions','EXPENSE','Sales & Marketing',6000,False,'DEBIT'),
        (6320,'6320','Events & Conferences','EXPENSE','Sales & Marketing',6000,False,'DEBIT'),
        (6330,'6330','Digital Marketing','EXPENSE','Sales & Marketing',6000,False,'DEBIT'),
        (6400,'6400','Travel & Entertainment','EXPENSE','General',6000,False,'DEBIT'),
        (6500,'6500','Professional Services','EXPENSE','General',6000,False,'DEBIT'),
        (6510,'6510','Legal Fees','EXPENSE','General',6000,False,'DEBIT'),
        (6520,'6520','Audit Fees','EXPENSE','General',6000,False,'DEBIT'),
        (6600,'6600','Depreciation','EXPENSE','Non-Cash',6000,False,'DEBIT'),
        (6610,'6610','Amortization','EXPENSE','Non-Cash',6000,False,'DEBIT'),
        (6700,'6700','IT & Software','EXPENSE','Technology',6000,False,'DEBIT'),
        (6710,'6710','Cloud Services','EXPENSE','Technology',6000,False,'DEBIT'),
        (6720,'6720','Cybersecurity','EXPENSE','Technology',6000,False,'DEBIT'),
        (6800,'6800','Office Supplies','EXPENSE','General',6000,False,'DEBIT'),
        (6810,'6810','Telecommunications','EXPENSE','General',6000,False,'DEBIT'),
        (6900,'6900','R&D Expenses','EXPENSE','R&D',6000,False,'DEBIT'),
        (7000,'7000','Interest Expense','EXPENSE','Non-Operating',None,False,'DEBIT'),
        (7100,'7100','FX Loss','EXPENSE','Non-Operating',None,False,'DEBIT'),
        (7200,'7200','Income Tax','EXPENSE','Tax',None,False,'DEBIT'),
        (7300,'7300','Bad Debt Expense','EXPENSE','Non-Operating',None,False,'DEBIT'),
    ]
    conn.executemany("INSERT INTO chart_of_accounts VALUES (?,?,?,?,?,?,?,?,TRUE)", accounts)


def _fiscal_periods(conn):
    periods = []
    pid = 1
    for y in range(2020, 2027):
        for m in range(1, 13):
            q = (m - 1) // 3 + 1
            s = date(y, m, 1)
            e = date(y, m + 1, 1) - timedelta(days=1) if m < 12 else date(y, 12, 31)
            closed = y < 2026 or (y == 2026 and m < 3)
            periods.append((pid, y, q, m, s, e, closed))
            pid += 1
    conn.executemany("INSERT INTO fiscal_periods VALUES (?,?,?,?,?,?,?)", periods)


def _employees(conn):
    titles = ['Analyst','Sr Analyst','Manager','Sr Manager','Director','VP',
              'Associate','Consultant','Engineer','Sr Engineer','Specialist',
              'Team Lead','Architect','Principal','Fellow']
    levels = ['IC1','IC2','IC3','IC4','IC5','M1','M2','M3','M4','E1','E2']
    # Salary bands by region (annual, local currency) — medians roughly PPP-adjusted
    _REGION_SALARY = {
        'USD': (72000, 28000), 'EUR': (68000, 24000), 'GBP': (58000, 22000),
        'INR': (1450000, 520000), 'JPY': (9800000, 3200000), 'SGD': (98000, 32000),
        'BRL': (185000, 65000), 'CAD': (88000, 28000), 'AUD': (92000, 30000),
    }
    emps = []
    co_weights = [8, 14, 11, 9, 10, 7, 12, 8, 5, 6, 4, 6]  # sum 100 — HQ lean; ops entities larger
    currencies = ['USD','USD','EUR','GBP','USD','INR','JPY','SGD','BRL','CAD','AUD','USD']
    for eid in range(1, 801):
        fn, ln = fake.first_name(), fake.last_name()
        cid = _weighted_pick(range(1, 13), co_weights)
        dept = rng.randint((cid-1)*12+1, cid*12)
        cur = currencies[cid - 1]
        med, spread = _REGION_SALARY[cur]
        level = _pick(levels)
        lvl_idx = levels.index(level)
        skew = 0.75 + 0.045 * lvl_idx + (0.12 if lvl_idx >= 8 else 0)
        base = rng.gauss(med, spread) * skew
        bonus = round(rng.uniform(4, 22), 2)
        hy = rng.randint(2008, 2025)
        hm = rng.randint(1, 12)
        td = None
        active = True
        mgr = rng.randint(1, max(1, eid-1)) if eid > 5 else None
        if rng.random() < 0.075:
            td = f"{rng.randint(2023,2026)}-{rng.randint(1,12):02d}-{rng.randint(1,28):02d}"
            active = False
        floor = {'INR': 420000, 'JPY': 3800000, 'BRL': 48000}.get(cur, 32000)
        emps.append((eid, f"EMP-{eid:05d}", fn, ln,
                      f"{fn.lower()}.{ln.lower()}{eid}@nexusmeridian.group",
                      dept, _pick(titles), level,
                      f"{hy}-{hm:02d}-{rng.randint(1,28):02d}",
                      td, round(max(floor, base), 2), bonus, cur, mgr, active))
    conn.executemany("INSERT INTO employees VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", emps)


def _vendors(conn):
    vendor_list = [
        ('Nimbus Cloudworks LLC','USA','Cloud Infrastructure'),
        ('Stratosphere Compute Group','USA','Cloud Infrastructure'),
        ('CobaltGrid Hosting Ltd','GBR','Cloud Infrastructure'),
        ('Meridian ERP Partners','DEU','Enterprise Software'),
        ('VantageLedger Systems','USA','Financial Software'),
        ('Northwind CRM Labs','CAN','CRM'),
        ('Obsidian Data Fabric Inc','USA','Data Platform'),
        ('QuillStream Analytics','USA','Business Intelligence'),
        ('Harborline Integration Co','USA','Integration Services'),
        ('Redwood Cyber Defense','USA','Security'),
        ('Ironwatch Sentinel GmbH','DEU','Security'),
        ('BluePine Networks','USA','Networking'),
        ('TerraLink Logistics SA','CHE','Logistics'),
        ('Pacific Crown Freight','USA','Logistics'),
        ('Summit Office Solutions','USA','Facilities & Supplies'),
        ('GranitePeak Equipment Rentals','USA','Equipment'),
        ('Silverthread Legal Tech','USA','Legal Technology'),
        ('Aurora Payroll Services','USA','Payroll'),
        ('Evergreen Benefits Admin','USA','Benefits'),
        ('Cascade HR Systems','USA','HR Software'),
        ('VertexGrid Utilities Co','USA','Utilities'),
        ('CrystalWave Telecom','GBR','Telecommunications'),
        ('HelixBio Lab Supplies','DEU','Laboratory Supplies'),
        ('Sterling Metals Trading','USA','Raw Materials'),
        ('Monsoon Freight Lines','IND','Logistics'),
        ('Lotus Ridge Software','SGP','Software'),
        ('Fjord Analytics AS','NOR','Analytics'),
        ('Copperline Audit Group','AUS','Audit'),
        ('Beacon Hill Consulting','USA','Consulting'),
        ('Riviera Strategy Partners','FRA','Consulting'),
        ('Oakridge Insurance Brokers','USA','Insurance'),
        ('Driftwood Real Estate Mgmt','USA','Real Estate'),
        ('CrimsonForge Manufacturing','USA','Contract Manufacturing'),
        ('PolarPrint 3D Systems','NLD','Hardware'),
        ('NimbusEdge IoT Devices','ISR','Hardware'),
        ('VelvetStream Media Tools','SWE','Media Software'),
        ('Torchlight Training Academy','USA','Training'),
        ('Marigold Catering Collective','USA','Facilities'),
        ('Saffron Travel Desk','ARE','Travel Services'),
        ('Keystone Compliance Auditors','GBR','Compliance'),
        ('Lighthouse Records Mgmt','USA','Document Storage'),
        ('Blackwood Marketing Studio','USA','Marketing Services'),
        ('Peregrine Research Panel','USA','Market Research'),
        ('Silverline Parts Depot','MEX','Spare Parts'),
        ('CoralPay Processing','USA','Payments'),
        ('HarborPoint Waste Solutions','USA','Waste & Recycling'),
        ('NorthStar Energy Brokers','USA','Energy Procurement'),
        ('Emerald Fields Seed Supply','BRA','Agricultural Supplies'),
        ('Tundra Cold Chain','CAN','Cold Storage'),
        ('Alpine Robotics Integrators','CHE','Automation'),
        ('Sunrise Clinical Trials','USA','Clinical Services'),
        ('Moonrise Creative Agency','KOR','Creative Services'),
        ('Riverstone Water Systems','AUS','Industrial Services'),
        ('Goldcrest Treasury Services','LUX','Treasury'),
        ('Indigo Fleet Leasing','USA','Fleet'),
        ('SlateRock Construction','USA','Construction'),
        ('Verdant Packaging Co','USA','Packaging'),
        ('CinderBlock DevTools','USA','Developer Tools'),
        ('Mistral Voice Systems','IRL','Communications'),
        ('Horizon Freight Forwarding','SGP','Logistics'),
    ]
    vendors = []
    risk = ['LOW','LOW','MEDIUM','MEDIUM','MEDIUM','HIGH']
    for vid, (name, country, cat) in enumerate(vendor_list, 1):
        terms = _pick([15, 30, 30, 45, 60])
        vendors.append((vid, f"VND-{vid:04d}", name, country, terms, cat,
                        _pick(risk), f"TAX-V-{vid:06d}",
                        f"BANK-{vid:08d}", True))
    conn.executemany("INSERT INTO vendors VALUES (?,?,?,?,?,?,?,?,?,?)", vendors)


def _customers(conn):
    cust_list = [
        ('Apex Meridian Capital Partners','USA','Financial Services','ENTERPRISE',5200000,'AA'),
        ('Harborline Trust Company','USA','Financial Services','STRATEGIC',7800000,'AAA'),
        ('Rheinwald Private Bank AG','DEU','Financial Services','ENTERPRISE',3100000,'A'),
        ('Caledonian Merchant Bank plc','GBR','Financial Services','ENTERPRISE',4100000,'AA'),
        ('Monsoon Retail Holdings','IND','Retail','ENTERPRISE',2200000,'A'),
        ('Kiso Motors Manufacturing','JPN','Automotive','ENTERPRISE',3600000,'AA'),
        ('AlpenGrid Power Cooperative','CHE','Energy','MID_MARKET',2600000,'A'),
        ('NorthSea Offshore Partners','NOR','Oil & Gas','ENTERPRISE',5900000,'AAA'),
        ('CobaltStream Commerce','USA','E-Commerce','STRATEGIC',4200000,'A'),
        ('VertexDrive Automotive GmbH','DEU','Automotive','ENTERPRISE',3900000,'AA'),
        ('Han River Electronics','KOR','Electronics','ENTERPRISE',2900000,'AA'),
        ('Thames Consumer Brands Ltd','GBR','Consumer Goods','MID_MARKET',1600000,'AA'),
        ('Lucerne Foods International','CHE','Food & Beverage','ENTERPRISE',2100000,'AAA'),
        ('Stratos Aerospace Components','USA','Aerospace','ENTERPRISE',6800000,'A'),
        ('Gulfstream Aero Systems','FRA','Aerospace','ENTERPRISE',5100000,'AA'),
        ('HelixBio Clinical Labs','USA','Pharmaceuticals','ENTERPRISE',4600000,'AAA'),
        ('Novara Therapeutics SA','CHE','Biotechnology','ENTERPRISE',3400000,'AA'),
        ('Indus Forge Steelworks','IND','Steel & Metals','MID_MARKET',1900000,'BBB'),
        ('Lotus Ridge IT Services','IND','IT Services','MID_MARKET',1300000,'A'),
        ('Crownwell Insurance Group','GBR','Insurance','ENTERPRISE',2700000,'AA'),
        ('Pacific Crown Shipping','SGP','Maritime Logistics','ENTERPRISE',2300000,'A'),
        ('Sakura Broadcast Systems','JPN','Media & Telecom','ENTERPRISE',1900000,'AA'),
        ('Black Forest Precision Tools','DEU','Industrial Machinery','ENTERPRISE',3300000,'AAA'),
        ('Danube Automotive Group','DEU','Automotive','ENTERPRISE',4400000,'AA'),
        ('Rising Sun Trading House','JPN','Trading','ENTERPRISE',2700000,'AA'),
        ('Outback Mineral Resources','AUS','Mining','ENTERPRISE',3600000,'A'),
        ('Copper Basin Mining Co','AUS','Mining','ENTERPRISE',3100000,'AA'),
        ('Pearl River Technology Group','CHN','Technology','STRATEGIC',5200000,'A'),
        ('Hanil Battery Solutions','KOR','Battery Technology','MID_MARKET',1600000,'BBB'),
        ('Seorin Consumer Devices','KOR','Electronics','MID_MARKET',1250000,'A'),
        ('Formosa Precision Assembly','TWN','Manufacturing','ENTERPRISE',4100000,'AA'),
        ('Silicon Harbor Foundry','TWN','Semiconductor','STRATEGIC',8200000,'AAA'),
        ('GranitePeak Chip Design','USA','Semiconductor','STRATEGIC',6100000,'AA'),
        ('Nimbus Analytics Corp','USA','Software','STRATEGIC',9300000,'AAA'),
        ('BluePine Social Labs','USA','Technology','STRATEGIC',7100000,'AA'),
        ('Fjord Music Platform AB','SWE','Media & Streaming','MID_MARKET',850000,'BBB'),
        ('Redwood Streaming Networks','USA','Media & Entertainment','ENTERPRISE',2600000,'A'),
        ('MetroLink Mobility','USA','Transportation','MID_MARKET',1050000,'BBB'),
        ('OrchidRide Technologies','SGP','Mobility','MID_MARKET',620000,'BB'),
        ('Vindhya Automotive Pvt Ltd','IND','Automotive','MID_MARKET',1550000,'BBB'),
        ('Emerald Fields Cooperative','BRA','Agriculture','MID_MARKET',980000,'BB'),
        ('Andes Copper Works','CHL','Mining','MID_MARKET',1400000,'BBB'),
        ('Sahara Solar Farms','ARE','Renewable Energy','ENTERPRISE',1800000,'A'),
        ('Baltic Cold Storage','POL','Food Logistics','MID_MARKET',720000,'BBB'),
        ('Rhine Chemicals NV','BEL','Chemicals','ENTERPRISE',2100000,'AA'),
        ('Iberia Fashion Retail','ESP','Apparel Retail','MID_MARKET',890000,'A'),
        ('Kenya Fresh Produce Exports','KEN','Agriculture','MID_MARKET',540000,'B'),
        ('Toronto Health Networks','CAN','Healthcare','ENTERPRISE',3200000,'AA'),
        ('Calgary Oilfield Services','CAN','Oilfield Services','MID_MARKET',1750000,'BBB'),
        ('Wellington Dairy Collective','NZL','Food & Beverage','MID_MARKET',680000,'A'),
        ('Auckland Timber Products','NZL','Forestry Products','MID_MARKET',520000,'BBB'),
        ('Cairo Construction Consortium','EGY','Construction','MID_MARKET',940000,'B'),
        ('Lagos Fintech Collective','NGA','FinTech','MID_MARKET',610000,'BB'),
        ('Johannesburg Mining Finance','ZAF','Mining Finance','MID_MARKET',1200000,'BBB'),
        ('Singapore Biologics Hub','SGP','Life Sciences','ENTERPRISE',2400000,'AA'),
        ('Bangkok Hospitality Group','THA','Hospitality','MID_MARKET',780000,'B'),
        ('Jakarta Retail Chain','IDN','Retail','MID_MARKET',650000,'BB'),
        ('Manila Business Process Outsourcing','PHL','Business Services','MID_MARKET',480000,'B'),
        ('Ho Chi Minh Garment Exports','VNM','Textiles','MID_MARKET',710000,'BB'),
        ('Seoul Gaming Studio','KOR','Gaming','MID_MARKET',920000,'BBB'),
        ('Taipei Semiconductor Packaging','TWN','Semiconductor','MID_MARKET',1980000,'A'),
        ('Dubai Trade Finance LLC','ARE','Trade Finance','ENTERPRISE',2800000,'A'),
        ('Riyadh Infrastructure Partners','SAU','Infrastructure','ENTERPRISE',3500000,'AA'),
        ('Stockholm Greentech AB','SWE','Clean Technology','MID_MARKET',1120000,'A'),
        ('Helsinki Maritime Services','FIN','Maritime','MID_MARKET',860000,'BBB'),
        ('Oslo Fisheries Cooperative','NOR','Seafood','MID_MARKET',590000,'BB'),
        ('Copenhagen Windfarm Ops','DNK','Renewable Energy','MID_MARKET',1340000,'A'),
        ('Vienna Precision Instruments','AUT','Instrumentation','MID_MARKET',990000,'A'),
        ('Prague Automotive Components','CZE','Automotive Supply','MID_MARKET',760000,'BBB'),
        ('Warsaw Cybersecurity Bureau','POL','Cybersecurity','MID_MARKET',540000,'BB'),
        ('Budapest Shared Services','HUN','Shared Services','MID_MARKET',410000,'B'),
        ('Bratislava Electronics Assembly','SVK','Electronics','MID_MARKET',630000,'BBB'),
        ('Ljubljana Pharma Packaging','SVN','Pharmaceutical Packaging','MID_MARKET',520000,'BB'),
        ('Zagreb Food Distribution','HRV','Food Distribution','MID_MARKET',480000,'B'),
        ('Valletta Maritime Services','MLT','Shipping','MID_MARKET',560000,'BBB'),
    ]
    reps = [fake.name() for _ in range(12)]
    custs = []
    for cid, (name,country,ind,seg,credit,rating) in enumerate(cust_list, 1):
        terms = _pick([15,30,30,45,60])
        acq = f"{rng.randint(2015,2024)}-{rng.randint(1,12):02d}-{rng.randint(1,28):02d}"
        ltv = round(credit * rng.uniform(2, 8), 2)
        custs.append((cid, f"CUS-{cid:04d}", name, country, ind, seg,
                       credit, rating, terms, _pick(reps), acq, ltv, True))
    conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", custs)


def _bank_accounts(conn):
    # Synthetic institution names; balances scaled to local currency norms
    banks = [
        (1,1,'Meridian Trust Bank','MTB-HQ-CHK-USD','021100779','MRDNUS33','USD','CHECKING',4850000),
        (2,1,'Meridian Trust Bank','MTB-HQ-SAV-USD','021100779','MRDNUS33','USD','SAVINGS',26800000),
        (3,1,'Harborline National','HLN-INV-001',None,'HLNTUS44','USD','INVESTMENT',52200000),
        (4,2,'Meridian Trust Bank','MTB-FT-CHK-USD','021100779','MRDNUS33','USD','CHECKING',3920000),
        (5,2,'Summit Ridge Credit Union','SRCU-FT-SAV','026009593','SRCUUS6S','USD','SAVINGS',9100000),
        (6,3,'Rheinwald Sparkasse','RS-CHK-EUR',None,'RHWDDEFF','EUR','CHECKING',2180000),
        (7,3,'Alpen Commercial Bank','ACB-SAV-EUR',None,'APCBDE33','EUR','SAVINGS',5120000),
        (8,4,'Caledonian Merchant Bank','CMB-CHK-GBP','203044','CLMBGB2L','GBP','CHECKING',1620000),
        (9,4,'Thames Valley Savings','TVS-SAV-GBP','400516','TVSVGB22','GBP','SAVINGS',2950000),
        (10,5,'Meridian Trust Bank','MTB-EN-CHK-USD','021100779','MRDNUS33','USD','CHECKING',4150000),
        (11,5,'Pacific Crown Treasury','PCT-MM-USD',None,'PCRTUS66','USD','MONEY_MARKET',11800000),
        (12,6,'Monsoon Retail Bank Ltd','MRB-CHK-INR',None,'MRBLINBB','INR','CHECKING',985000000),
        (13,6,'Lotus Ridge Savings','LRS-SAV-INR',None,'LTRSINBB','INR','SAVINGS',2120000000),
        (14,7,'Pacific Ridge Bank','PRB-CHK-JPY',None,'PRBKJPJT','JPY','CHECKING',485000000),
        (15,7,'Kiso Credit Union','KCU-TD-JPY',None,'KSCUJPJT','JPY','SAVINGS',1200000000),
        (16,8,'HarborLight Development Bank','HLDB-CHK-SGD',None,'HLDBSGSG','SGD','CHECKING',3680000),
        (17,8,'Strait View Finance','SVF-SAV-SGD',None,'STVWSGSG','SGD','SAVINGS',8200000),
        (18,9,'GranitePeak Banco Regional','GPR-CHK-BRL',None,'GPRBBRSP','BRL','CHECKING',16200000),
        (19,9,'Amazonia Trade Finance','ATF-SAV-BRL',None,'AMZFBRSP','BRL','SAVINGS',28500000),
        (20,10,'Silverline Dominion Bank','SDB-CHK-CAD',None,'SLDBCA22','CAD','CHECKING',5900000),
        (21,10,'Northern Maple Trust','NMT-SAV-CAD',None,'NMTRCA22','CAD','SAVINGS',13400000),
        (22,11,'Outback Crown Bank','OCB-CHK-AUD',None,'OCBKAU2S','AUD','CHECKING',4200000),
        (23,11,'Pacific Reef Treasury','PRT-SAV-AUD',None,'PRFTAU2S','AUD','SAVINGS',9800000),
        (24,12,'Aurora Freight Credit Union','AFCU-CHK-USD','021100779','AFCUUS77','USD','CHECKING',3550000),
        (25,12,'Continental Bridge Bank','CBB-SAV-USD','121000249','CBBKUS66','USD','SAVINGS',14200000),
        (26,1,'Goldcrest Treasury Services','GTS-LIQ-USD',None,'GCTSUS55','USD','INVESTMENT',38500000),
    ]
    conn.executemany("INSERT INTO bank_accounts VALUES (?,?,?,?,?,?,?,?,?,TRUE)", banks)


def _products(conn):
    products = [
        (1,'SW-ENT-001','Enterprise Platform License','SOFTWARE','Enterprise',150000,45000,'USD',4110,False,None),
        (2,'SW-PRO-001','Professional License','SOFTWARE','Professional',45000,12000,'USD',4110,False,None),
        (3,'SW-STD-001','Standard License','SOFTWARE','Standard',15000,4000,'USD',4110,False,None),
        (4,'HW-SRV-001','Edge Server Appliance','HARDWARE','Infrastructure',25000,18000,'USD',4120,False,None),
        (5,'HW-GW-001','Security Gateway','HARDWARE','Security',8000,5500,'USD',4120,False,None),
        (6,'SAS-ENT-M','Enterprise SaaS Monthly','SAAS','Enterprise',12000,3000,'USD',4130,True,'MONTHLY'),
        (7,'SAS-PRO-M','Professional SaaS Monthly','SAAS','Professional',4500,1200,'USD',4130,True,'MONTHLY'),
        (8,'SAS-STD-M','Standard SaaS Monthly','SAAS','Standard',1500,400,'USD',4130,True,'MONTHLY'),
        (9,'SAS-ENT-A','Enterprise SaaS Annual','SAAS','Enterprise',120000,30000,'USD',4130,True,'ANNUAL'),
        (10,'SAS-PRO-A','Professional SaaS Annual','SAAS','Professional',45000,12000,'USD',4130,True,'ANNUAL'),
        (11,'SVC-CON-D','Consulting Day Rate','SERVICE','Consulting',2500,800,'USD',4210,False,None),
        (12,'SVC-CON-W','Consulting Week Rate','SERVICE','Consulting',10000,3200,'USD',4210,False,None),
        (13,'SVC-SUP-G','Gold Support Plan','SERVICE','Support',60000,15000,'USD',4220,True,'ANNUAL'),
        (14,'SVC-SUP-S','Silver Support Plan','SERVICE','Support',30000,8000,'USD',4220,True,'ANNUAL'),
        (15,'SVC-SUP-B','Bronze Support Plan','SERVICE','Support',12000,3500,'USD',4220,True,'ANNUAL'),
        (16,'SVC-TRN-C','Classroom Training','SERVICE','Training',5000,1500,'USD',4230,False,None),
        (17,'SVC-TRN-O','Online Training','SERVICE','Training',1500,300,'USD',4230,False,None),
        (18,'SVC-IMP-S','Standard Implementation','SERVICE','Implementation',75000,25000,'USD',4240,False,None),
        (19,'SVC-IMP-E','Enterprise Implementation','SERVICE','Implementation',250000,80000,'USD',4240,False,None),
        (20,'MSP-BAS','Managed Services Basic','MANAGED','Basic',8000,3000,'USD',4400,True,'MONTHLY'),
        (21,'MSP-ADV','Managed Services Advanced','MANAGED','Advanced',20000,7000,'USD',4400,True,'MONTHLY'),
        (22,'MSP-PRM','Managed Services Premium','MANAGED','Premium',45000,15000,'USD',4400,True,'MONTHLY'),
        (23,'HW-IOT-001','Industrial IoT Gateway','HARDWARE','IoT',18500,13200,'USD',4120,False,None),
        (24,'HW-SEN-002','Environmental Sensor Kit','HARDWARE','Sensors',6200,4100,'USD',4120,False,None),
        (25,'SW-API-001','API Management Suite','SOFTWARE','Integration',88000,24000,'USD',4110,False,None),
        (26,'SAS-API-M','API Platform Subscription','SAAS','Platform',9500,2800,'USD',4130,True,'MONTHLY'),
        (27,'HW-POS-001','Retail Point-of-Sale Terminal','HARDWARE','Retail',4200,2900,'USD',4120,False,None),
        (28,'SVC-FLD-01','Field Service Visit (per day)','SERVICE','Field Service',3200,1100,'USD',4210,False,None),
        (29,'SVC-LAB-01','Laboratory Instrument Service','SERVICE','Technical',18500,6200,'USD',4220,False,None),
        (30,'CONS-STR-02','Executive Strategy Workshop','CONSULTING','Strategy',45000,14000,'USD',4210,False,None),
        (31,'SVC-TRN-CORP','Corporate Training Program','SERVICE','Training',28000,9000,'USD',4230,False,None),
        (32,'MSP-ELT','Elite Managed Operations','MANAGED','Elite',52000,18500,'USD',4400,True,'MONTHLY'),
        (33,'PRD-ANL-BDL','Retail Analytics Bundle','SOFTWARE','Analytics',67500,22000,'USD',4110,False,None),
        (34,'SVC-AUD-01','Compliance Readiness Audit','SERVICE','Advisory',15500,4800,'USD',4210,False,None),
        (35,'SVC-INT-SPRINT','Integration Sprint (2 weeks)','SERVICE','Integration',48000,15500,'USD',4240,False,None),
    ]
    conn.executemany("INSERT INTO products VALUES (?,?,?,?,?,?,?,?,?,?,?,TRUE)", products)


def _tax_jurisdictions(conn):
    taxes = [
        (1,'US-FED','US Federal Income Tax','USA','INCOME',0.2100,'2018-01-01',None),
        (2,'US-CA','California State Tax','USA','STATE',0.0884,'2020-01-01',None),
        (3,'US-NY','New York State Tax','USA','STATE',0.0882,'2020-01-01',None),
        (4,'US-TX','Texas (No State Tax)','USA','STATE',0.0000,'2020-01-01',None),
        (5,'US-SALES','US Sales Tax (avg)','USA','SALES',0.0725,'2020-01-01',None),
        (6,'DE-VAT','Germany VAT Standard','DEU','VAT',0.1900,'2020-01-01',None),
        (7,'DE-VAT-R','Germany VAT Reduced','DEU','VAT',0.0700,'2020-01-01',None),
        (8,'GB-VAT','UK VAT Standard','GBR','VAT',0.2000,'2020-01-01',None),
        (9,'GB-VAT-R','UK VAT Reduced','GBR','VAT',0.0500,'2020-01-01',None),
        (10,'IN-GST','India GST Standard','IND','GST',0.1800,'2017-07-01',None),
        (11,'IN-GST-R','India GST Reduced','IND','GST',0.1200,'2017-07-01',None),
        (12,'JP-CT','Japan Consumption Tax','JPN','CONSUMPTION',0.1000,'2019-10-01',None),
        (13,'SG-GST','Singapore GST','SGP','GST',0.0900,'2024-01-01',None),
        (14,'BR-ISS','Brazil ISS','BRA','SERVICE',0.0500,'2020-01-01',None),
        (15,'BR-ICMS','Brazil ICMS','BRA','STATE',0.1800,'2020-01-01',None),
    ]
    conn.executemany("INSERT INTO tax_jurisdictions VALUES (?,?,?,?,?,?,?,?,TRUE)", taxes)
