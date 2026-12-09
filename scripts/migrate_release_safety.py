"""Run before deployment; retain town-only visibility for every existing post."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, inspect, text
from app.services.db_service import post_submissions
from scripts.migrate_posts_v2 import database_url


def migrate(engine):
    with engine.begin() as conn:
        for table in ("materials", "demolition_properties"):
            columns = {column["name"] for column in inspect(conn).get_columns(table)}
            if "location_visibility" not in columns:
                conn.execute(text(
                    f"ALTER TABLE {table} ADD COLUMN location_visibility "
                    "VARCHAR(16) NOT NULL DEFAULT 'town'"
                ))
        post_submissions.create(conn, checkfirst=True)


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    engine = create_engine(database_url(), pool_pre_ping=True)
    try:
        migrate(engine)
        print("release safety migration complete")
    finally:
        engine.dispose()
