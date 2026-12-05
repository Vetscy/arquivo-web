"""Iframes presentes no HTML precisam funcionar antes da reidratação da SPA."""

import tempfile
import unittest
import zipfile
from pathlib import Path

from bs4 import BeautifulSoup

from run_job import package


class PackageFrameTests(unittest.TestCase):
    def test_embedded_html_observed_as_resource_is_local_in_packaged_document(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "site"
            folder.mkdir()
            (folder / "editor.html").write_text(
                '<!doctype html><html><body><iframe id="absolute" '
                'src="https://editor.example.org/canvas/index.html?build=7#document"></iframe>'
                '<iframe id="relative" src="/canvas/index.html?build=7"></iframe>'
                '<a href="/canvas/index.html?build=7">SPA route</a>'
                '<iframe id="missing" src="https://editor.example.org/private.html"></iframe>'
                '<iframe id="script" src="https://editor.example.org/code.js"></iframe>'
                '<iframe id="unsafe" src="https://editor.example.org/escape.html"></iframe>'
                '<iframe id="malformed" src="http://["></iframe>'
                '</body></html>', encoding="utf-8")
            target = "_external/editor.example.org/canvas/frame_7.html"
            (folder / target).parent.mkdir(parents=True)
            (folder / target).write_text("<html><body>Canvas</body></html>", encoding="utf-8")
            (folder / "code.js").write_text("void 0", encoding="utf-8")
            (root / "outside.html").write_text("outside", encoding="utf-8")
            observed = {
                "https://editor.example.org/tools/editor": "editor.html",
                "https://editor.example.org/canvas/index.html?build=7": target,
                "https://editor.example.org/code.js": "code.js",
                "https://editor.example.org/escape.html": "../outside.html",
            }
            result = root / "site.zip"
            job = {"demo": False, "bundles": True, "observed": observed,
                   "page_map": {"https://editor.example.org/tools/editor": "editor.html"}}
            package(folder, result, job)
            with zipfile.ZipFile(result) as archive:
                soup = BeautifulSoup(archive.read("editor.html"), "html.parser")
            self.assertEqual(soup.find(id="absolute")["src"], "/" + target + "#document")
            self.assertEqual(soup.find(id="relative")["src"], "/" + target)
            self.assertEqual(soup.a["href"], "/canvas/index.html?build=7")
            self.assertEqual(soup.find(id="malformed")["src"], "http://[")
            for name, url in (("missing", "private.html"), ("script", "code.js"), ("unsafe", "escape.html")):
                self.assertEqual(soup.find(id=name)["src"], "https://editor.example.org/" + url)
            first = (folder / "editor.html").read_bytes()
            package(folder, result, job)
            self.assertEqual((folder / "editor.html").read_bytes(), first)


if __name__ == "__main__":
    unittest.main()
