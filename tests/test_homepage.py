import unittest
from unittest.mock import patch

from app import create_app
from app.config import Config


class HomepageTestCase(unittest.TestCase):
    def setUp(self):
        with patch.multiple(
            Config, DATABASE_URL="sqlite://", DATABASE_SSLMODE="",
            AUTO_CREATE_TABLES=True, ALLOW_INSECURE_DEV_CONFIG=True,
            LINE_LOGIN_ENABLED=True, LIFF_ID="homepage-test",
            LINE_OFFICIAL_ACCOUNT_ID="@erabu-test",
        ):
            self.app = create_app()
        self.client = self.app.test_client()
        self.addCleanup(self.app.extensions["database_engine"].dispose)

    def test_homepage_is_public_and_has_no_automatic_line_login(self):
        response = self.client.get("/about")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn('href="https://line.me/R/ti/p/%40erabu-test"', html)
        self.assertIn('href="/materials/list"', html)
        self.assertIn('href="#about"', html)
        self.assertNotIn("<script", html)
        self.assertNotIn("liff.init", html)
        for asset in ("/static/css/home.css", "/static/images/home/brand.png"):
            with self.client.get(asset) as asset_response:
                self.assertEqual(asset_response.status_code, 200)

    def test_registration_uses_liff_when_account_id_is_unavailable(self):
        self.app.config["LINE_OFFICIAL_ACCOUNT_ID"] = ""
        html = self.client.get("/about").get_data(as_text=True)
        self.assertIn('href="https://liff.line.me/homepage-test/users/me?tab=profile"', html)
        self.assertNotIn("line.me/R/ti/p/", html)

    def test_unconfigured_registration_does_not_offer_a_broken_link(self):
        self.app.config.update(LINE_OFFICIAL_ACCOUNT_ID="", LIFF_ID="")
        html = self.client.get("/about").get_data(as_text=True)
        self.assertIn("LINEでの登録案内は準備中", html)
        self.assertNotIn("https://liff.line.me/", html)

    def test_liff_entrypoint_still_renders_user_page(self):
        html = self.client.get("/?liff.state=%2Fusers%2Fme").get_data(as_text=True)
        self.assertNotIn('id="hero-title"', html)
        self.assertIn("LIFF", html)


if __name__ == "__main__":
    unittest.main()
