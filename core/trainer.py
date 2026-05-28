"""
Training Pipeline
=================
Loads pre-built training corpus from training_data/ directory
and trains the agent on DDL, business docs, and golden queries.
"""
import os, json, logging, glob
from typing import Optional
from core.agent import FinancialSQLAgent

logger = logging.getLogger(__name__)

TRAINING_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "training_data")


def run_full_training(agent: FinancialSQLAgent, training_dir: Optional[str] = None):
    """Run complete training pipeline."""
    tdir = training_dir or TRAINING_DIR
    stats = {"ddl": 0, "docs": 0, "queries": 0, "schema_tables": 0}

    # 1. Auto-train from DB schema
    logger.info("Step 1: Auto-training from database schema...")
    stats["schema_tables"] = agent.auto_train_schema()

    # 2. Train from DDL files
    ddl_dir = os.path.join(tdir, "ddl")
    if os.path.isdir(ddl_dir):
        logger.info("Step 2: Training from DDL files...")
        for f in glob.glob(os.path.join(ddl_dir, "*.sql")):
            with open(f, "r", encoding="utf-8") as fh:
                content = fh.read()
            # Split by CREATE TABLE statements
            blocks = [b.strip() for b in content.split("CREATE TABLE") if b.strip()]
            for block in blocks:
                ddl = "CREATE TABLE " + block
                table_name = block.split("(")[0].strip().split()[-1] if "(" in block else ""
                agent.train_ddl(ddl, table_name)
                stats["ddl"] += 1

    # 3. Train from documentation
    docs_dir = os.path.join(tdir, "docs")
    if os.path.isdir(docs_dir):
        logger.info("Step 3: Training from documentation...")
        for f in glob.glob(os.path.join(docs_dir, "*.md")):
            with open(f, "r", encoding="utf-8") as fh:
                content = fh.read()
            # Split by headings or paragraphs
            sections = [s.strip() for s in content.split("\n\n") if s.strip() and len(s.strip()) > 20]
            for section in sections:
                topic = section.split("\n")[0].strip("# ").strip()
                agent.train_documentation(section, topic)
                stats["docs"] += 1

    # 4. Train from golden queries
    queries_dir = os.path.join(tdir, "queries")
    if os.path.isdir(queries_dir):
        logger.info("Step 4: Training from golden queries...")
        for f in glob.glob(os.path.join(queries_dir, "*.json")):
            with open(f, "r", encoding="utf-8") as fh:
                pairs = json.load(fh)
            for pair in pairs:
                q = pair.get("question", "")
                s = pair.get("sql", "")
                if q and s:
                    agent.train_sql(q, s)
                    stats["queries"] += 1

    logger.info(f"Training complete: {stats}")
    return stats
