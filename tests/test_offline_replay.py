"""Replay de GETs capturados: sem DNS, proxies, POST ou troca de query."""

import contextlib
import http.client
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import offline_server


class QuietHandler(offline_server.OfflineHandler):
    def log_message(self, *args):
        pass


@contextlib.contextmanager
def archive_server(files, observed, source="https://www.example.org/home"):
    with tempfile.TemporaryDirectory() as folder, patch.object(offline_server, "ROOT", Path(folder)):
        root = Path(folder)
        for name, body in files.items():
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(body.encode() if isinstance(body, str) else body)
        with ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler) as server:
            server.starlight = False
            server.source_url = source
            server.observed = observed
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            origin = f"http://127.0.0.1:{server.server_port}"

            def request(path, method="GET", headers=None):
                client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    client.request(method, path, headers=headers or {})
                    reply = client.getresponse()
                    return reply.status, dict(reply.getheaders()), reply.read()
                finally:
                    client.close()

            try:
                yield root, server, origin, request
            finally:
                server.shutdown()
                worker.join(timeout=5)


class OfflineReplayTests(unittest.TestCase):
    def test_entry_hash_routes_are_encoded_without_breaking_startup(self):
        base = "http://127.0.0.1:8000/_external/editor.example.org/index.html"
        self.assertEqual(offline_server.entry_url(8000, "_external/editor.example.org/index.html", "/editor?id=3&name=João"),
                         base + "#/editor?id=3&name=Jo%C3%A3o")
        self.assertEqual(offline_server.entry_url(8000, "_external/editor.example.org/index.html", "/editor?name=Jo%C3%A3o"),
                         base + "#/editor?name=Jo%C3%A3o")
        for invalid in [None, {}, 5, "x" * 1501, "a\nb", "a\x00b", "a\x7fb"]:
            self.assertEqual(offline_server.entry_url(8000, "_external/editor.example.org/index.html", invalid), base)

    def test_queries_and_external_paths_use_only_existing_captured_files(self):
        observed = {
            "https://www.example.org/_next/chunk.js?dpl=one": "_next/chunk_one.js",
            "https://www.example.org/_next/chunk.js?dpl=two": "_next/chunk_two.js",
            "https://cdn.example.org/fonts/ui.woff2?v=9": "_external/cdn.example.org/font_9.woff2",
            "https://www.example.org/missing.json": "does-not-exist.json",
        }
        files = {
            "_next/chunk_one.js": "window.version = 1;",
            "_next/chunk_two.js": "window.version = 2;",
            "_next/chunk.js": "uncaptured fallback",
            "_external/cdn.example.org/font_9.woff2": b"font fixture",
        }
        with archive_server(files, observed) as (_, _, _, request):
            for query, expected in [("one", b"window.version = 1;"), ("two", b"window.version = 2;")]:
                status, headers, body = request("/_next/chunk.js?dpl=" + query)
                self.assertEqual((status, body), (200, expected))
                self.assertIn("javascript", headers["Content-type"])
            self.assertEqual(request("/_next/chunk.js?dpl=unknown")[0], 404)
            self.assertEqual(request("/_external/cdn.example.org/fonts/ui.woff2?v=9")[2], b"font fixture")
            self.assertEqual(request("/_external/cdn.example.org/fonts/ui.woff2?v=10")[0], 404)
            self.assertEqual(request("/missing.json")[0], 404)
            self.assertEqual(request("/_next/chunk.js?dpl=one", method="HEAD")[::2], (200, b""))

    def test_subdomain_assets_keep_their_origin_without_rewriting_navigation(self):
        observed = {
            "https://www.example.org/chunk.js?v=1": "main.js",
            "https://editor.example.org/app": "_external/editor.example.org/app/index.html",
            "https://editor.example.org/chunk.js?v=1": "_external/editor.example.org/editor.js",
            "https://editor.example.org/worker.js?kind=one": "_external/editor.example.org/worker_one.js",
            "https://editor.example.org/dependency.js?v=2": "_external/editor.example.org/dependency_two.js",
            "https://www.example.org/account": "account/index.html",
            "https://editor.example.org/account": "_external/editor.example.org/account/index.html",
        }
        files = {name: "editor" if "_external/" in name else "main" for name in observed.values()}
        with archive_server(files, observed) as (_, _, origin, request):
            page = origin + "/_external/editor.example.org/app/"
            script_headers = {"Referer": page, "Sec-Fetch-Dest": "script", "Sec-Fetch-Mode": "no-cors"}
            self.assertEqual(request("/chunk.js?v=1", headers=script_headers)[2], b"editor")
            self.assertEqual(request("/chunk.js?v=1")[2], b"main")
            worker_headers = {"Referer": origin + "/_external/editor.example.org/worker_one.js",
                              "Sec-Fetch-Dest": "script", "Sec-Fetch-Mode": "same-origin"}
            self.assertEqual(request("/dependency.js?v=2", headers=worker_headers)[2], b"editor")
            self.assertEqual(request("/dependency.js?v=3", headers=worker_headers)[0], 404)
            navigation = {"Referer": page, "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate"}
            self.assertEqual(request("/account", headers=navigation)[2], b"main")
            self.assertEqual(request("/account", headers={**navigation, "Sec-Fetch-Dest": "iframe"})[2], b"main")
            self.assertEqual(request("/_external/editor.example.org/account")[2], b"editor")
            external = {**script_headers, "Referer": "https://editor.example.org/app"}
            self.assertEqual(request("/chunk.js?v=1", headers=external)[2], b"main")
            headers = request("/_external/editor.example.org/app/")[1]
            self.assertEqual(headers["Referrer-Policy"], "same-origin")
            self.assertEqual(headers["Content-Security-Policy"], offline_server.POLICY)
            self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])

    def test_index_does_not_serve_internal_or_traversing_paths_or_proxy(self):
        files = {"safe.json": '{"ok": true}', "_arquivo_web/captura.json": "private", "_servidor.py": "private"}
        observed = {
            "https://www.example.org/safe": "safe.json",
            "https://www.example.org/traverse": "../outside.txt",
            "https://www.example.org/metadata": "_arquivo_web/captura.json",
            "https://www.example.org/server": "_servidor.py",
            "https://www.example.org/absolute": "/etc/passwd",
            "https://www.example.org/backslash": "..\\outside.txt",
            "https://user:password@www.example.org/credentials": "safe.json",
        }
        with archive_server(files, observed) as (root, server, _, request):
            outside = root.parent / (root.name + "-outside.txt")
            outside.write_text("secret")
            try:
                (root / "escape.txt").symlink_to(outside)
                server.observed["https://www.example.org/symlink"] = "escape.txt"
                for route in ["/traverse", "/metadata", "/server", "/absolute", "/backslash", "/credentials",
                              "/symlink", "/_arquivo_web/captura.json", "/_servidor.py", "/%2e%2e/outside.txt",
                              "/%5coutside.txt", "/%00safe", "http://example.net/safe", "/not-captured"]:
                    with self.subTest(route=route):
                        headers = {"Host": f"127.0.0.1:{server.server_port}"} if route.startswith("http:") else None
                        self.assertEqual(request(route, headers=headers)[0], 404)
                self.assertEqual(request("/safe", headers={"Host": "evil.example"})[0], 403)
                self.assertEqual(request("/safe", method="POST")[0], 501)
                self.assertEqual(request("/safe", method="PUT")[0], 501)
                self.assertEqual(request("/safe")[2], b'{"ok": true}')
                self.assertNotIn("Location", request("/not-captured")[1])
            finally:
                outside.unlink()

    def test_invalid_metadata_and_ambiguous_captures_fail_closed(self):
        observed = {
            "http://cdn.example.org/asset.js?v=1": "one.js",
            "https://cdn.example.org/asset.js?v=1": "two.js",
        }
        with archive_server({"one.js": "one", "two.js": "two"}, observed, source=None) as (_, server, _, request):
            self.assertEqual(request("/_external/cdn.example.org/asset.js?v=1")[0], 404)
            server.observed = ["invalid metadata"]
            self.assertEqual(request("/one.js")[2], b"one")
            self.assertEqual(request("/unknown")[0], 404)


class RuntimeReplayTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node não está instalado")
    def test_dom_resource_and_request_contracts(self):
        script = Path(__file__).with_name("replay_contract.js")
        result = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Replay contracts passed", result.stdout)
