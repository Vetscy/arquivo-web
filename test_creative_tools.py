import unittest

from creative_tools import START, TARGETS, PHOTO_WASM, allowed, allowed_response
from run_job import validate


class CreativeToolsTests(unittest.TestCase):
    def test_known_pages_and_public_assets(self):
        for url in (START, *TARGETS, PHOTO_WASM,
                    "https://creativestar.store/_next/static/chunks/tools.js",
                    "https://assets.creativestar.store/images/demo.webp"):
            self.assertTrue(allowed(url), url)

    def test_audio_downloads_and_account_endpoints_excluded(self):
        for url in ("https://assets.creativestar.store/sfx/boom.mp3",
                    "https://creativestar.store/api/sounds/download",
                    "https://creativestar.store/api/account.json",
                    "https://api.creativestar.store/v1/me",
                    "https://assets.creativestar.store/file.js?token=abc",
                    "https://assets.creativestar.store/private/demo.js",
                    "https://creativestar.store.evil.example/file.js",
                    "https://creativestar.store/en/tools/sound-effects?download=all"):
            self.assertFalse(allowed(url), url)
        self.assertFalse(allowed_response("audio/mpeg"))
        self.assertFalse(allowed_response("application/json"))
        self.assertTrue(allowed_response("application/wasm"))

    def test_configuration_focused_even_with_broad_options(self):
        job = validate({"url": START, "mode": "live", "creative_tools": True,
                        "deep": True, "unlimited": True, "resume": "47308041649"})
        self.assertEqual(job["extra_urls"], list(TARGETS))
        self.assertEqual(job["pages"], 10)
        self.assertEqual(job["depth"], 0)
        self.assertFalse(job["unlimited"])
        self.assertFalse(job["deep"])
        self.assertTrue(job["render"])
        self.assertEqual(job["resume"], "47308041649")


if __name__ == "__main__":
    unittest.main()
