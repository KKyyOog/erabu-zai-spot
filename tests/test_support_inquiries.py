import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import select, update

import test_workflows as fixtures
from app.services import db_service as db
from app.services.notification_service import drain_notifications


class SupportInquiryTests(unittest.TestCase):
    setUpClass = classmethod(lambda cls: fixtures.WorkflowTestCase.setUpClass())
    tearDown = fixtures.WorkflowTestCase.tearDown
    authenticate = fixtures.WorkflowTestCase.authenticate

    def setUp(self):
        fixtures.WorkflowTestCase.setUp(self)
        self.app.config.update(LINE_LOGIN_ENABLED=True, ADMIN_LINE_USER_ID="U-operator",
                               LINE_OFFICIAL_ACCOUNT_ID="@fixture-support")
        self.authenticate("U-customer")

    def submit(self, key=None, message="<b>問い合わせ本文</b>"):
        return self.client.post("/help/inquiries", data={
            "_csrf_token": self.csrf_token, "submission_key": key or uuid4().hex, "message": message,
        })

    def reply(self, path, message="返信の本文"):
        return self.client.post(path, data={"_csrf_token": self.csrf_token, "reply": message})

    def test_receipt_and_reply_use_fixed_destinations_and_private_pages(self):
        sender = self.enterContext(patch("app.services.notification_service.send_line_message", return_value=True))
        key = uuid4().hex
        receipt = self.submit(key)
        self.assertEqual(receipt.status_code, 303)
        self.assertEqual(self.submit(key).location, receipt.location)
        self.assertEqual(sender.call_count, 1)
        target, notification = sender.call_args.args
        self.assertEqual(target, "U-operator")
        admin_path = "/admin/support/" + receipt.location.rsplit("/", 1)[-1]
        self.assertIn(admin_path, notification)
        self.assertNotIn("問い合わせ本文", notification)
        self.assertEqual(self.client.get(admin_path).status_code, 401)

        self.authenticate("U-someone-else")
        self.assertEqual(self.client.get(receipt.location).status_code, 404)
        self.assertNotIn("問い合わせ本文", self.client.get("/help/inquiries").get_data(as_text=True))
        self.assertEqual(self.reply(admin_path).status_code, 403)

        self.authenticate("U-operator")
        self.assertIn("問い合わせ本文", self.client.get("/admin/support").get_data(as_text=True))
        self.assertIn("&lt;b&gt;問い合わせ本文&lt;/b&gt;", self.client.get(admin_path).get_data(as_text=True))
        self.assertEqual(self.reply(admin_path).status_code, 303)
        self.assertEqual(self.reply(admin_path, "重複送信").status_code, 303)
        self.assertEqual(sender.call_count, 2)
        self.assertNotIn("問い合わせ本文", self.client.get("/admin/support").get_data(as_text=True))
        target, notification = sender.call_args.args
        self.assertEqual(target, "U-customer")
        self.assertIn(receipt.location, notification)
        self.assertNotIn("返信の本文", notification)

        self.authenticate("U-customer")
        detail = self.client.get(receipt.location)
        self.assertEqual(detail.headers["Cache-Control"], "no-store")
        self.assertIn("返信の本文", detail.get_data(as_text=True))
        self.assertNotIn("重複送信", detail.get_data(as_text=True))

    def test_queue_is_durable_when_initial_line_delivery_fails(self):
        sender = self.enterContext(patch("app.services.notification_service.send_line_message", side_effect=[False, True]))
        receipt = self.submit()
        self.assertEqual(receipt.status_code, 303)
        self.assertEqual(self.client.get(receipt.location).status_code, 200)
        with self.app.app_context(), db._engine().begin() as conn:
            pending = conn.execute(select(db.notification_outbox)).mappings().one()
            self.assertEqual(pending["status"], "pending")
            conn.execute(update(db.notification_outbox).values(next_attempt_at=0))
        with self.app.app_context():
            self.assertEqual(drain_notifications(), 1)
        self.assertEqual(sender.call_args_list[0], sender.call_args_list[1])

    def test_form_requires_authentication_csrf_and_valid_message(self):
        self.assertIn("運営に送信する", self.client.get("/help").get_data(as_text=True))
        self.assertEqual(self.client.post("/help/inquiries", data={"message": "本文"}).status_code, 400)
        self.assertEqual(self.submit(message="x" * 2001).status_code, 400)
        self.assertEqual(self.submit(message="   ").status_code, 400)
        with self.client.session_transaction() as session:
            session["line_authenticated_at"] = 0
        self.assertEqual(self.submit().status_code, 303)
        self.assertEqual(self.client.get("/help/inquiries").status_code, 401)
        with self.app.app_context(), db._engine().connect() as conn:
            self.assertEqual(conn.execute(select(db.support_inquiries)).all(), [])

    def test_stale_admin_session_requires_fresh_line_authentication(self):
        self.authenticate("U-operator")
        with self.client.session_transaction() as session:
            session["line_authenticated_at"] = int(time.time()) - self.app.config["ADMIN_SESSION_SECONDS"] - 1
        response = self.client.get("/admin/support")
        self.assertEqual(response.status_code, 401)
        self.assertIn("window.REQUIRE_FRESH_LINE_SESSION = true", response.get_data(as_text=True))
