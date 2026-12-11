import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from sqlalchemy import select, update

from app.services import db_service as db
import test_workflows as fixtures


class InquiryContinuityTests(unittest.TestCase):
    setUpClass = classmethod(lambda cls: fixtures.WorkflowTestCase.setUpClass())
    setUp = fixtures.WorkflowTestCase.setUp
    tearDown = fixtures.WorkflowTestCase.tearDown
    authenticate = fixtures.WorkflowTestCase.authenticate
    post_form = fixtures.WorkflowTestCase.post_form

    def make_post(self, kind):
        with self.app.app_context():
            if kind == "viewing":
                return db.append_demolition_property({
                    "line_user_id": "owner", "property_name": "見学対象", "location": "知名町",
                })
            return db.append_material({
                "line_user_id": "owner", "title": "相談対象", "location": "知名町",
                "post_type": "request" if kind == "request" else "offer",
            })

    def test_resumes_registration_and_validates_return_target(self):
        self.authenticate("visitor")
        self.app.config["LINE_LOGIN_ENABLED"] = True
        fields = {"display_name": "島の利用者", "address": "知名町",
                  "transport_info": "相談したい", "resume": "request"}
        with patch("app.routes.users.send_welcome_once"):
            response = self.post_form("/users/me/save", fields, follow_redirects=True)
            self.assertIn('href="/materials/register/request">選んだ投稿の入力を続ける', response.text)
            invalid = self.post_form("/users/me/save", {**fields, "address": "  "}, follow_redirects=True)
            self.assertIn("次の必須項目を入力してください。 主な活動エリア", invalid.text)
            self.assertIn('name="resume" value="request"', invalid.text)
            self.assertNotIn("選んだ投稿の入力を続ける", invalid.text)
            external = self.post_form("/users/me/save", {**fields, "resume": "https://example.com"})
            self.assertEqual(external.location, "/users/me?tab=profile")

    def test_reuses_open_inquiries_for_all_post_types_and_allows_reopening_after_close(self):
        self.authenticate("visitor")
        with self.app.app_context():
            db.set_line_friendship("visitor", True)
        for kind in ("material", "request", "viewing"):
            with self.subTest(kind=kind):
                entry = self.make_post(kind)
                path, fields = ("/materials/demolitions/visit-interest", {
                    "property_id": entry, "visit_time": "日曜の午後", "message": "車で行きます",
                }) if kind == "viewing" else ("/materials/interest", {"material_id": entry, "message": "相談希望"})
                with patch("app.routes.materials.send_line_message", return_value=True) as send:
                    first = self.post_form(path, fields, follow_redirects=True)
                    with self.app.app_context(), db._engine().begin() as conn:
                        match_id = db.get_open_match_id(kind, entry, "visitor")
                        conn.execute(update(db.matching_history).where(db.matching_history.c.match_id == match_id)
                                     .values(created_at="2025-01-01 00:00:00"))
                    self.assertIn(f"match={match_id}", first.text)
                    detail_url = f"/materials/demolitions/{entry}" if kind == "viewing" else f"/materials/{entry}"
                    detail = self.client.get(detail_url)
                    self.assertEqual(detail.headers["Cache-Control"], "private, no-store")
                    self.assertIn(f"match={match_id}", detail.text)
                    second = self.post_form(path, fields)
                    self.assertEqual(parse_qs(urlsplit(second.location).query)["match"], [match_id])
                    send.assert_called_once()
                    with self.app.app_context():
                        _, match = db.get_matching_history_by_id(match_id, kind)
                        if kind == "viewing":
                            self.assertIn("候補日時：日曜の午後\n車で行きます", match["message"])
                        db.update_matching_status(match_id, kind, "owner", "辞退")
                    self.post_form(path, fields)
                    self.assertEqual(send.call_count, 2)

    def test_reply_is_private_idempotent_and_saved_when_notification_fails(self):
        post_id = self.make_post("material")
        with self.app.app_context():
            match_id = db.append_matching_history({
                "material_id": post_id, "provider_user_id": "owner", "requester_user_id": "visitor",
            })
        path = f"/users/matches/material/{match_id}/reply"
        key = uuid4().hex
        fields = {"message": "  土曜の午後なら受け取れます。  ", "submission_key": key}
        self.authenticate("other")
        self.assertEqual(self.post_form(path, fields).status_code, 404)
        self.authenticate("visitor")
        self.assertEqual(self.client.post(path, data=fields).status_code, 400)
        with patch("app.routes.users.send_line_message", return_value=False) as send:
            first = self.post_form(path, fields, follow_redirects=True)
            self.assertIn("返信を保存しました。LINE通知は再送待ちです。", first.text)
            self.assertIn(f"match={match_id}", first.request.path + "?" + first.request.query_string.decode())
            self.post_form(path, fields)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0], "owner")
            self.assertNotIn(fields["message"].strip(), send.call_args.args[1])
        with self.app.app_context():
            history = db.get_matching_history_by_user("owner")
            self.assertEqual(history[0]["status"], "連絡・調整中")
            self.assertEqual(history[0]["replies"][0]["message"], fields["message"].strip())
            self.assertFalse(history[0]["replies"][0]["sent"])
            self.assertTrue(db.get_matching_history_by_user("visitor")[0]["replies"][0]["sent"])
            self.assertEqual(db.get_matching_history_by_user("other"), [])
            db.update_matching_status(match_id, "material", "owner", "成立")
        closed = self.post_form(path, {**fields, "submission_key": uuid4().hex}, follow_redirects=True)
        self.assertIn("この問い合わせは終了しています。", closed.text)
        with self.app.app_context(), db._engine().connect() as conn:
            self.assertEqual(len(conn.execute(select(db.match_replies)).all()), 1)

    def test_support_receives_reference_from_a_participant_only(self):
        self.app.config.update(LINE_LOGIN_ENABLED=True, ADMIN_LINE_USER_ID="admin")
        entry = self.make_post("material")
        with self.app.app_context():
            match_id = db.append_matching_history({
                "material_id": entry, "provider_user_id": "owner", "requester_user_id": "visitor",
            })
        fields = {"submission_key": uuid4().hex, "message": "進め方を相談したい", "about": f"material:{match_id}"}
        self.authenticate("other")
        self.assertEqual(self.post_form("/help/inquiries", fields).status_code, 400)
        self.authenticate("visitor")
        form = self.client.get("/help/inquiries", query_string={"about": fields["about"]})
        self.assertIn("相談する投稿：相談対象", form.text)
        receipt = self.post_form("/help/inquiries", fields, follow_redirects=True)
        self.assertIn("投稿への問い合わせ番号：" + match_id, receipt.text)
        self.assertIn(fields["message"], receipt.text)
