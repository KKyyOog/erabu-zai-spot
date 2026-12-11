import unittest
from unittest.mock import patch

import test_workflows as fixtures
from app.services import db_service as db


class PageCacheTests(unittest.TestCase):
    setUpClass = classmethod(lambda cls: fixtures.WorkflowTestCase.setUpClass())
    setUp = fixtures.WorkflowTestCase.setUp
    tearDown = fixtures.WorkflowTestCase.tearDown
    authenticate = fixtures.WorkflowTestCase.authenticate

    def test_board_shell_skips_query_and_fragment_revalidates(self):
        self.app.config["LINE_LOGIN_ENABLED"] = True
        url = "/materials/list?cached_board=1"
        with patch("app.routes.materials.get_public_listing_page") as load:
            shell = self.client.get(url)
            self.assertIn('data-cache-shell="true"', shell.get_data(as_text=True))
            load.assert_not_called()

        headers = {"X-Listing-Fragment": "1"}
        fragment = self.client.get(url, headers=headers)
        self.assertEqual(fragment.status_code, 200)
        self.assertNotIn("CSRF_TOKEN", fragment.get_data(as_text=True))
        headers["If-None-Match"] = fragment.headers["ETag"]
        self.assertEqual(self.client.get(url, headers=headers).status_code, 304)
        with self.app.app_context():
            db.append_material({"line_user_id": "author", "title": "New timber"})
        changed = self.client.get(url, headers=headers)
        self.assertEqual(changed.status_code, 200)
        self.assertIn("New timber", changed.get_data(as_text=True))

    def test_private_preview_is_scoped_and_refresh_bypasses_it(self):
        self.app.config["LINE_LOGIN_ENABLED"] = True
        self.authenticate("owner")
        with self.app.app_context():
            db.append_material({"line_user_id": "owner", "title": "My timber", "description": "Private description marker"})
        self.client.post("/users/me/data", json={"userId": "owner", "scope": "activity"},
                         headers={"X-CSRF-Token": self.csrf_token})
        response = self.client.get("/users/me")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("My timber", response.get_data(as_text=True))
        self.assertNotIn("Private description marker", response.get_data(as_text=True))
        self.assertNotIn("My timber", self.client.get("/users/me?refresh=1").get_data(as_text=True))
        self.authenticate("other")
        self.assertNotIn("My timber", self.client.get("/users/me").get_data(as_text=True))
