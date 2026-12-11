import os
import logging
import re
import secrets
import time
from datetime import datetime

import truststore
from flask import Flask, abort, g, jsonify, render_template, request, session
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from werkzeug.middleware.proxy_fix import ProxyFix

from app.routes.materials import materials_bp
from app.routes.users import me, users_bp
from app.routes.link import link_bp
from app.routes.callback import callback_bp
from app.routes.chat import chat_bp
from app.routes.admin import admin_bp
from app.routes.support import signed_in_support_user, support_admin_id, support_bp, support_match_context
from app.config import Config
from app.services.db_service import init_database, _normalize_database_url
from app.services.image_service import image_delivery_url
from app.services.liff_service import liff_url_for
from app.services.liff_diagnostics import DIAGNOSTIC_SCHEMA
from app.services.line_service import build_line_official_account_message_url
from app.services.line_auth_service import LineAuthUnavailable, session_identity_is_fresh
from app.services.rate_limit_service import allow_request


def create_app():
    logging.basicConfig(level=logging.INFO)
    truststore.inject_into_ssl()

    app = Flask(__name__)
    app.add_template_filter(image_delivery_url, "image_delivery")
    app.config.from_object(Config)
    proxy_hops = app.config["TRUSTED_PROXY_HOPS"]
    if not 0 <= proxy_hops <= 10:
        raise RuntimeError("TRUSTED_PROXY_HOPS must be between 0 and 10")
    if proxy_hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxy_hops, x_proto=0,
            x_host=0, x_port=0, x_prefix=0)
    app.config["LIFF_ID"] = str(app.config.get("LIFF_ID") or "").strip()
    app.config["ADMIN_LINE_USER_ID"] = str(app.config.get("ADMIN_LINE_USER_ID") or "").strip()
    if app.config["CONTACT_SHARE_RETENTION_DAYS"] < 1:
        raise RuntimeError("CONTACT_SHARE_RETENTION_DAYS must be positive")
    if app.config["PRODUCTION"]:
        if (
            app.config["ALLOW_INSECURE_DEV_CONFIG"]
            or not app.config["LINE_LOGIN_ENABLED"]
            or not app.config["SECURITY_REQUIRE_LINE_ID_TOKEN"]
            or app.config["LIFF_DEBUG_LOGGING"]
            or os.getenv("FLASK_DEBUG", "").lower() in ("1", "true", "yes", "on")
        ):
            raise RuntimeError("Development and guest settings must be disabled in production")
        required = ("LIFF_ID", "LINE_CHANNEL_ID", "LINE_CHANNEL_SECRET", "LINE_CHANNEL_ACCESS_TOKEN")
        if any(not str(app.config.get(key, "")).strip() for key in required):
            raise RuntimeError("Production LINE settings are incomplete")
        with app.app_context():
            try:
                database = make_url(_normalize_database_url(app.config["DATABASE_URL"]))
            except ArgumentError:
                raise RuntimeError("Production database configuration is invalid") from None
        if database.get_backend_name() != "postgresql" or database.query.get("sslmode") not in ("require", "verify-ca", "verify-full"):
            raise RuntimeError("Production requires PostgreSQL with TLS")
    app.logger.info(
        "[LINE CONFIG] login_enabled=%s liff_id_present=%s liff_id_length=%d",
        app.config["LINE_LOGIN_ENABLED"],
        bool(app.config["LIFF_ID"]),
        len(app.config["LIFF_ID"]),
    )
    if app.config["LINE_LOGIN_ENABLED"] and not app.config["LIFF_ID"]:
        app.logger.error(
            "[LINE CONFIG] LIFF_ID is missing; LINE pages cannot initialize LIFF"
        )
    secret_key = app.config.get("SECRET_KEY") or ""
    if (
        (secret_key == "dev-secret" or len(secret_key) < 32)
        and not app.config["ALLOW_INSECURE_DEV_CONFIG"]
    ):
        raise RuntimeError(
            "FLASK_SECRET_KEY must be set to a random value of at least 32 characters. "
            "Set ALLOW_INSECURE_DEV_CONFIG=true only for isolated local development."
        )
    if (
        not app.config["SESSION_COOKIE_SECURE"]
        and not app.config["ALLOW_INSECURE_DEV_CONFIG"]
    ):
        raise RuntimeError(
            "SESSION_COOKIE_SECURE must be true. "
            "Set ALLOW_INSECURE_DEV_CONFIG=true only for isolated local development."
        )

    app.config["UPLOAD_FOLDER"] = os.path.join(app.root_path, "static", "uploads")
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    init_database(app)

    app.register_blueprint(materials_bp)
    app.register_blueprint(users_bp)
    app.register_blueprint(link_bp)
    app.register_blueprint(callback_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(support_bp)
    app.register_blueprint(chat_bp)

    @app.cli.command("send-notifications")
    def send_notifications():
        """Deliver up to 100 due notifications; schedule every five minutes."""
        from app.services.notification_service import drain_notifications
        print(f"Delivered: {drain_notifications()}")

    @app.cli.command("clean-upload-jobs")
    def clean_upload_jobs_command():
        """Reconcile tracked uploads older than 24 hours; schedule daily."""
        from app.routes.materials import clean_upload_jobs
        from app.services.maintenance_service import clean_operational_data
        print(f"Reconciled: {clean_upload_jobs()}")
        print(f"Operational cleanup: {clean_operational_data()}")

    @app.cli.command("clean-operational-data")
    def clean_operational_data_command():
        """Remove a bounded batch of expired operational data."""
        from app.services.maintenance_service import clean_operational_data
        print(clean_operational_data())

    @app.errorhandler(413)
    def upload_too_large(error):
        return render_template("error.html", message="写真の合計サイズが大きすぎます。写真を減らすか、小さいサイズで選び直してください。"), 413

    @app.errorhandler(500)
    def server_error(error):
        return render_template("error.html", message="処理を完了できませんでした。マイページで保存状況を確認してから、再度お試しください。"), 500

    @app.errorhandler(LineAuthUnavailable)
    def line_auth_unavailable(error):
        message = "LINE認証に一時的につながりません。少し待ってから再試行してください。"
        headers = {"Retry-After": "10", "Cache-Control": "no-store"}
        if request.is_json or request.path.startswith("/link/") or request.accept_mimetypes.best == "application/json":
            return jsonify(ok=False, code="line_auth_unavailable", message=message), 503, headers
        return render_template("error.html", message=message), 503, headers

    @app.context_processor
    def inject_liff_id():
        from app.services.location_service import PUBLIC_SETTLEMENTS
        def csrf_token():
            token = session.get("_csrf_token")
            if not token:
                token = secrets.token_urlsafe(32)
                session["_csrf_token"] = token
            return token

        return {
            "LIFF_ID": app.config["LIFF_ID"],
            "PUBLIC_SETTLEMENTS": PUBLIC_SETTLEMENTS,
            "LINE_LOGIN_ENABLED": app.config["LINE_LOGIN_ENABLED"],
            "LIFF_DEBUG_LOGGING": app.config["LIFF_DEBUG_LOGGING"],
            "LIFF_DIAGNOSTIC_SCHEMA": DIAGNOSTIC_SCHEMA,
            "USER_INFO_CACHE_SECONDS": app.config["USER_INFO_CACHE_SECONDS"],
            "CONTACT_SHARE_RETENTION_DAYS": app.config["CONTACT_SHARE_RETENTION_DAYS"],
            "liff_url_for": liff_url_for,
            "csrf_token": csrf_token,
            "new_submission_key": lambda: secrets.token_hex(16),
            "completed_draft": session.pop("completed_draft", None),
        }

    @app.template_filter("date_jp")
    def date_jp(value):
        if not value:
            return ""

        text = str(value).strip()
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d",
            "%Y/%m/%d %H:%M:%S",
            "%Y/%m/%d",
        ):
            try:
                parsed = datetime.strptime(text[:19], fmt)
                return f"{parsed.year}年{parsed.month}月{parsed.day}日"
            except ValueError:
                continue

        return text.split(" ")[0]

    @app.template_filter("size_display")
    def size_display(value):
        if not value:
            return ""

        text = str(value).strip()
        text = text.replace("＊", "*").replace("✕", "x").replace("×", "x")
        text = re.sub(r"\s*[xX*]\s*", "×", text)
        text = re.sub(r"([A-Za-zφ□])\s+(?=\d)", r"\1", text)
        text = re.sub(r"(?<=\d)\s+(?=[A-Za-zφ□])", "", text)
        text = re.sub(r"\s+", " ", text)
        return text

    @app.before_request
    def expire_identity():
        if session.get("line_user_id") and not session_identity_is_fresh():
            if str(session["line_user_id"]).startswith("anon_"):
                # Retain migration provenance without treating it as authenticated.
                session["legacy_guest_user_id"] = session["line_user_id"]
            session.pop("line_user_id", None)
            session.pop("line_authenticated_at", None)

    @app.before_request
    def protect_from_csrf():
        if request.method in ("GET", "HEAD", "OPTIONS", "TRACE"):
            return None

        exempt_endpoints = {
            "callback.callback",
            "link.liff_link",
            "link.liff_debug",
        }
        if request.endpoint in exempt_endpoints:
            return None

        expected_token = session.get("_csrf_token", "")
        supplied_token = (
            request.form.get("_csrf_token")
            or request.headers.get("X-CSRF-Token")
            or ""
        )
        if not expected_token or not supplied_token or not secrets.compare_digest(expected_token, supplied_token):
            app.logger.warning(
                "[CSRF] rejected method=%s path=%s endpoint=%s reason=%s",
                request.method,
                request.path,
                request.endpoint,
                "session_token_missing" if not expected_token else "form_token_missing" if not supplied_token else "token_mismatch",
            )
            abort(400)

        return None

    @app.before_request
    def limit_sensitive_requests():
        if request.method != "POST":
            return None
        endpoint = request.endpoint or ""
        limits = {
            "link.liff_link": (30, 60),
            "link.liff_debug": (30, 60),
            "materials.interest": (20, 3600),
            "materials.visit_interest": (20, 3600),
            "materials.report_post": (10, 3600),
            "users.share_contact": (20, 3600),
            "users.delete_contact": (20, 3600),
            "users.update_match_status": (60, 3600),
            "users.reply_to_match": (30, 3600),
            "support.submit": (10, 3600),
            "materials.submit": (20, 3600),
            "materials.submit_request": (20, 3600),
            "materials.submit_demolition": (20, 3600),
        }
        if endpoint not in limits:
            return None
        if endpoint == "link.liff_debug" and not app.config["LIFF_DEBUG_LOGGING"]:
            return None
        limit, seconds = limits[endpoint]
        principal = (request.remote_addr or "unknown") if endpoint.startswith("link.") else session.get("line_user_id", request.remote_addr or "unknown")
        if not allow_request(endpoint, principal, limit, seconds):
            retry_after = seconds - int(time.time()) % seconds
            app.logger.warning("[RATE LIMIT] endpoint=%s limit=%s window_seconds=%s proxy_hops=%s forwarded_present=%s",
                endpoint, limit, seconds, proxy_hops, bool(request.headers.get("X-Forwarded-For")))
            message = f"送信回数の上限に達しました。{retry_after}秒ほど待ってから再度お試しください。"
            headers = {"Retry-After": str(retry_after), "Cache-Control": "no-store"}
            if endpoint.startswith("link."):
                return jsonify(ok=False, code="rate_limited", message=message, retry_after=retry_after), 429, headers
            return message, 429, headers

    @app.before_request
    def log_debug_request():
        if (
            app.config["LIFF_DEBUG_LOGGING"]
            and request.path.startswith(("/link", "/users/me", "/callback"))
            and request.path != "/link/liff-debug"
        ):
            trace_id = request.headers.get("X-LIFF-Trace-ID", "")
            trace_id = re.sub(r"[^A-Za-z0-9_-]", "", trace_id)[:64] or "none"
            g.liff_debug_started_at = time.perf_counter()
            g.liff_debug_trace_id = trace_id
            app.logger.info(
                "[REQUEST DEBUG] started method=%s endpoint=%s trace=%s",
                request.method,
                request.endpoint,
                trace_id,
            )

    @app.after_request
    def add_security_headers(response):
        if app.config["PRODUCTION"]:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        debug_started_at = getattr(g, "liff_debug_started_at", None)
        if debug_started_at is not None:
            app.logger.info(
                "[REQUEST DEBUG] completed method=%s endpoint=%s trace=%s "
                "status=%s duration_ms=%d",
                request.method,
                request.endpoint,
                getattr(g, "liff_debug_trace_id", "none"),
                response.status_code,
                round((time.perf_counter() - debug_started_at) * 1000),
            )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://static.line-scdn.net; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob: https:; "
            "connect-src 'self' https://api.line.me https://access.line.me https://*.line.me; "
            "frame-src https://liff.line.me https://access.line.me https://*.line.me; "
            "base-uri 'self'; "
            "form-action 'self';",
        )
        return response

    @app.route("/")
    def index():
        return me()

    @app.route("/guide")
    def usage_guide():
        return help_page()

    @app.route("/help")
    def help_page():
        support_user = signed_in_support_user()
        return render_template(
            "help.html", support_url=build_line_official_account_message_url(""),
            support_enabled=bool(support_admin_id()), support_signed_in=bool(support_user),
            match_context=support_match_context(request.args.get("about", ""), support_user),
        ), {"Cache-Control": "no-store"}

    @app.route("/about")
    def homepage():
        from urllib.parse import quote

        account_id = str(app.config.get("LINE_OFFICIAL_ACCOUNT_ID") or "").strip()
        friend_url = (
            "https://line.me/R/ti/p/" + quote(account_id, safe="")
            if account_id else ""
        )
        return render_template("home.html", friend_url=friend_url)

    return app
