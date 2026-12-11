import re
from urllib.parse import quote

from flask import Blueprint, abort, current_app, jsonify, make_response, render_template, request, redirect, url_for, flash, session

from app.services.db_service import (
    append_user,
    delete_user_contact,
    get_demolition_properties_by_line_user_id,
    get_user_by_line_user_id,
    get_materials_by_line_user_id,
    get_matching_history_by_user,
    get_contact_card_by_user,
    get_me_profile_by_line_user_id,
    record_contact_share,
    record_match_reply,
    get_matching_history_by_id,
    contact_card_version,
    upsert_contact_card,
    update_matching_status,
    update_user,
)
from app.services.line_service import get_line_official_account_id, send_line_message
from app.services.liff_service import liff_url_for
from app.services.notification_service import deliver_notification
from app.services.onboarding_service import send_welcome_once
from app.services.line_auth_service import LineAuthError, require_verified_line_user_id, session_identity_is_fresh
from app.services.user_cache_service import (
    get_activity_preview,
    store_activity_preview,
    get_user_profile_snapshot,
    refresh_user_profile_cache,
)
from app.validation import contact_input_error, first_overlong_field

users_bp = Blueprint("users", __name__, url_prefix="/users")


@users_bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "no-store"
    return response

USER_FIELD_LIMITS = {
    "display_name": 100,
    "business_name": 200,
    "user_category": 100,
    "area": 100,
    "address": 200,
    "transport_info": 2000,
    "contact_display_name": 100,
    "contact_method": 50,
    "contact_value": 300,
    "contact_available_time": 100,
    "contact_message": 1000,
}

MATCH_STATUS_OPTIONS = ("未対応", "連絡・調整中", "成立", "辞退")
POST_RESUME_ENDPOINTS = {
    "offer": "materials.register_material",
    "request": "materials.register_request",
    "demolition": "materials.register_demolition",
}
PROFILE_LABELS = {
    "display_name": "投稿に表示する名前", "address": "主な活動エリア",
    "transport_info": "材を運ぶ方法", "business_name": "事業者名",
    "user_category": "利用区分", "area": "エリア",
    "contact_display_name": "共有用の表示名", "contact_method": "連絡方法",
    "contact_value": "連絡先", "contact_available_time": "連絡しやすい時間帯",
    "contact_message": "ひとこと",
}


def _resume_url(resume):
    if resume in POST_RESUME_ENDPOINTS:
        return url_for(POST_RESUME_ENDPOINTS[resume])
    kind, _, entry_id = resume.partition(":")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", entry_id):
        return ""
    if kind == "material":
        return url_for("materials.detail", material_id=entry_id, _anchor="post-inquiry")
    if kind == "viewing":
        return url_for("materials.demolition_detail", property_id=entry_id, _anchor="post-inquiry")
    return ""


def _reject_overlong_user_input(form):
    invalid = first_overlong_field(form, USER_FIELD_LIMITS)
    if not invalid:
        return False
    field, max_length = invalid
    flash(f"「{PROFILE_LABELS[field]}」は{max_length}文字以内で入力してください。")
    return True


def _reject_invalid_contact(form, required=False):
    message = contact_input_error(form, required=required)
    if message:
        flash(message)
    return bool(message)


def _resolve_user_id(form, route_user_id=""):
    for candidate in (
        form.get("line_user_id"),
        form.get("user_id"),
        form.get("userid"),
        route_user_id,
    ):
        if candidate and candidate.strip() and candidate.strip().lower() != "me":
            return candidate.strip()
    return route_user_id.strip()


def _save_contact_card_if_present(line_user_id, form):
    if form.get("contact_value", "").strip():
        return upsert_contact_card(line_user_id, form)
    return None


@users_bp.route("/register", methods=["GET"])
def register():
    return redirect(url_for("users.me"))


@users_bp.route("/submit", methods=["POST"])
def submit():
    form = request.form.to_dict()
    if _reject_overlong_user_input(form) or _reject_invalid_contact(form):
        return redirect(url_for("users.me"))
    if not form.get("line_user_id") and form.get("user_id"):
        form["line_user_id"] = form["user_id"]
    if not form.get("line_user_id") and form.get("userid"):
        form["line_user_id"] = form["userid"]
    if not form.get("user_id") and form.get("line_user_id"):
        form["user_id"] = form["line_user_id"]
    if not form.get("userid") and form.get("line_user_id"):
        form["userid"] = form["line_user_id"]

    required_fields = ["display_name", "address", "transport_info"]
    missing = [field for field in required_fields if not form.get(field)]

    if missing:
        flash("必須項目が入力されていません。")
        return redirect(url_for("users.register"))

    try:
        line_user_id = require_verified_line_user_id(form.get("line_user_id", ""))
    except LineAuthError:
        flash("LINE login verification failed. Please reopen this page from LINE.")
        return redirect(url_for("users.me"))

    form["line_user_id"] = line_user_id
    form["user_id"] = line_user_id
    form["userid"] = line_user_id

    exists = get_user_by_line_user_id(line_user_id) is not None
    line_user_id = append_user(form)
    _save_contact_card_if_present(line_user_id, form)
    refresh_user_profile_cache(line_user_id)
    if line_user_id and not exists:
        send_welcome_once(line_user_id)
    flash("ユーザー情報を登録しました。")
    return redirect(url_for("users.me"))


@users_bp.route("/check/<line_user_id>", methods=["GET"])
def check(line_user_id):
    try:
        verified_user_id = require_verified_line_user_id(line_user_id)
    except LineAuthError:
        return jsonify({"exists": False, "message": "LINE authentication failed"}), 401

    user, _, cache_hit = get_user_profile_snapshot(verified_user_id, include_contact=False)
    response = jsonify({"exists": user is not None, "cached": cache_hit})
    if request.args.get("include") == "location" and user:
        response = jsonify({"exists": True, "cached": cache_hit,
                            "profile_location": {key: user.get(key, "") for key in ("area", "address")}})
    response.headers["Cache-Control"] = "no-store"
    return response


@users_bp.route("/<line_user_id>", methods=["GET"])
def detail(line_user_id):
    flash("Please use the LINE-authenticated my page.")
    return redirect(url_for("users.me"))

@users_bp.route("/<line_user_id>/edit", methods=["GET"])
def edit(line_user_id):
    flash("Please use the LINE-authenticated my page.")
    return redirect(url_for("users.me"))


@users_bp.route("/<line_user_id>/update", methods=["POST"])
def update_profile(line_user_id):
    form = request.form.to_dict()
    if _reject_overlong_user_input(form) or _reject_invalid_contact(form):
        return redirect(url_for("users.me"))
    resolved_user_id = _resolve_user_id(form, line_user_id)
    try:
        resolved_user_id = require_verified_line_user_id(resolved_user_id)
    except LineAuthError:
        flash("LINE login verification failed. Please reopen this page from LINE.")
        return redirect(url_for("users.me"))
    if not resolved_user_id or resolved_user_id.lower() == "me":
        flash("LINE user ID を取得できませんでした。画面を開き直してください。")
        return redirect(url_for("users.me"))

    form["line_user_id"] = resolved_user_id
    form["user_id"] = resolved_user_id
    form["userid"] = resolved_user_id

    required_fields = ["display_name", "address", "transport_info"]
    missing = [field for field in required_fields if not form.get(field)]

    if missing:
        flash("必須項目が入力されていません。")
        return redirect(url_for("users.me"))

    exists = get_user_by_line_user_id(resolved_user_id) is not None
    result = update_user(resolved_user_id, form)
    if result:
        _save_contact_card_if_present(resolved_user_id, form)
        refresh_user_profile_cache(resolved_user_id)
        if not exists:
            send_welcome_once(resolved_user_id)
    flash("ユーザー情報を更新しました。" if exists else "ユーザー情報を登録しました。")

    if result:
        return redirect(url_for("users.me"))

    flash("ユーザー情報の保存に失敗しました。")
    return redirect(url_for("users.me"))


@users_bp.route("/me", methods=["GET"])
def me():
    legacy_match = request.args.get("match")
    if legacy_match or request.args.get("tab") == "matches":
        endpoint = "chat.room" if legacy_match else "chat.index"
        values = {"match_id": legacy_match} if legacy_match else {}
        destination = url_for(endpoint, **values)
        if any(key in request.args for key in ("liff.state", "liffClientId", "liffRedirectUri", "code", "error")):
            return render_template("chat/login.html", chat_destination=destination, chat_liff_url=liff_url_for(endpoint, **values))
        return redirect(destination)
    user_id = session.get("line_user_id") or ""
    if not current_app.config["LINE_LOGIN_ENABLED"] or user_id.startswith("anon_") or not session_identity_is_fresh():
        user_id = ""
    preview = None
    if user_id and not session.get("_flashes") and not request.args.get("refresh") and not request.args.get("match"):
        preview = get_activity_preview(user_id)
    resume = request.args.get("resume", "")
    resume_url = _resume_url(resume)
    saved = session.pop("profile_saved", False)
    account_id = current_app.config.get("LINE_OFFICIAL_ACCOUNT_ID", "").strip()
    if not account_id and request.args.get("notification_required") == "1":
        account_id = get_line_official_account_id()
    official_friend_url = "https://line.me/R/ti/p/" + quote(account_id, safe="") if account_id else ""
    return render_template("users/me.html", verified_user_id=user_id, activity_preview=preview,
                           resume=resume if resume_url else "", resume_url=resume_url,
                           profile_saved=saved, official_friend_url=official_friend_url), {"Cache-Control": "no-store"}


@users_bp.route("/me/data", methods=["POST"])
def me_data():
    data = request.get_json(silent=True) or {}
    user_id = (data.get("userId") or data.get("line_user_id") or "").strip()
    if not user_id:
        return jsonify({"ok": False, "message": "userId is required"}), 400
    try:
        user_id = require_verified_line_user_id(user_id)
    except LineAuthError:
        return jsonify({
            "ok": False,
            "code": "line_token_invalid",
            "message": "LINE authentication failed",
        }), 401

    # A request carrying an ID token also bootstraps the authenticated session,
    # so the browser does not need a separate session-sync request first.
    session["line_user_id"] = user_id
    scope = (data.get("scope") or "all").strip().lower()
    if scope not in ("all", "profile", "activity", "posts"):
        return jsonify({"ok": False, "message": "invalid scope"}), 400

    force_refresh = data.get("refresh") is True
    if scope == "profile":
        user, contact_card, cache_hit = get_user_profile_snapshot(
            user_id,
            force_refresh=force_refresh,
        )
        payload = {
            "ok": True,
            "exists": user is not None,
            "user": user or {
                "line_user_id": user_id,
                "display_name": "",
                "business_name": "",
                "user_category": "",
                "area": "",
                "address": "",
                "transport_info": "",
            },
            "contact_card": contact_card or {},
            "cached": cache_hit,
        }
        return jsonify(payload)

    if scope in ("activity", "posts"):
        payload = {
            "ok": True,
            "materials": get_materials_by_line_user_id(user_id),
            "demolition_properties": get_demolition_properties_by_line_user_id(user_id),
        }
        if scope == "activity":
            payload["matching_history"] = get_matching_history_by_user(user_id)
        store_activity_preview(user_id, payload)
    else:
        user, contact_card = get_me_profile_by_line_user_id(user_id)
        payload = {
            "ok": True,
            "exists": user is not None,
            "user": user or {
                "line_user_id": user_id,
                "display_name": "",
                "business_name": "",
                "user_category": "",
                "area": "",
                "address": "",
                "transport_info": "",
            },
            "contact_card": contact_card or {},
        }
        payload.update({
            "materials": get_materials_by_line_user_id(user_id),
            "demolition_properties": get_demolition_properties_by_line_user_id(user_id),
            "matching_history": get_matching_history_by_user(user_id),
        })

    return jsonify(payload)


@users_bp.route("/me/save", methods=["POST"])
def me_save():
    form = request.form.to_dict()
    resume = form.get("resume", "")
    destination = url_for("users.me", tab="profile", resume=resume if _resume_url(resume) else None)
    if _reject_overlong_user_input(form) or _reject_invalid_contact(form):
        return redirect(destination)
    resolved_user_id = _resolve_user_id(form)
    try:
        resolved_user_id = require_verified_line_user_id(resolved_user_id)
    except LineAuthError:
        flash("LINEで本人確認ができませんでした。認証し直してから保存してください。")
        return redirect(destination)

    if not resolved_user_id or resolved_user_id.lower() == "me":
        flash("LINE user ID を取得できませんでした。画面を開き直してください。")
        return redirect(destination)

    form["line_user_id"] = resolved_user_id
    form["user_id"] = resolved_user_id
    form["userid"] = resolved_user_id

    required_fields = ["display_name", "address", "transport_info"]
    for field in required_fields:
        form[field] = form.get(field, "").strip()
    missing = [PROFILE_LABELS[field] for field in required_fields if not form[field]]

    if missing:
        flash("次の必須項目を入力してください。 " + "、".join(missing))
        return redirect(destination)

    exists = get_user_by_line_user_id(resolved_user_id) is not None
    result = update_user(resolved_user_id, form)
    if result:
        _save_contact_card_if_present(resolved_user_id, form)
        refresh_user_profile_cache(resolved_user_id)
        if not exists:
            send_welcome_once(resolved_user_id)

    if result:
        session["completed_draft"] = {"kind": "profile", "owner": resolved_user_id}
        session["profile_saved"] = True
        flash("ユーザー情報を更新しました。" if exists else "ユーザー情報を登録しました。")
    else:
        flash("ユーザー情報の保存に失敗しました。")

    return redirect(destination)


@users_bp.post("/matches/<match_type>/<match_id>/reply")
def reply_to_match(match_type, match_id):
    try:
        user_id = require_verified_line_user_id(_resolve_user_id(request.form))
    except LineAuthError:
        flash("LINEで本人確認ができませんでした。認証し直してから返信してください。")
        return redirect(url_for("chat.room", match_id=match_id))
    reply_id = request.form.get("submission_key", "")
    message = request.form.get("message", "").strip()
    destination = url_for("chat.room", match_id=match_id)
    if not re.fullmatch(r"[0-9a-f]{32}", reply_id) or not 1 <= len(message) <= 500:
        flash("返信は1〜500文字で入力してください。")
        return redirect(destination)
    result = record_match_reply(match_type, match_id, user_id, reply_id, message)
    if result == "missing":
        abort(404)
    if result == "saved":
        notification_sent = deliver_notification(reply_id, sender=send_line_message)
        flash("返信を保存しました。" if notification_sent else "返信を保存しました。LINE通知は再送待ちです。")
    elif result == "closed":
        flash("この問い合わせは終了しています。")
    elif result == "invalid":
        flash("返信を保存できませんでした。内容を確認してからもう一度お試しください。")
    if result in ("saved", "duplicate"):
        session["completed_draft"] = {"kind": f"reply:{match_id}", "owner": user_id}
        destination = url_for("chat.room", match_id=match_id, _anchor="latest-message")
    return redirect(destination)


@users_bp.post("/me/contact/delete")
def delete_contact():
    try:
        user_id = require_verified_line_user_id()
    except LineAuthError:
        abort(401)
    if request.form.get("confirm") != "delete":
        abort(400)
    delete_user_contact(user_id)
    flash("連絡先カードと、あなたが共有した連絡先をアプリから削除しました。")
    return redirect(url_for("users.me", tab="profile", refresh="1"))


@users_bp.route("/matches/<match_type>/<match_id>/share-contact", methods=["GET", "POST"])
def share_contact(match_type, match_id):
    if match_type not in ("material", "request", "viewing"):
        flash("マッチ種別が不正です。")
        return redirect(url_for("users.me"))

    line_user_id = _resolve_user_id(request.form)
    try:
        line_user_id = require_verified_line_user_id(line_user_id)
    except LineAuthError:
        flash("LINEで本人確認を済ませてから、連絡先を共有してください。")
        return redirect(url_for("chat.room", match_id=match_id))

    if not line_user_id:
        flash("LINE user ID を取得できませんでした。")
        return redirect(url_for("users.me"))

    _, match = get_matching_history_by_id(match_id, match_type)
    if not match or line_user_id not in (match["provider_user_id"], match["requester_user_id"]):
        abort(404)
    if match["status"] in ("成立", "辞退"):
        flash("この問い合わせは終了しています。")
        return redirect(url_for("chat.room", match_id=match_id))
    target_id = match["requester_user_id"] if match["provider_user_id"] == line_user_id else match["provider_user_id"]
    card = get_contact_card_by_user(line_user_id)
    if request.method == "POST" and request.form.get("action") == "save_contact":
        if _reject_overlong_user_input(request.form) or _reject_invalid_contact(request.form, required=True):
            return redirect(url_for("users.share_contact", match_type=match_type, match_id=match_id, edit="1"))
        upsert_contact_card(line_user_id, request.form)
        refresh_user_profile_cache(line_user_id)
        return redirect(url_for("users.share_contact", match_type=match_type, match_id=match_id))
    if not card or not card.get("contact_value") or request.args.get("edit") == "1":
        target = get_user_by_line_user_id(target_id) or {}
        return render_template("users/share_contact.html", match=match, card=card or {}, editing=True,
            target_name=target.get("business_name") or target.get("display_name") or "相手")
    if request.method == "GET" or not request.form.get("contact_version"):
        target = get_user_by_line_user_id(target_id) or {}
        response = make_response(render_template("users/share_contact.html", match=match, card=card,
            target_name=target.get("business_name") or target.get("display_name") or "マッチ相手",
            contact_version=contact_card_version(card)))
        response.headers["Cache-Control"] = "no-store"
        return response

    share_result, error = record_contact_share(match_id, match_type, line_user_id, request.form["contact_version"])
    if error == "contact_card_changed":
        flash("連絡先が更新されています。内容をもう一度確認してください。")
        return redirect(url_for("users.share_contact", match_type=match_type, match_id=match_id))
    if error == "contact_card_missing":
        flash("連絡先カードを入力してから共有してください。")
        return redirect(url_for("chat.room", match_id=match_id))
    if error == "contact_card_inactive":
        flash("連絡先カードが共有停止中です。")
        return redirect(url_for("chat.room", match_id=match_id))
    if error == "match_closed":
        flash("この問い合わせは終了しています。")
        return redirect(url_for("chat.room", match_id=match_id))
    if error:
        flash("連絡先カードの共有に失敗しました。")
        return redirect(url_for("chat.room", match_id=match_id))

    notification_sent = deliver_notification(share_result["contact_share_id"], sender=send_line_message)

    if notification_sent:
        flash("連絡先カードを共有し、相手へLINE通知を送信しました。")
    else:
        flash(
            "連絡先カードは共有履歴に保存しましたが、相手へのLINE通知に失敗しました。"
            "必要に応じて運営者へ連絡してください。"
        )
    return redirect(url_for("chat.room", match_id=match_id))


@users_bp.route("/matches/<match_type>/<match_id>/status", methods=["POST"])
def update_match_status(match_type, match_id):
    if match_type not in ("material", "request", "viewing"):
        flash("マッチ種別が不正です。")
        return redirect(url_for("chat.index"))

    status = (request.form.get("status") or "").strip()
    if status not in MATCH_STATUS_OPTIONS:
        flash("マッチング状態が不正です。")
        return redirect(url_for("chat.room", match_id=match_id))

    line_user_id = _resolve_user_id(request.form)
    try:
        line_user_id = require_verified_line_user_id(line_user_id)
    except LineAuthError:
        flash("LINEで本人確認を済ませてから、やり取りの状態を変更してください。")
        return redirect(url_for("chat.room", match_id=match_id))

    updated_match = update_matching_status(
        match_id,
        match_type,
        line_user_id,
        status,
        expected_status=request.form.get("expected_status"),
        completion_action=request.form.get("completion_action", "keep"),
        expected_updated_at=request.form.get("expected_updated_at"),
    )
    if not updated_match:
        flash("状態が変更されたか、この操作を行えません。最新の内容を確認して、もう一度お試しください。")
        return redirect(url_for("chat.room", match_id=match_id))

    notification_sent = deliver_notification(updated_match["notification_id"], sender=send_line_message)

    status_label = {"成立": "完了", "辞退": "見送り", "連絡・調整中": "相談中", "未対応": "問い合わせ受付"}.get(status, status)
    if notification_sent:
        flash(f"問い合わせを「{status_label}」にして、相手へLINE通知を送信しました。")
    else:
        flash(
            f"問い合わせは「{status_label}」にしましたが、相手へのLINE通知に失敗しました。"
            "必要に応じて運営者へ連絡してください。"
        )
    return redirect(url_for("chat.room", match_id=match_id))
