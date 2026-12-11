"""Clear legacy notification payloads and optionally restrict PostgreSQL access."""
import argparse
import os
from pathlib import Path
import sys

from dotenv import load_dotenv
from sqlalchemy import case, create_engine, text, update

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import db_service as db
from scripts.migrate_posts_v2 import database_url


def restrict_contact_tables(conn, app_role, tables=None):
    if conn.dialect.name != "postgresql":
        raise ValueError("Database grants require PostgreSQL")
    public_roles = ("anon", "authenticated", "service_role")
    if app_role.lower() in (*public_roles, "public"):
        raise ValueError("Choose a dedicated application role")
    quote = conn.dialect.identifier_preparer.quote_identifier
    roles = set(conn.execute(text("SELECT rolname FROM pg_roles")).scalars())
    if app_role not in roles:
        raise ValueError("The application role does not exist")
    schema = quote(conn.execute(text("SELECT current_schema()")).scalar_one())
    app_role_sql = quote(app_role)
    public_grantees = ", ".join(["PUBLIC", *(quote(role) for role in public_roles if role in roles)])
    if tables is None:
        tables = (db.users, db.matching_history, db.contact_cards, db.contact_share_logs,
                  db.notification_outbox, db.support_inquiries, db.match_replies)
    for table in tables:
        table_sql = f"{schema}.{quote(table.name)}"
        conn.execute(text(f"REVOKE ALL ON TABLE {table_sql} FROM {public_grantees}"))
        conn.execute(text(f"ALTER TABLE {table_sql} ENABLE ROW LEVEL SECURITY"))
        conn.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {table_sql} TO {app_role_sql}"))
        conn.execute(text(f"DROP POLICY IF EXISTS flask_contact_access ON {table_sql}"))
        conn.execute(text(f"CREATE POLICY flask_contact_access ON {table_sql} TO {app_role_sql} USING (true) WITH CHECK (true)"))


def migrate(engine, app_role=None):
    with engine.begin() as conn:
        result = conn.execute(update(db.notification_outbox).where(db.legacy_match_notification()).values(
            message="",
            status=case((db.notification_outbox.c.status == "pending", "failed"),
                        else_=db.notification_outbox.c.status),
            next_attempt_at=0,
        ))
        if app_role:
            db.support_inquiries.create(conn, checkfirst=True)
            db.create_match_replies_table(conn)
            restrict_contact_tables(conn, app_role)
    return result.rowcount


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-role", help="Existing dedicated PostgreSQL runtime role for contact-table grants")
    args = parser.parse_args()
    load_dotenv()
    if not os.getenv("DATABASE_URL", "").strip():
        parser.error("Set DATABASE_URL to the intended migration database")
    engine = create_engine(database_url(), pool_pre_ping=True, hide_parameters=True)
    try:
        print(f"Legacy notification payloads cleared: {migrate(engine, args.app_role)}")
    finally:
        engine.dispose()
