import time
from uuid import uuid4

from flask import url_for
from sqlalchemy import select, update

from app.services import db_service as db
from app.services.liff_service import build_liff_url


def create_inquiry(user_id, submission_key, message, admin_id):
    inquiry_id = str(uuid4())
    inquiries = db.support_inquiries
    with db._engine().begin() as conn:
        insert = db.pg_insert if conn.dialect.name == "postgresql" else db.sqlite_insert
        statement = insert(inquiries).values(
            inquiry_id=inquiry_id, line_user_id=user_id, submission_key=submission_key,
            message=message, created_at=int(time.time()),
        ).on_conflict_do_nothing(index_elements=[inquiries.c.line_user_id, inquiries.c.submission_key])
        inserted = conn.execute(statement.returning(inquiries.c.inquiry_id)).scalar_one_or_none()
        if inserted is None:
            existing = conn.execute(select(inquiries.c.inquiry_id).where(
                inquiries.c.line_user_id == user_id, inquiries.c.submission_key == submission_key,
            )).scalar_one()
            return existing, None

        notification_id = f"support-new-{inquiry_id}"
        link = build_liff_url(url_for("admin.support_detail", inquiry_id=inquiry_id))
        db.enqueue_line_notification(
            conn, notification_id, admin_id, admin_id,
            f"運営宛てに新しいお問い合わせが届きました。管理画面でご確認ください。\n{link}",
        )
    return inquiry_id, notification_id


def list_inquiries(page, user_id=None, pending_only=False, page_size=25):
    inquiries = db.support_inquiries
    stmt = select(inquiries.c.inquiry_id, inquiries.c.message, inquiries.c.created_at, inquiries.c.replied_at)
    if user_id is not None:
        stmt = stmt.where(inquiries.c.line_user_id == user_id)
    if pending_only:
        stmt = stmt.where(inquiries.c.replied_at.is_(None))
    with db._engine().connect() as conn:
        rows = conn.execute(stmt.order_by(inquiries.c.created_at.desc(), inquiries.c.inquiry_id.desc())
                            .offset((page - 1) * page_size).limit(page_size + 1)).mappings().all()
    return rows[:page_size], len(rows) > page_size


def get_inquiry(inquiry_id, user_id=None):
    inquiries = db.support_inquiries
    stmt = select(inquiries).where(inquiries.c.inquiry_id == str(inquiry_id))
    if user_id is not None:
        stmt = stmt.where(inquiries.c.line_user_id == user_id)
    with db._engine().connect() as conn:
        return conn.execute(stmt).mappings().one_or_none()


def save_reply(inquiry, message):
    inquiries = db.support_inquiries
    inquiry_id = inquiry["inquiry_id"]
    user_id = inquiry["line_user_id"]
    with db._engine().begin() as conn:
        statement = update(inquiries).where(
            inquiries.c.inquiry_id == inquiry_id, inquiries.c.replied_at.is_(None),
        ).values(reply=message, replied_at=int(time.time()))
        updated = conn.execute(statement.returning(inquiries.c.inquiry_id)).scalar_one_or_none()
        if updated is None:
            return None

        notification_id = f"support-reply-{inquiry_id}"
        link = build_liff_url(url_for("support.detail", inquiry_id=inquiry_id))
        db.enqueue_line_notification(
            conn, notification_id, user_id, user_id,
            f"運営からお問い合わせへの返信が届きました。アプリでご確認ください。\n{link}",
        )
    return notification_id
