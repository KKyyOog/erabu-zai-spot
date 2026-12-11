import re
from datetime import datetime
from urllib.parse import quote

from flask import Blueprint, render_template, request, url_for

from app.services.db_service import (
    DELETED_STATUS, count_other_open_matches, get_matching_history_by_user,
)
from app.services.line_auth_service import LineAuthError, require_verified_line_user_id

chat_bp = Blueprint("chat", __name__, url_prefix="/chat")
FINISHED = {"成立": "完了", "辞退": "見送り"}
CONTACT_STATES = {"shared": "共有済み", "expired": "期限切れ", "revoked": "取り消し"}


@chat_bp.after_request
def private_chat(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


@chat_bp.app_template_filter("chat_time")
def chat_time(value):
    value = str(value or "").strip()
    try:
        date = datetime.fromisoformat(value.replace("/", "-"))
    except ValueError:
        return value[:16]
    return date.strftime("%m/%d %H:%M" if len(value) > 10 else "%m/%d")


def _chat_context(match, user_id):
    is_provider = match["provider_user_id"] == user_id
    is_sender = is_provider if match["match_type"] == "request" else not is_provider
    own_role = "provider" if is_provider else "requester"
    own_contact = match[f"{own_role}_contact_share_status"]
    last_reply = match["replies"][-1] if match["replies"] else None
    finished = FINISHED.get(match["status"])
    if finished:
        next_action = finished
    elif last_reply:
        next_action = "相手の返答待ち" if last_reply["sent"] else "相手から返信あり"
    elif not is_sender:
        next_action = "返信できます"
    else:
        next_action = "相手の返答待ち"
    return {
        "match": match,
        "is_sender": is_sender,
        "finished": finished,
        "needs_reply": not finished and (not last_reply["sent"] if last_reply else not is_sender),
        "next_action": next_action,
        "preview": " ".join((last_reply["message"] if last_reply else match.get("message") or "問い合わせを受け付けました").split())[:100],
        "own_contact": CONTACT_STATES.get(own_contact, "未共有"),
        "received_state": CONTACT_STATES.get(match["received_contact_state"], "未共有"),
        "can_share": not finished and own_contact != "shared",
    }


@chat_bp.get("")
def index():
    try:
        user_id = require_verified_line_user_id()
    except LineAuthError:
        return render_template("chat/login.html"), 401
    groups = {"返信できるチャット": [], "返答待ち": [], "完了・見送り": []}
    matches = get_matching_history_by_user(user_id, summary=True)
    for match in sorted(matches, key=lambda row: row["updated_at"] or row["created_at"], reverse=True):
        chat = _chat_context(match, user_id)
        group = "完了・見送り" if chat["finished"] else "返信できるチャット" if chat["needs_reply"] else "返答待ち"
        groups[group].append(chat)
    return render_template("chat/index.html", groups=groups, any_chats=bool(matches))


def _contact_link(card):
    value = card.get("contact_value", "").strip()
    method = card.get("contact_method")
    if method == "電話" and re.fullmatch(r"\+?[0-9() -]+", value):
        return "tel:" + re.sub(r"[() -]", "", value), "電話する"
    if method == "メール" and re.fullmatch(r"[^\s@]+@[^\s@]+", value):
        return "mailto:" + quote(value, safe=""), "メールを作成する"
    if method == "LINE" and re.match(r"^https://(?:line\.me|lin\.ee)/", value, re.IGNORECASE):
        return value, "LINEを開く"
    return "", ""


@chat_bp.get("/<match_id>")
def room(match_id):
    try:
        user_id = require_verified_line_user_id()
    except LineAuthError:
        return render_template("chat/login.html"), 401
    history = get_matching_history_by_user(user_id, match_id=match_id)
    if not history:
        return render_template("chat/not_found.html"), 404
    match = history[0]
    chat = _chat_context(match, user_id)
    viewing = match["match_type"] == "viewing"
    deleted = match["entry_status"] in ("deleted", DELETED_STATUS)
    post_url = ""
    if match["entry_id"] and not deleted:
        post_url = (url_for("materials.demolition_detail", property_id=match["entry_id"]) if viewing
                    else url_for("materials.detail", material_id=match["entry_id"]))
    can_close_post = not chat["finished"] and match["entry_owner_id"] == user_id and not viewing and match["entry_status"] == "active"
    other_open = count_other_open_matches(match) if can_close_post else 0
    contact_url, contact_label = _contact_link(match["received_contact"] or {})
    return render_template("chat/room.html", **chat, user_id=user_id, viewing=viewing,
                           post_url=post_url, can_close_post=can_close_post, other_open=other_open,
                           contact_url=contact_url, contact_label=contact_label)
