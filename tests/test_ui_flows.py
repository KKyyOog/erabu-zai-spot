import re
import unittest
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from sqlalchemy import select

import test_workflows as fixtures
from app.services import db_service as db


class UiFlowTestCase(unittest.TestCase):
    setUpClass = classmethod(lambda cls: fixtures.WorkflowTestCase.setUpClass())
    setUp = fixtures.WorkflowTestCase.setUp
    tearDown = fixtures.WorkflowTestCase.tearDown
    authenticate = fixtures.WorkflowTestCase.authenticate
    post_form = fixtures.WorkflowTestCase.post_form
    add_user = fixtures.WorkflowTestCase.add_user

    def test_bottom_navigation_and_help_destinations(self):
        destinations = {
            '/materials/list': 'すぽっと',
            '/materials/register': '＋',
            '/users/me': 'マイページ',
            '/chat': 'チャット',
        }
        self.authenticate('visitor')
        for path, label in destinations.items():
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                html = response.get_data(as_text=True)
                navigation = re.search(r'<nav class="main-navigation".*?</nav>', html, re.S).group()
                current = re.search(r'<a [^>]*aria-current="page"[^>]*>.*?</a>', navigation, re.S).group()
                self.assertIn('aria-label="＋ 投稿する"' if label == '＋' else f'>{label}</span>', current)
                self.assertEqual(navigation.count('aria-current="page"'), 1)
                self.assertEqual(navigation.count('<svg '), 4)
                self.assertEqual(re.findall(r'href="([^"]+)"', navigation), list(destinations))
        my_page = self.client.get('/users/me?tab=help').text
        self.assertIn('id="help-panel"', my_page)
        self.assertIn('href="/help#support-title"', my_page)
        self.assertNotIn('id="matching-history-container"', my_page)
        guide = self.client.get('/guide').get_data(as_text=True)
        help_page = self.client.get('/help').get_data(as_text=True)
        for html in (guide, help_page):
            self.assertIn('使い方・困ったとき', html)
            self.assertIn('余っている材は「材わたし」', html)
            self.assertIn('初めての登録・画面が進まないとき', html)

    def test_public_listing_and_detail_hide_street_address(self):
        with self.app.app_context():
            entry = db.append_material({
                "line_user_id": "owner", "title": "公開場所の確認用",
                "location_visibility": "settlement",
                "location": "〒891-9101 鹿児島県大島郡和泊町字国頭98765番地 非公開アパート101号",
            })
        for path in ("/materials/list", f"/materials/{entry}"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                html = response.get_data(as_text=True)
                self.assertIn("和泊町 国頭", html)
                for private in ("891-9101", "98765", "非公開アパート", "101号"):
                    self.assertNotIn(private, html)

    def test_help_uses_the_linked_official_account_when_no_id_is_configured(self):
        self.app.config['LINE_OFFICIAL_ACCOUNT_ID'] = ''
        with patch('app.services.line_service.MessagingApi') as api:
            api.return_value.get_bot_info.return_value = SimpleNamespace(basic_id='@fixture-account')
            self.assertIn('https://line.me/R/oaMessage/%40fixture-account/', self.client.get('/help').get_data(as_text=True))
            self.assertIn('https://line.me/R/oaMessage/%40fixture-account/', self.client.get('/guide').get_data(as_text=True))
            api.return_value.get_bot_info.assert_called_once_with(_request_timeout=(2, 3))

    def test_help_retries_later_when_the_official_account_api_is_unavailable(self):
        self.app.config['LINE_OFFICIAL_ACCOUNT_ID'] = ''
        with patch('app.services.line_service.MessagingApi') as api:
            api.return_value.get_bot_info.side_effect = RuntimeError('synthetic LINE error')
            self.assertIn('公式LINEへのリンクを取得できませんでした', self.client.get('/help').get_data(as_text=True))
            self.assertEqual(self.client.get('/guide').status_code, 200)
            api.return_value.get_bot_info.assert_called_once()

    def prepare_match(self):
        self.add_user("owner", "投稿者")
        self.add_user("visitor", "問い合わせ相手")
        with self.app.app_context():
            entry = db.append_material({"line_user_id": "owner", "title": "木製ドア"})
            match_id = db.append_matching_history({"material_id": entry, "provider_user_id": "owner", "requester_user_id": "visitor"})
            db.upsert_contact_card("owner", {"contact_value": "090-1234-5678", "contact_method": "電話", "display_name": "投稿者"})
        self.authenticate("owner")
        return f"/users/matches/material/{match_id}/share-contact"

    def shares(self):
        with self.app.app_context(), db._engine().connect() as conn:
            return conn.execute(select(db.contact_share_logs)).all()

    def test_share_preview_does_not_send_or_save_until_confirmed(self):
        route = self.prepare_match()
        with patch("app.routes.users.send_line_message", return_value=True) as send:
            preview = self.client.get(route)
            text = preview.get_data(as_text=True)
            self.assertIn("問い合わせ相手", text)
            self.assertIn("090-1234-5678", text)
            self.assertEqual(preview.headers["Cache-Control"], "no-store")
            self.assertEqual(self.shares(), [])
            send.assert_not_called()
            version = re.search(r'name="contact_version" value="([a-f0-9]+)"', text).group(1)
            response = self.post_form(route, {"contact_version": version})
        self.assertEqual(len(self.shares()), 1)
        self.assertIn("/chat/match_", response.location)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0], 'visitor')
        self.assertIn(response.location, send.call_args.args[1])
        self.assertNotIn('090-1234-5678', send.call_args.args[1])

    def test_direct_post_without_confirmation_does_not_share(self):
        response = self.post_form(self.prepare_match(), {})
        self.assertEqual(response.status_code, 200)
        self.assertIn("この連絡先を問い合わせ相手さんに送る", response.get_data(as_text=True))
        self.assertEqual(self.shares(), [])

    def test_changed_contact_requires_new_confirmation(self):
        route = self.prepare_match()
        preview = self.client.get(route).get_data(as_text=True)
        version = re.search(r'name="contact_version" value="([a-f0-9]+)"', preview).group(1)
        with self.app.app_context():
            db.upsert_contact_card("owner", {"contact_value": "new@example.com", "contact_method": "メール"})
        response = self.post_form(route, {"contact_version": version})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.endswith("/share-contact"))
        self.assertEqual(self.shares(), [])

    def test_other_user_cannot_see_contact_preview(self):
        route = self.prepare_match()
        self.authenticate("stranger")
        response = self.client.get(route)
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("090-1234-5678", response.get_data(as_text=True))

    def test_contact_edit_stays_in_inquiry_and_requires_confirmation(self):
        route = self.prepare_match()
        with self.app.app_context(), db._engine().begin() as conn:
            conn.execute(db.contact_cards.delete())
        page = self.client.get(route)
        self.assertIn('保存して、送る内容を確認する', page.get_data(as_text=True))
        with patch('app.routes.users.send_line_message') as send:
            saved = self.post_form(route, {'action': 'save_contact', 'contact_method': 'メール', 'contact_value': 'owner@example.com'})
            self.assertEqual(saved.location, route)
            preview = self.client.get(saved.location).get_data(as_text=True)
            self.assertIn('owner@example.com', preview)
            self.assertIn('name="contact_version"', preview)
            self.assertEqual(self.shares(), [])
            send.assert_not_called()

    def test_only_recipient_sees_shared_snapshot_and_status_advances(self):
        route = self.prepare_match()
        match_id = route.split('/')[-2]
        with self.app.app_context():
            self.assertIsNone(db.get_matching_history_by_user('visitor')[0]['received_contact'])
            db.record_contact_share(match_id, 'material', 'owner')
            db.upsert_contact_card('owner', {'contact_value': 'private-new-value'})
            received = db.get_matching_history_by_user('visitor')[0]
            self.assertEqual(received['status'], '連絡・調整中')
            self.assertEqual(received['received_contact']['contact_value'], '090-1234-5678')
            self.assertIsNone(db.get_matching_history_by_user('owner')[0]['received_contact'])
            self.assertEqual(db.get_matching_history_by_user('stranger'), [])
            db.update_matching_status(match_id, 'material', 'owner', '成立')
            db.record_contact_share(match_id, 'material', 'owner')
            self.assertEqual(db.get_matching_history_by_user('visitor')[0]['status'], '成立')

    def test_deleting_contact_removes_outgoing_copies_and_their_notifications(self):
        route = self.prepare_match()
        match_id = route.split('/')[-2]
        with self.app.app_context():
            sent, error = db.record_contact_share(match_id, 'material', 'owner')
            self.assertIsNone(error)
            db.upsert_contact_card('visitor', {'contact_method': 'メール', 'contact_value': 'fixture@example.invalid'})
            received, error = db.record_contact_share(match_id, 'material', 'visitor')
            self.assertIsNone(error)

        delete_path = '/users/me/contact/delete'
        self.assertEqual(self.client.post(delete_path, data={'confirm': 'delete'}).status_code, 400)
        self.assertEqual(self.post_form(delete_path, {}).status_code, 400)
        self.authenticate('visitor')
        headers = {'X-CSRF-Token': self.csrf_token}
        activity = {'userId': 'visitor', 'scope': 'activity'}
        self.assertIsNotNone(self.client.post('/users/me/data', json=activity, headers=headers)
                             .json['matching_history'][0]['received_contact'])
        self.authenticate('owner')
        self.post_form(delete_path, {'confirm': 'delete', 'line_user_id': 'visitor'})
        self.authenticate('visitor')
        payload = self.client.post('/users/me/data', json=activity, headers=headers).json
        self.assertIsNone(payload['matching_history'][0]['received_contact'])
        with self.app.app_context(), db._engine().connect() as conn:
            self.assertIsNone(db.get_contact_card_by_user('owner'))
            self.assertIsNotNone(db.get_contact_card_by_user('visitor'))
            self.assertEqual(conn.execute(select(db.contact_share_logs.c.from_user_id)).scalars().all(), ['visitor'])
            notification_ids = set(conn.execute(select(db.notification_outbox.c.notification_id)).scalars())
            self.assertNotIn(sent['contact_share_id'], notification_ids)
            self.assertIn(received['contact_share_id'], notification_ids)

    def test_share_form_rejects_invalid_email(self):
        route = self.prepare_match()
        response = self.post_form(route, {'action': 'save_contact', 'contact_method': 'メール', 'contact_value': 'invalid'})
        self.assertIn('edit=1', response.location)
        self.assertEqual(self.shares(), [])
        with self.app.app_context():
            self.assertEqual(db.get_contact_card_by_user('owner')['contact_method'], '電話')

    def test_search_area_and_pagination_preserve_conditions(self):
        with self.app.app_context():
            for _ in range(25):
                db.append_material({"line_user_id": "owner", "title": "木製ドア", "location": "和泊町 現場"})
            db.append_material({"line_user_id": "owner", "title": "木製ドア", "location": "知名町"})
            found = db.get_public_listing_page("all", "all", 1, area="和泊町", query="ドア")
            self.assertEqual(len(found[2]), 24)
            self.assertTrue(found[3])
            self.assertEqual(db.get_public_listing_page("all", "all", 1, query="%")[2], [])
        response = self.client.get("/materials/list", query_string={"q": "ドア", "area": "和泊町"})
        text = response.get_data(as_text=True)
        pagination = 'aria-label="すぽっとのページ切り替え"'
        self.assertEqual(text.count(pagination), 1)
        self.assertGreater(text.index(pagination), text.rindex('class="listing-card '))
        single_page = self.client.get("/materials/list", query_string={"area": "知名町"}).get_data(as_text=True)
        self.assertNotIn(pagination, single_page)
        self.assertIn('name="return_q" value="ドア"', text)
        self.assertIn('name="return_area" value="和泊町"', text)

    def test_inquiry_returns_to_original_page_with_next_step(self):
        with self.app.app_context():
            entry = db.append_material({"line_user_id": "owner", "title": "角材"})
        self.authenticate("visitor")
        with patch("app.routes.materials._redirect_unavailable_notifications_to_user_page", return_value=None), patch("app.routes.materials.send_line_message", return_value=False):
            response = self.post_form("/materials/interest", {"material_id": entry, "return_page": "2", "return_q": "角材", "return_area": "知名町", "return_type": "offer"})
        query = parse_qs(urlsplit(response.location).query)
        self.assertEqual(query["page"], ["2"])
        self.assertEqual(query["q"], ["角材"])
        self.assertEqual(query["area"], ["知名町"])
        page = self.client.get(response.location).get_data(as_text=True)
        self.assertIn("このチャットを開く", page)
        self.assertIn('href="/chat/match_', page)
        self.assertIn("送り直す必要はありません", page)
        self.assertNotIn("問い合わせを受け付けました", self.client.get(response.location).get_data(as_text=True))

    def test_draft_completion_is_only_signalled_after_save(self):
        self.add_user("owner", "投稿者")
        self.authenticate("owner")
        self.post_form("/materials/requests/submit", {})
        with self.client.session_transaction() as session:
            self.assertNotIn("completed_draft", session)
        self.post_form("/materials/requests/submit", {"title": "棚用の角材を探しています", "material_type": "木材", "description": "角材を探しています"})
        with self.client.session_transaction() as session:
            self.assertEqual(session["completed_draft"], {"kind": "request", "owner": "owner"})
        page = self.client.get("/materials/list").get_data(as_text=True)
        self.assertIn("投稿が完了しました", page)
        self.assertIn("3 / 3　完了", page)
        self.assertIn("自分の投稿を確認する", page)
        with self.client.session_transaction() as session:
            self.assertNotIn("completed_draft", session)
        self.assertNotIn("投稿が完了しました", self.client.get("/materials/list").get_data(as_text=True))
