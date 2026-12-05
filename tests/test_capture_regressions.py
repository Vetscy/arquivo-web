"""Regressões de descoberta declarada, diagnóstico parcial e escopo de páginas."""

import json
import tempfile
import unittest
from pathlib import Path

from requests import Response

from engine import SiteDownloader


def response(url, text, content_type="text/javascript"):
    reply = Response()
    reply.url = url
    reply.status_code = 200
    reply.headers["content-type"] = content_type
    reply._content = text.encode()
    return reply


class DeclaredDependencyFallbackTests(unittest.TestCase):
    def capture(self, folder, *, earlier_guess=False):
        engine = SiteDownloader(
            "https://example.org/", folder, maximo=False, opt_js=True,
            opt_maps=False, fallback=True, log=lambda _: None,
        )
        calls = []
        main = "https://example.org/main.js"
        editor = "https://example.org/editor.js"

        def fetch(url, **kwargs):
            calls.append((url, kwargs.get("allow_fb")))
            if url == main:
                return response(main, 'import("./editor.js");')
            if url == editor and kwargs.get("allow_fb"):
                return response(editor, "export const ready = true;")
            return None

        engine.fetch = fetch
        if earlier_guess:
            engine.asset(editor, guess=True)
        engine.asset(main)
        for url in engine.extra:
            engine.asset(url, quiet=True)
        return engine, calls, editor

    def test_declared_import_is_not_consumed_by_a_no_fallback_guess(self):
        with tempfile.TemporaryDirectory() as folder:
            engine, calls, editor = self.capture(folder)
            self.assertEqual([allow for url, allow in calls if url == editor], [True])
            self.assertIn(editor, engine.dependencies)
            self.assertTrue(engine.assets.get(editor))
            self.assertEqual(
                (Path(folder) / engine.assets[editor]).read_text(),
                "export const ready = true;",
            )

    def test_declared_import_can_retry_an_earlier_failed_guess(self):
        with tempfile.TemporaryDirectory() as folder:
            engine, calls, editor = self.capture(folder, earlier_guess=True)
            self.assertEqual([allow for url, allow in calls if url == editor], [False, True])
            self.assertTrue(engine.assets.get(editor))


class PartialCaptureDiagnosticsTests(unittest.TestCase):
    def test_coverage_is_written_even_when_resource_budget_is_exhausted(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = SiteDownloader("https://example.org/", folder, maximo=False, log=lambda _: None)
            engine.disk_limit = 0
            engine.write_report()
            self.assertTrue((Path(folder) / "_relatorio.txt").is_file())
            coverage_path = Path(folder) / "_arquivo_web/cobertura.json"
            self.assertTrue(coverage_path.is_file())
            coverage = json.loads(coverage_path.read_text())
            self.assertFalse(coverage["functionality_verified"])


class RedirectScopeTests(unittest.TestCase):
    def test_external_redirect_is_reported_instead_of_using_the_wrong_base(self):
        with tempfile.TemporaryDirectory() as folder:
            source = "https://example.org/start"
            target = "https://editor.other.org/path/view"
            engine = SiteDownloader(source, folder, maximo=False, log=lambda _: None)
            engine.fetch = lambda *_args, **_kwargs: response(
                target, '<html><script src="./app.js"></script></html>', "text/html"
            )
            self.assertIsNone(engine.get_html(source))
            self.assertIn(target, engine.external_pages)
            self.assertTrue(engine.limitations)

    def test_explicit_extra_origin_keeps_the_actual_redirect_base(self):
        with tempfile.TemporaryDirectory() as folder:
            source = "https://example.org/start"
            target = "https://editor.other.org/path/view"
            engine = SiteDownloader(
                source, folder, maximo=False, log=lambda _: None,
                extra_urls=["https://editor.other.org/"],
            )
            engine.fetch = lambda *_args, **_kwargs: response(
                target, '<html><script src="./app.js"></script></html>', "text/html"
            )
            html, base = engine.get_html(source)
            self.assertIn("./app.js", html)
            self.assertEqual(base, target)
            self.assertNotIn(target, engine.external_pages)


if __name__ == "__main__":
    unittest.main()
