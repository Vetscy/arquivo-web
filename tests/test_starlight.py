import http.client
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import offline_server


class StarlightServerTests(unittest.TestCase):
    def test_cached_and_online_colors(self):
        route = "/dev-tools/skin-creator-color/red.webp"
        remote = offline_server.STARLIGHT_ORIGIN + route
        with tempfile.TemporaryDirectory() as folder, patch.object(offline_server, "ROOT", Path(folder)):
            root = Path(folder)
            (root / "red.webp").write_bytes(b"cached")
            page = root / "apps/skin-creator/index.html"
            page.parent.mkdir(parents=True)
            page.write_text("<title>Editor</title>")
            with ThreadingHTTPServer(("127.0.0.1", 0), offline_server.OfflineHandler) as server:
                server.starlight = True
                server.observed = {remote + "?colorLibrary=saved": "red.webp"}
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                client = http.client.HTTPConnection("127.0.0.1", server.server_port)

                def get(path):
                    client.request("GET", path)
                    reply = client.getresponse()
                    return reply, reply.read()

                try:
                    reply, body = get(route + "?colorLibrary=saved")
                    self.assertEqual((reply.status, body), (200, b"cached"))
                    reply, _ = get(route + "?colorLibrary=new")
                    self.assertEqual((reply.status, reply.getheader("Location")), (307, remote + "?colorLibrary=new"))
                    reply, _ = get("/apps/skin-creator/")
                    self.assertEqual(reply.getheader("Content-Security-Policy"), offline_server.STARLIGHT_POLICY)
                    self.assertEqual(get("/unrelated")[0].status, 404)
                    server.starlight = False
                    self.assertEqual(get(route + "?colorLibrary=new")[0].status, 404)
                    self.assertEqual(get("/apps/skin-creator/")[0].getheader("Content-Security-Policy"), offline_server.POLICY)
                finally:
                    client.close()
                    server.shutdown()
                    thread.join()
