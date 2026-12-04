import json
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from requests import Response

from engine import SiteDownloader
from run_job import capture, package, validate


def reply(url, body, content_type="text/html"):
    response = Response()
    response.url = url
    response.status_code = 200
    response.headers["content-type"] = content_type
    response._content = body.encode()
    return response


class CaptureOptionsTests(unittest.TestCase):
    def test_defaults_remain_compatible_with_previous_jobs(self):
        options = validate({"url": "example.org"})
        self.assertTrue(options["bundles"])
        self.assertEqual(options["extra_urls"], [])
        self.assertEqual(options["settle_ms"], 2500)

    def test_extra_addresses_are_explicit_and_deduplicated(self):
        options = validate({"url": "https://example.org/", "extra_urls": [
            "https://editor.example.org/workbench", "https://example.org/",
            "https://editor.example.org/workbench", "https://another-app.example.net/",
        ], "bundles": False, "settle_ms": 15000})
        self.assertEqual(options["extra_urls"], ["https://editor.example.org/workbench",
                                                "https://another-app.example.net/"])
        self.assertFalse(options["bundles"])

    def test_invalid_limits_types_and_urls_are_rejected(self):
        invalid = [
            {"bundles": "true"}, {"extra_urls": "https://editor.example.org"},
            {"extra_urls": ["https://editor.example.org"] * 11}, {"extra_urls": [None]},
            {"extra_urls": ["file:///etc/passwd"]}, {"extra_urls": ["https://user:pass@example.org"]},
            {"extra_urls": ["http://example.org:8000"]}, {"extra_urls": ["https://local"]},
            {"settle_ms": True}, {"settle_ms": "2500"}, {"settle_ms": 999}, {"settle_ms": 15001},
        ]
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                validate({"url": "https://example.org", **fields})


class ExtendedCaptureTests(unittest.TestCase):
    def make_engine(self, folder, **options):
        return SiteDownloader("https://example.org/", folder, max_pages=20, maximo=False,
                              opt_js=False, opt_maps=False, opt_sitemap=False, render_js=False,
                              auto_wayback=False, log=lambda _: None, delay=0, **options)

    def test_explicit_subdomain_is_captured_and_keeps_an_independent_path(self):
        with tempfile.TemporaryDirectory() as folder:
            editor = "https://editor.example.org/workbench"
            engine = self.make_engine(folder, extra_urls=[editor])
            responses = {
                "https://example.org/": reply("https://example.org/",
                    '<html><body><a href="https://editor.example.org/workbench">Editor</a>'
                    '<a href="https://unselected.example.org/app">Other app</a></body></html>'),
                editor: reply(editor, '<html><head><script src="/app.js"></script></head><body>Editor</body></html>'),
                "https://editor.example.org/app.js": reply("https://editor.example.org/app.js",
                    'new Worker("./worker.js");', "text/javascript"),
                "https://editor.example.org/worker.js": reply("https://editor.example.org/worker.js",
                    'self.onmessage = event => self.postMessage(event.data);', "text/javascript"),
            }
            fetched = []

            def fetch(url, **_):
                fetched.append(url)
                return responses.get(url)

            engine.fetch = fetch
            engine.probe = lambda: "ok"
            self.assertTrue(engine.run())
            self.assertEqual(engine.pages_done, 2)
            self.assertTrue(Path(folder, "_external/editor.example.org/workbench/index.html").is_file())
            self.assertTrue(Path(folder, "_external/editor.example.org/worker.js").is_file())
            self.assertEqual(engine.observed[editor], "_external/editor.example.org/workbench/index.html")
            self.assertNotIn("https://unselected.example.org/app", fetched)
            page = Path(folder, "index.html").read_text()
            self.assertIn("_external/editor.example.org/workbench/index.html", page)
            coverage = json.loads(Path(folder, "_arquivo_web/cobertura.json").read_text())
            self.assertFalse(coverage["functionality_verified"])
            self.assertIn("https://unselected.example.org/app", coverage["external_pages_not_followed"])
            self.assertEqual(coverage["missing_dependencies"], [])

    def test_scope_does_not_accept_similar_or_unlisted_domains(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder, extra_urls=["https://editor.example.org/"])
            pending = deque()
            self.assertTrue(engine.plan_page("https://editor.example.org/scene", 0, pending))
            for host in ("editor.example.org.evil.test", "unlisted.example.org", "example.net"):
                self.assertFalse(engine.plan_page("https://" + host, 0, pending))
            self.assertNotEqual(engine.local_path("https://editor.example.org/app.js"),
                                engine.local_path("https://example.org/app.js"))

    def test_resume_discovers_dependencies_in_previously_saved_runtime(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder, resume=True)
            runtime = "https://example.org/_next/static/chunks/webpack.js?dpl=build1"
            local = engine.local_path(runtime)
            path = Path(folder, local)
            path.parent.mkdir(parents=True)
            path.write_text('r.p="/_next/";r.u=e=>"static/chunks/"+e+"."+{5095:"abc"}[e]+".js";')
            engine.fetch = Mock(side_effect=AssertionError("resume must reuse the saved runtime"))
            self.assertEqual(engine.asset(runtime), local)
            self.assertIn("https://example.org/_next/static/chunks/5095.abc.js?dpl=build1", engine.extra)
            self.assertEqual(engine.resumed_skipped, 1)

    def test_missing_declared_dependency_is_reported_even_before_it_is_fetched(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder)
            engine.dependencies.add("https://example.org/missing.js")
            engine.stop.set()
            engine.write_report()
            report = Path(folder, "_relatorio.txt").read_text()
            coverage = json.loads(Path(folder, "_arquivo_web/cobertura.json").read_text())
            self.assertIn("captura parcial", report)
            self.assertEqual(coverage["missing_dependencies"], ["https://example.org/missing.js"])
            self.assertTrue(coverage["stopped"])

    def test_a_successful_retry_is_not_reported_as_a_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder)
            url = "https://example.org/ok.js"
            engine.fetch = lambda *_args, **_kwargs: reply(url, "const ok = true;", "text/javascript")
            engine.failed_urls.append(url)
            engine.asset(url)
            engine.write_report()
            self.assertEqual(engine.failed_urls, [])

    def test_inline_runtime_is_discovered_without_rendering_a_browser(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder)
            html = '<html><head><script>var innocuous = 1;</script><script>r.p="/";r.u=e=>e+"."+{7:"abc"}[e]+".js";</script></head></html>'
            engine.process_page("https://example.org/", html, 0, deque())
            self.assertIn("https://example.org/7.abc.js", engine.extra)
            self.assertIn("_arquivo_web_replay.js", Path(folder, "index.html").read_text())

    def test_page_and_depth_limits_still_apply_to_explicit_hosts(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder, extra_urls=["https://editor.example.org/"])
            engine.max_pages = 1
            pending = deque()
            self.assertTrue(engine.plan_page("https://example.org/", 0, pending))
            self.assertFalse(engine.plan_page("https://editor.example.org/", 0, pending))
            self.assertEqual(len(pending), 1)

    def test_explicit_hash_routes_reach_the_browser_without_crawling_every_anchor(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder)
            pending = deque()
            engine.plan_page("https://example.org/#/editor", 0, pending, preserve_fragment=True)
            engine.plan_page("https://example.org/#/assets", 0, pending, preserve_fragment=True)
            engine.plan_page("https://example.org/#section", 0, pending)
            engine.plan_page("https://example.org/#footer", 0, pending)
            self.assertEqual([url for url, _ in pending], [
                "https://example.org/#/editor", "https://example.org/#/assets", "https://example.org/",
            ])
            self.assertEqual(engine.local_path("https://example.org/#/editor", True), "index.html")


class BrowserPolicyTests(unittest.TestCase):
    def test_selected_editor_document_is_allowed_but_writes_are_still_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = SiteDownloader("https://example.org/", folder, log=lambda _: None,
                                    extra_urls=["https://editor.example.org/"])
            engine.session.get = Mock(return_value=reply("https://editor.example.org/", "<html>OK</html>"))
            document = Mock(request=SimpleNamespace(url="https://editor.example.org/", method="GET", resource_type="document"))
            engine.route_browser(document)
            document.fulfill.assert_called_once()
            document.abort.assert_not_called()
            engine.session.get.reset_mock()
            for method in ("POST", "DELETE", "PUT"):
                route = Mock(request=SimpleNamespace(url="https://editor.example.org/api/save", method=method, resource_type="fetch"))
                engine.route_browser(route)
                route.abort.assert_called_once()
            engine.session.get.assert_not_called()

    def test_unselected_cross_origin_document_never_reaches_network(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = SiteDownloader("https://example.org/", folder, log=lambda _: None)
            engine.session.get = Mock()
            route = Mock(request=SimpleNamespace(url="https://other.example.org/", method="GET", resource_type="document"))
            engine.route_browser(route)
            route.abort.assert_called_once()
            engine.session.get.assert_not_called()


class PackageTests(unittest.TestCase):
    def test_replay_omits_stale_or_unsafe_paths_and_keeps_pages_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "capture"
            folder.mkdir()
            (folder / "editor.html").write_text("<title>Editor</title>")
            observed = {
                "https://editor.example.org/": "editor.html",
                "https://example.org/missing.js": "missing.js",
                "https://example.org/private": "../outside.txt",
                "https://example.org/invalid": "bad\x00name",
            }
            package(folder, root / "site.zip", {"demo": False, "bundles": True, "pages": 20,
                                                "observed": observed, "page_map": observed})
            metadata = json.loads((folder / "_arquivo_web/captura.json").read_text())
            self.assertEqual(metadata["observed"], {"https://editor.example.org/": "editor.html"})
            self.assertEqual(metadata["page_map"], metadata["observed"])
            self.assertEqual(metadata["pages"], 20)
            self.assertTrue((root / "site.zip").is_file())

    def test_runner_opens_a_saved_extra_page_if_primary_page_fails(self):
        def only_editor(engine):
            local = "_external/editor.example.org/index.html"
            engine.write(local, b"<title>Editor</title>")
            engine.written.add(local)
            engine.pages_done = 1
            engine.page_files["https://editor.example.org/#/edit"] = local
            engine.observed["https://editor.example.org/"] = local
            engine.failed_urls.append("https://example.org/")
            return True

        with tempfile.TemporaryDirectory() as directory, patch.object(SiteDownloader, "run", only_editor), \
                patch("run_job.TOKEN", None), patch("run_job.signal.signal"):
            root = Path(directory)
            capture({"url": "https://example.org/", "render": False,
                     "extra_urls": ["https://editor.example.org/#/edit"]},
                    root / "capture", root / "site.zip", root / "state.json", None, 20)
            metadata = json.loads((root / "capture/_arquivo_web/captura.json").read_text())
            self.assertEqual(metadata["entry"], "_external/editor.example.org/index.html")
            self.assertEqual(metadata["entry_fragment"], "/edit")
            self.assertEqual(json.loads((root / "state.json").read_text())["status"], "paused")


if __name__ == "__main__":
    unittest.main()
