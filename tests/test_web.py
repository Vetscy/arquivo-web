"""Testes locais do formulário; nenhum pedido é enviado ao GitHub ou a sites externos."""

import functools
import json
import os
import shutil
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipIf(sync_playwright is None, "Playwright não está instalado.")
class CaptureFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        executable = cls.playwright.chromium.executable_path
        if not Path(executable).is_file():
            executable = shutil.which("chromium") or shutil.which("google-chrome")
        if not executable:
            cls.playwright.stop()
            if os.environ.get("ARQUIVO_WEB_REQUIRE_BROWSER") == "1":
                raise RuntimeError("Chromium é obrigatório nesta execução de testes.")
            raise unittest.SkipTest("Chromium não está instalado.")
        try:
            cls.browser = cls.playwright.chromium.launch(
                executable_path=executable, headless=True, args=["--no-sandbox"]
            )
        except Exception as exc:
            cls.playwright.stop()
            if os.environ.get("ARQUIVO_WEB_REQUIRE_BROWSER") == "1":
                raise RuntimeError("Chromium não iniciou nos testes obrigatórios.") from exc
            raise unittest.SkipTest(f"Chromium indisponível neste ambiente: {type(exc).__name__}.") from exc
        folder = Path(__file__).resolve().parents[1] / "web"
        cls.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(folder))
        )
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1200, "height": 900})
        self.context.route(
            "**/*", lambda route: route.continue_()
            if route.request.url.startswith(self.origin + "/") else route.abort()
        )
        self.page = self.context.new_page()
        self.page.goto(self.origin + "/")
        self.page.locator("#url").fill("example.org")
        self.page.locator("details.options").first.locator("summary").click()

    def tearDown(self):
        self.context.close()

    def request(self):
        return self.page.evaluate("captureRequest()")

    def error(self):
        return self.page.evaluate("""() => {
            try { captureRequest(); return null; }
            catch (error) { return error.message; }
        }""")

    def test_defaults_and_manual_json_include_new_options(self):
        request = self.request()
        self.assertEqual(request["url"], "https://example.org/")
        self.assertTrue(request["bundles"])
        self.assertEqual(request["extra_urls"], [])
        self.assertEqual(request["settle_ms"], 2500)
        self.page.locator("#url").fill("example.org/#/editor")
        self.assertEqual(self.request()["url"], "https://example.org/#/editor")
        self.page.locator("#url").fill("example.org")

        self.page.locator("#extra-urls").fill(
            "app.example.org\nhttps://editor.example.org/work\n"
            "https://app.example.org/#/editor\nhttps://app.example.org/#/editor\nhttps://example.org/"
        )
        self.page.locator("#settle-ms").fill("5000")
        self.page.locator("#bundles").uncheck()
        self.page.locator("#start").click()
        options = json.loads(self.page.locator("#manual-options").input_value())
        self.assertEqual(options["extra_urls"], [
            "https://app.example.org/", "https://editor.example.org/work", "https://app.example.org/#/editor"
        ])
        self.assertFalse(options["bundles"])
        self.assertEqual(options["settle_ms"], 5000)
        self.assertNotIn("id", options)
        self.assertNotIn("operation", options)
        self.assertTrue(self.page.locator("#manual-guide").evaluate("node => node.open"))

    def test_extra_urls_reject_invalid_schemes_credentials_and_limits(self):
        for value in ["file:///etc/passwd", "https://user:pass@example.org/", "https://example.org:8000/", "localhost", "https://example.org/a b"]:
            with self.subTest(value=value):
                self.page.locator("#extra-urls").fill(value)
                self.assertIsNotNone(self.error())
        self.page.locator("#extra-urls").fill("\n".join(f"https://example.org/{i}" for i in range(11)))
        self.assertIn("no máximo 10", self.error())
        self.page.locator("#extra-urls").fill("https://example.org/" + "x" * 1500)
        self.assertIn("1.500", self.error())

    def test_settle_time_requires_integer_in_range(self):
        for value in ["999", "15001", "1000.5"]:
            with self.subTest(value=value):
                self.page.locator("#settle-ms").fill(value)
                self.assertIn("número inteiro", self.error())
        for value in ["1000", "15000"]:
            self.page.locator("#settle-ms").fill(value)
            self.assertEqual(self.request()["settle_ms"], int(value))

    def test_render_controls_wait_field_without_erasing_settings(self):
        self.page.locator("#settle-ms").fill("6000")
        self.page.locator("#render").uncheck()
        self.assertTrue(self.page.locator("#settle-ms").is_disabled())
        self.page.locator("#render").check()
        self.assertFalse(self.page.locator("#settle-ms").is_disabled())
        self.assertEqual(self.page.locator("#settle-ms").input_value(), "6000")
        self.page.locator('input[name="mode"][value="archive"]').check()
        self.assertTrue(self.page.locator("#settle-ms").is_disabled())
        request = self.request()
        self.assertFalse(request["render"])
        self.assertTrue(request["bundles"])

    def restore(self, request):
        self.page.evaluate("""request => {
            currentRun = {id: 321, run_number: 7};
            currentArtifact = {id: 456};
            currentDetail = {request};
            document.getElementById('resume').click();
        }""", request)

    def test_resume_restores_new_fields_and_updates_manual_json(self):
        self.page.locator("#manual-guide summary").click()
        request = self.request()
        request.update(bundles=False, settle_ms=7000, extra_urls=["https://editor.example.org/"])
        self.restore(request)
        restored = self.request()
        self.assertFalse(restored["bundles"])
        self.assertEqual(restored["settle_ms"], 7000)
        self.assertEqual(restored["extra_urls"], ["https://editor.example.org/"])
        self.assertEqual(restored["resume"], "321")
        manual = json.loads(self.page.locator("#manual-options").input_value())
        self.assertEqual(manual["extra_urls"], restored["extra_urls"])
        self.assertEqual(manual["settle_ms"], 7000)

    def test_legacy_history_uses_new_defaults(self):
        request = self.request()
        for key in ["bundles", "extra_urls", "settle_ms"]:
            request.pop(key)
        self.page.locator("#bundles").uncheck()
        self.page.locator("#settle-ms").fill("8000")
        self.page.locator("#extra-urls").fill("https://editor.example.org/")
        self.restore(request)
        restored = self.request()
        self.assertTrue(restored["bundles"])
        self.assertEqual(restored["extra_urls"], [])
        self.assertEqual(restored["settle_ms"], 2500)


if __name__ == "__main__":
    unittest.main()
