"""Os módulos de uma página não podem aguardar o término de todo o sitemap."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from requests import Response

from engine import SiteDownloader


def reply(url, body, content_type="text/javascript"):
    response = Response()
    response.url = url
    response.status_code = 200
    response.headers["content-type"] = content_type
    response._content = body.encode()
    return response


class CaptureSchedulingTests(unittest.TestCase):
    def make_engine(self, folder, **options):
        engine = SiteDownloader(
            "https://example.org/", folder, max_pages=20, maximo=False,
            opt_js=False, opt_maps=False, opt_sitemap=False, render_js=False,
            auto_wayback=False, delay=0, log=options.pop("log", lambda _: None), **options,
        )
        engine.probe = lambda: "ok"
        return engine

    def test_lazy_modules_are_saved_before_timeout_with_pages_still_queued(self):
        with tempfile.TemporaryDirectory() as folder:
            logs = []
            engine = self.make_engine(folder, log=logs.append)
            source = "https://example.org/"
            slow = source + "slow"
            runtime = source + "_next/static/runtime.js"
            lazy = source + "_next/static/lazy.js"
            nested = source + "_next/static/nested.js"
            image = "https://cdn.example.net/logo.png"
            noncritical = source + "catalog.zip"
            # Este extra anterior não deve furar a fila por vir antes do import.
            engine.extra.append(noncritical)
            responses = {
                source: reply(source, '<html><head><script src="/_next/static/runtime.js"></script></head>'
                              '<body><img src="https://cdn.example.net/logo.png">'
                              '<a href="/slow">Slow</a><a href="/later">Later</a></body></html>', "text/html"),
                runtime: reply(runtime, 'import("./lazy.js");'),
                lazy: reply(lazy, 'export { ready } from "./nested.js";'),
                nested: reply(nested, "export const ready = true;"),
                image: reply(image, "image fixture", "image/png"),
            }
            fetched = []

            def fetch(url, **_):
                fetched.append(url)
                if url == slow:
                    # Parada determinística na página seguinte, sem sleep/rede.
                    engine.stop.set()
                    return None
                return responses.get(url)

            engine.fetch = fetch
            engine.run()
            self.assertTrue(engine.stop.is_set())
            self.assertTrue(engine.todo_ref, "O teste precisa parar com páginas ainda pendentes.")
            self.assertLess(fetched.index(lazy), fetched.index(slow))
            self.assertLess(fetched.index(nested), fetched.index(slow))
            for url in [lazy, nested]:
                self.assertTrue((Path(folder) / engine.assets[url]).is_file())
            self.assertNotIn(noncritical, fetched)
            self.assertNotIn(source + "later", fetched)
            coverage = json.loads(Path(folder, "_arquivo_web/cobertura.json").read_text())
            self.assertEqual(coverage["missing_dependencies"], [])
            self.assertEqual(coverage["files_saved"], 5)
            # _next/ e _external/ são recursos reais e entram também no resumo.
            self.assertTrue(any("5 arquivos" in line for line in logs))

    def test_priority_batch_is_bounded_so_pages_keep_advancing(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder)
            source = "https://example.org/"
            children = [source + f"chunk-{index}.js" for index in range(65)]
            fetched = []

            def fetch(url, **_):
                fetched.append(url)
                if url == source:
                    imports = ";".join(f'import("./chunk-{index}.js")' for index in range(65))
                    return reply(source, f'<html><script>{imports}</script><a href="/next">Next</a></html>', "text/html")
                if url == source + "next":
                    engine.stop.set()
                    return None
                return reply(url, "export const ready = true;")

            engine.fetch = fetch
            engine.run()
            self.assertIn(source + "next", fetched)
            self.assertEqual(len([url for url in fetched if url in children]), 64)
            self.assertNotIn(children[-1], fetched)

    def test_stop_during_dependency_batch_prevents_more_downloads_and_pages(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder)
            source = "https://example.org/"
            fetched = []

            def fetch(url, **_):
                fetched.append(url)
                if url == source:
                    return reply(source, '<html><script>import("./first.js");import("./second.js");</script>'
                                 '<a href="/next">Next</a></html>', "text/html")
                if url == source + "first.js":
                    engine.stop.set()
                    return reply(url, "export const ready = true;")
                self.fail(f"Requisição depois da parada: {url}")

            engine.fetch = fetch
            engine.run()
            self.assertEqual(fetched, [source, source + "first.js"])
            self.assertTrue(engine.todo_ref)

    def test_declared_dependency_cap_still_limits_prioritized_work(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder)
            engine.dependency_limit = 2
            engine.discover_script_dependencies(
                'import("./one.js");import("./two.js");import("./three.js");',
                "https://example.org/runtime.js",
            )
            fetched = []
            engine.fetch = lambda url, **_: (fetched.append(url) or reply(url, "const ok = true;"))
            engine.fetch_declared_dependencies()
            self.assertEqual(fetched, ["https://example.org/one.js", "https://example.org/two.js"])
            self.assertEqual(len(engine.dependencies), 2)
            self.assertTrue(any("limite de dependências" in note for note in engine.limitations))

    def test_concurrent_discovery_does_not_download_a_shared_import_twice(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = self.make_engine(folder)
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda index: engine.discover_script_dependencies(
                    'import("./shared.js");', f"https://example.org/entry-{index}.js"
                ), range(12)))
            fetched = []
            engine.fetch = lambda url, **_: (fetched.append(url) or reply(url, "const ok = true;"))
            engine.fetch_declared_dependencies()
            self.assertEqual(fetched, ["https://example.org/shared.js"])


if __name__ == "__main__":
    unittest.main()
