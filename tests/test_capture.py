import json
import tempfile
import unittest
from collections import deque
from pathlib import Path

from bs4 import BeautifulSoup
from requests import Response

from engine import SiteDownloader


class ModuleCaptureTests(unittest.TestCase):
    def test_nested_import_and_declared_model_variants(self):
        source = "https://example.org/editor"
        libraries = "https://cdn.example.org/lib/"
        page = (
            '<html><head><script type="importmap">'
            '{"imports":{"lib/":"https://cdn.example.org/lib/"}}</script></head>'
            '<body><script>catalog={"cosmetics":{"kind":{"wide":{},"slim":{}}}};</script>'
            '<script type="module" src="/app.js?v=1"></script></body></html>'
        )
        responses = {
            source.replace("/editor", "/app.js?v=1"): 'import "lib/model.js"; const file = `/models/${options.kind}.obj`;',
            libraries + "model.js": 'export { mesh } from "./mesh.js?v=2";',
            libraries + "mesh.js?v=2": "export const mesh = 1;",
            "https://example.org/models/wide.obj": "o wide",
            "https://example.org/models/slim.obj": "o slim",
        }
        with tempfile.TemporaryDirectory() as folder:
            engine = SiteDownloader(source, folder, maximo=False, opt_js=False, log=lambda _: None)

            def fetch(url, **kwargs):
                reply = Response()
                reply.url = url
                reply.status_code = 200
                reply._content = responses[url].encode()
                return reply

            engine.fetch = fetch
            engine.process_page(source, page, 0, deque())
            html = BeautifulSoup((Path(folder) / "editor/index.html").read_text(), "html.parser")
            aliases = json.loads(html.find("script", type="importmap").string)
            script = "/" + engine.assets["https://example.org/app.js?v=1"]
            self.assertEqual(aliases["scopes"][script]["lib/model.js"], "/" + engine.assets[libraries + "model.js"])
            self.assertTrue((Path(folder) / engine.assets[libraries + "mesh.js?v=2"]).is_file())
            self.assertEqual((Path(folder) / "models/slim.obj").read_text(), "o slim")
