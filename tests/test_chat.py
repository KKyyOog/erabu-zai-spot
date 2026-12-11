import unittest
from uuid import uuid4

import test_workflows as fixtures
from app.services import db_service as db


class ChatTests(unittest.TestCase):
    setUpClass = classmethod(lambda cls: fixtures.WorkflowTestCase.setUpClass())
    tearDown = fixtures.WorkflowTestCase.tearDown
    authenticate = fixtures.WorkflowTestCase.authenticate
    add_user = fixtures.WorkflowTestCase.add_user

    def setUp(self):
        fixtures.WorkflowTestCase.setUp(self)
        self.app.config["LINE_LOGIN_ENABLED"] = True
        self.add_user("owner", "木工所")
        self.add_user("visitor", "山田")
        with self.app.app_context():
            self.post = db.append_material({"title": "角材の投稿", "line_user_id": "owner", "location": "和泊町"})
            self.match = self.create_match("visitor", "角材を譲ってください")
            self.other = self.create_match("another", "別の人との相談")

    def create_match(self, requester, message):
        return db.append_matching_history({
            "material_id": self.post, "provider_user_id": "owner",
            "requester_user_id": requester, "message": message,
        })

    def test_list_groups_by_next_action_and_shows_only_the_latest_preview(self):
        with self.app.app_context():
            db.record_match_reply("material", self.match, "owner", uuid4().hex, "古い返信")
            db.record_match_reply("material", self.match, "visitor", uuid4().hex, "新しい返答")
            db.update_matching_status(self.other, "material", "owner", "辞退")
        self.authenticate("owner")
        page = self.client.get("/chat")
        self.assertEqual(page.status_code, 200)
        self.assertIn("no-store", page.headers["Cache-Control"])
        self.assertIn("返信できるチャット", page.text)
        self.assertIn("相手から返信あり", page.text)
        self.assertIn("新しい返答", page.text)
        self.assertNotIn("古い返信", page.text)
        self.assertLess(page.text.index(f'/chat/{self.match}'), page.text.index(f'/chat/{self.other}'))
        self.assertIn("完了・見送り", page.text)
        self.authenticate("visitor")
        page = self.client.get("/chat")
        self.assertIn("相手の返答待ち", page.text)
        self.assertNotIn(self.other, page.text)

    def test_room_has_one_conversation_and_only_the_owner_can_close_the_post(self):
        self.authenticate("owner")
        page = self.client.get(f"/chat/{self.match}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("no-store", page.headers["Cache-Control"])
        self.assertIn(f'href="/materials/{self.post}"', page.text)
        self.assertIn("角材を譲ってください", page.text)
        self.assertNotIn("別の人との相談", page.text)
        self.assertIn('name="expected_updated_at"', page.text)
        self.assertIn('name="completion_action"', page.text)
        self.assertIn("ほかに進行中のチャットが1件", page.text)
        self.authenticate("visitor")
        self.assertNotIn('name="completion_action"', self.client.get(f"/chat/{self.match}").text)
        self.assertEqual(self.client.get(f"/chat/{self.other}").status_code, 404)
        self.authenticate("outside")
        self.assertEqual(self.client.get(f"/chat/{self.match}").status_code, 404)

    def test_messages_are_escaped_and_finished_rooms_cannot_send_or_share(self):
        with self.app.app_context():
            db.record_match_reply("material", self.match, "owner", uuid4().hex, "<script>test</script>")
            db.append_contact_share_log({
                "match_id": self.match, "match_type": "material", "from_user_id": "owner", "to_user_id": "visitor",
                "shared_contact_method": "LINE", "shared_contact_value": "javascript:alert(1)",
                "shared_message": "<img src=x>",
            })
            db.update_matching_status(self.match, "material", "owner", "成立")
        self.authenticate("visitor")
        self.client.get("/chat")
        page = self.client.get(f"/chat/{self.match}").text
        self.assertIn("&lt;script&gt;test&lt;/script&gt;", page)
        self.assertIn("&lt;img src=x&gt;", page)
        self.assertNotIn('href="javascript:', page)
        self.assertNotIn(f'/users/matches/material/{self.match}/reply', page)
        self.assertNotIn(f'/users/matches/material/{self.match}/share-contact', page)
        self.assertNotIn(f'/users/matches/material/{self.match}/status', page)

    def test_old_notification_links_and_login_keep_the_same_room(self):
        path = f"/chat/{self.match}"
        old_url = f"/users/me?tab=matches&match={self.match}&refresh=1"
        self.assertEqual(self.client.get(old_url).location, path)
        self.assertEqual(self.client.get("/users/me?tab=matches").location, "/chat")
        callback = self.client.get(old_url + "&liffClientId=test")
        self.assertIn(f'const chatDestination = "{path}"', callback.text)
        login = self.client.get(path)
        self.assertEqual(login.status_code, 401)
        self.assertIn(f'test-liff-id{path}', login.text)
        self.assertNotIn("角材を譲ってください", login.text)
        self.authenticate("visitor")
        self.assertIn("角材を譲ってください", self.client.get(old_url, follow_redirects=True).text)
