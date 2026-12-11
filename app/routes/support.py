from datetime import datetime, timedelta, timezone
import re

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from app.services import support_service
from app.services.db_service import get_matching_history_by_id
from app.services.line_auth_service import session_identity_is_fresh
from app.services.notification_service import deliver_notification


support_bp = Blueprint("support", __name__, url_prefix="/help/inquiries")
MESSAGE_LIMIT = 2000
JAPAN_TIME = timezone(timedelta(hours=9))


def support_admin_id():
    return current_app.config["ADMIN_LINE_USER_ID"] if current_app.config["LINE_LOGIN_ENABLED"] else ""


def signed_in_support_user():
    user_id = session.get("line_user_id") or ""
    if current_app.config["LINE_LOGIN_ENABLED"] and not user_id.startswith("anon_") and session_identity_is_fresh():
        return user_id
    return ""


def support_match_context(reference, user_id):
    if not user_id or not re.fullmatch(r"(material|request|viewing):[A-Za-z0-9_-]{1,64}", reference):
        return None
    kind, match_id = reference.split(":")
    _, match = get_matching_history_by_id(match_id, kind)
    if not match or user_id not in (match["provider_user_id"], match["requester_user_id"]):
        return None
    return {"reference": reference, "match_id": match_id, "title": match["entry_title"] or "投稿への問い合わせ"}


@support_bp.app_template_filter("inquiry_time")
def inquiry_time(timestamp):
    return datetime.fromtimestamp(timestamp, JAPAN_TIME).strftime("%Y/%m/%d %H:%M")


@support_bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@support_bp.get("")
def index():
    user_id = signed_in_support_user()
    if not user_id:
        return render_template("support/login.html"), 401
    return render_inquiry_list(user_id)


def render_inquiry_list(user_id, status=200, **form):
    page = max(1, min(100000, request.args.get("page", 1, type=int)))
    inquiries, has_next = support_service.list_inquiries(page, user_id=user_id)
    reference = request.form.get("about", "") if request.method == "POST" else request.args.get("about", "")
    return render_template(
        "support/index.html", inquiries=inquiries, page=page, has_next=has_next,
        support_enabled=bool(support_admin_id()), match_context=support_match_context(reference, user_id), **form,
    ), status


@support_bp.post("")
def submit():
    admin_id = support_admin_id()
    if not admin_id:
        abort(503, description="フォームでの受付は準備中です。ヘルプから公式LINEへお問い合わせください。")
    user_id = signed_in_support_user()
    if not user_id:
        flash("LINEでログインし直してから、お問い合わせを入力してください。")
        return redirect(url_for("support.index", about=request.form.get("about", "")[:80] or None), code=303)

    message = request.form.get("message", "").strip()
    key = request.form.get("submission_key", "")
    if not re.fullmatch(r"[a-f0-9]{32}", key):
        abort(400)
    if not message or len(message) > MESSAGE_LIMIT:
        return render_inquiry_list(user_id, 400, draft=message[:MESSAGE_LIMIT],
                                   form_error="お問い合わせ内容を1〜2,000文字で入力してください。")

    reference = request.form.get("about", "")
    context = support_match_context(reference, user_id)
    if reference and not context:
        return render_inquiry_list(user_id, 400, draft=message,
                                   form_error="対象の問い合わせを確認できませんでした。内容を確認してから送信してください。")
    if context:
        message = f"投稿への問い合わせ番号：{context['match_id']}\n\n{message}"
    inquiry_id, notification_id = support_service.create_inquiry(user_id, key, message, admin_id)
    if notification_id:
        deliver_notification(notification_id)
    flash("お問い合わせを受け付けました。")
    return redirect(url_for("support.detail", inquiry_id=inquiry_id), code=303)


@support_bp.get("/<uuid:inquiry_id>")
def detail(inquiry_id):
    user_id = signed_in_support_user()
    if not user_id:
        return render_template("support/login.html"), 401
    inquiry = support_service.get_inquiry(inquiry_id, user_id=user_id)
    if inquiry is None:
        abort(404)
    return render_template("support/detail.html", inquiry=inquiry)
