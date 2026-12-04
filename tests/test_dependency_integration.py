"""Download/packaging regressions for previously unobserved Next chunks."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from requests import Response

from engine import SiteDownloader
from run_job import package


PAGE = "https://example.org/editor"
RUNTIME_URL = "https://example.org/_next/static/chunks/runtime.js?dpl=fixture"
CHUNK_3D = "https://example.org/_next/static/chunks/1069.c1164ce49f45674c.js?dpl=fixture"
CHUNK_EDITOR = "https://example.org/_next/static/chunks/5095.12d9ead941e831b0.js?dpl=fixture"
CSS = "https://example.org/_next/static/css/editor.css?dpl=fixture"
SUPPORT = "https://example.org/_next/static/chunks/support.mjs"
FONT = "https://example.org/fonts/ui.woff2"

# Only the filename-map structure and two absent chunk IDs are retained from
# the uploaded Next runtime. There is no captured application/editor code.
RUNTIME = '''
r.u=e=>"static/chunks/"+e+"."+({1069:"c1164ce49f45674c",5095:"12d9ead941e831b0"})[e]+".js";
r.miniCssF=e=>"static/css/editor.css";
r.p="/_next/";
'''


class DependencyIntegrationTests(unittest.TestCase):
    def engine(self, folder, *, resume=False, missing=()):
        responses = {
            PAGE: ('<html><head><script src="' + RUNTIME_URL + '"></script></head><body>Editor</body></html>', "text/html"),
            RUNTIME_URL: (RUNTIME, "application/javascript"),
            CHUNK_3D: ('const preload = () => import("./support.mjs");', "application/javascript"),
            CHUNK_EDITOR: ('const editor = "lazy editor fixture";', "application/javascript"),
            CSS: ('@font-face{font-family:ui;src:url("/fonts/ui.woff2")}', "text/css"),
            SUPPORT: ('export const renderer = "fixture";', "application/javascript"),
            FONT: (b"font fixture", "font/woff2"),
        }
        calls = []
        engine = SiteDownloader(
            PAGE, str(folder), site_wide=False, maximo=False, opt_js=False,
            opt_maps=False, opt_sitemap=False, render_js=False, bundles=True,
            resume=resume, delay=0, log=lambda _: None,
        )
        engine.probe = lambda: "ok"

        def fetch(url, **_):
            calls.append(url)
            if url in missing or url not in responses:
                return None
            content, content_type = responses[url]
            response = Response()
            response.url = url
            response.status_code = 200
            response.headers["content-type"] = content_type
            response._content = content.encode() if isinstance(content, str) else content
            return response

        engine.fetch = fetch
        return engine, calls

    def test_declared_lazy_assets_are_downloaded_and_indexed_for_offline_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "capture"
            engine, calls = self.engine(folder)
            # The scan and fetch graph do not execute the remote runtime.
            with patch("subprocess.run", side_effect=AssertionError("must not run site JavaScript")):
                self.assertTrue(engine.run())
            for url in (RUNTIME_URL, CHUNK_3D, CHUNK_EDITOR, CSS, SUPPORT, FONT):
                self.assertIn(url, calls)
                self.assertIn(engine.assets[url], engine.written)
                self.assertTrue((folder / engine.assets[url]).is_file())
            coverage = json.loads((folder / "_arquivo_web/cobertura.json").read_text())
            self.assertEqual(coverage["missing_dependencies"], [])
            self.assertEqual(set(coverage["declared_dependencies"]), {CHUNK_3D, CHUNK_EDITOR, CSS, SUPPORT})
            self.assertFalse(coverage["functionality_verified"])
            self.assertIn("/_arquivo_web_replay.js", (folder / "editor/index.html").read_text())

            observed = {url: path for url, path in engine.assets.items() if path in engine.written}
            observed.update(engine.observed)
            package(folder, root / "site.zip", {
                "url": PAGE, "render": False, "bundles": True,
                "extra_urls": [], "observed": observed, "demo": False,
            })
            replay = (folder / "_arquivo_web_replay.js").read_text()
            index, _ = json.JSONDecoder().raw_decode(replay.rsplit("\nreplayCapturedResponses(", 1)[1])
            with zipfile.ZipFile(root / "site.zip") as archive:
                for url in (RUNTIME_URL, CHUNK_3D, CHUNK_EDITOR, CSS, SUPPORT, FONT):
                    self.assertEqual(index[url], "/" + quote(engine.assets[url], safe="/"))
                    self.assertIn(engine.assets[url], archive.namelist())

    def test_resume_rescans_saved_runtime_and_retries_missing_declared_chunk(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            first, _ = self.engine(folder, missing={CHUNK_EDITOR})
            self.assertTrue(first.run())
            before = json.loads((folder / "_arquivo_web/cobertura.json").read_text())
            self.assertEqual(before["missing_dependencies"], [CHUNK_EDITOR])
            self.assertFalse(first.assets[CHUNK_EDITOR])

            resumed, calls = self.engine(folder, resume=True)
            self.assertTrue(resumed.run())
            self.assertIn(CHUNK_EDITOR, calls)
            self.assertNotIn(RUNTIME_URL, calls)
            self.assertNotIn(CHUNK_3D, calls)
            self.assertGreater(resumed.resumed_skipped, 0)
            self.assertTrue((folder / resumed.assets[CHUNK_EDITOR]).is_file())
            after = json.loads((folder / "_arquivo_web/cobertura.json").read_text())
            self.assertEqual(after["missing_dependencies"], [])
            self.assertEqual(after["failed_urls"], [])


if __name__ == "__main__":
    unittest.main()
