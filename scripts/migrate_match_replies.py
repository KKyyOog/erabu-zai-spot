"""Create the private match replies table and grant the dedicated app role access."""
import argparse
from pathlib import Path
import sys

from dotenv import load_dotenv
from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import db_service as db
from scripts.migrate_contact_privacy import restrict_contact_tables
from scripts.migrate_posts_v2 import database_url


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-role", required=True, help="Dedicated PostgreSQL runtime role")
    args = parser.parse_args()
    load_dotenv()
    engine = create_engine(database_url(), pool_pre_ping=True, hide_parameters=True)
    try:
        with engine.begin() as conn:
            db.create_match_replies_table(conn)
            restrict_contact_tables(conn, args.app_role, tables=(db.match_replies,))
    finally:
        engine.dispose()
    print("Match replies migration complete")
