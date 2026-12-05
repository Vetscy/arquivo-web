import unittest
from ccleaf_discovery import editor_url, preview_url, request_allowed


class DiscoveryTests(unittest.TestCase):
    def test_visible_editor_urls(self):
        self.assertEqual(editor_url("https://app.ccleaf.com/animations/667/instagram-dm-automation-chat"),
                         "https://app.ccleaf.com/animations/667/instagram-dm-automation-chat")
        self.assertIsNone(editor_url("https://app.ccleaf.com/animations/667?token=abc"))
        self.assertIsNone(editor_url("https://app.ccleaf.com.evil.example/animations/667"))

    def test_previews_only(self):
        self.assertTrue(preview_url("https://cdn.ccleaf.com/previews/example.mp4"))
        self.assertIsNone(preview_url("https://cdn.ccleaf.com/previews/example.mp4?signature=123"))
        self.assertIsNone(preview_url("https://api.ccleaf.com/api/v1/account"))
        self.assertIsNone(preview_url("https://storage.googleapis.com/other/file.mp4"))
        self.assertIsNone(preview_url("https://app.ccleaf.com/private/a.png"))

    def test_login_post_only(self):
        self.assertTrue(request_allowed("https://api.ccleaf.com/api/v1/auth/login", "POST", "fetch", True))
        self.assertFalse(request_allowed("https://api.ccleaf.com/api/v1/auth/login", "POST", "fetch", False))
        self.assertFalse(request_allowed("https://api.ccleaf.com/api/v1/export", "POST", "fetch", True))
        self.assertFalse(request_allowed("https://example.org/login", "POST", "fetch", True))
        self.assertFalse(request_allowed("https://app.ccleaf.com/logout", "GET", "document", False))
        self.assertFalse(request_allowed("http://app.ccleaf.com/login", "POST", "fetch", True))
        self.assertTrue(request_allowed("https://api.ccleaf.com/api/v1/authenticate", "POST", "fetch", True))
        self.assertFalse(request_allowed("https://api.ccleaf.com/api/v1/auth/register", "POST", "fetch", True))
        self.assertFalse(request_allowed("https://api.ccleaf.com/api/v1/auth/reset/login", "POST", "fetch", True))


if __name__ == "__main__":
    unittest.main()
