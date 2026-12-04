"""Integração do replay em Chromium; todas as respostas vêm de uma fixture local."""

import contextlib
import json
import os
import shutil
import unittest
from pathlib import Path
from urllib.parse import quote

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

try:  # unittest discover -s tests carrega os módulos sem o prefixo tests.
    from test_offline_replay import archive_server
except ModuleNotFoundError as exc:
    if exc.name != "test_offline_replay":
        raise
    from tests.test_offline_replay import archive_server


SOURCE = "https://editor.example.org/workspace/"
WORKSPACE = "_external/editor.example.org/workspace/index.html"
EDITOR_URL = "https://studio.example.org/editor?mode=captured"
EDITOR_FILE = "_external/studio.example.org/editor/index_captured.html"
FRAME_URL = "https://editor.example.org/embedded/index.html"
FRAME_FILE = "_external/editor.example.org/embedded/index.html"


def replay_fixture():
    observed = {
        SOURCE: WORKSPACE,
        "https://editor.example.org/lazy.js?dpl=one": "_external/editor.example.org/lazy_one.js",
        "https://assets.example.org/editor.css?v=3": "_external/assets.example.org/editor_3.css",
        "https://editor.example.org/api/state?version=one": "_external/editor.example.org/state_one.json",
        "https://editor.example.org/worker.js?v=1": "_external/editor.example.org/worker_one.js",
        "https://editor.example.org/worker-dependency.js?v=2": "_external/editor.example.org/dependency_two.js",
        EDITOR_URL: EDITOR_FILE,
        FRAME_URL: FRAME_FILE,
    }
    page_map = {SOURCE: WORKSPACE, EDITOR_URL: EDITOR_FILE}
    urls = {url: "/" + quote(name, safe="/") for url, name in observed.items()}
    pages = {url: "/" + quote(name, safe="/") for url, name in page_map.items()}
    replay = (Path(__file__).resolve().parents[1] / "replay.js").read_text(encoding="utf-8")
    replay += "\nreplayCapturedResponses(" + json.dumps(urls) + ", document.currentScript.dataset.source, " + json.dumps(pages) + ");\n"
    files = {
        WORKSPACE: (
            '<!doctype html><html><head><meta charset="utf-8">'
            '<script src="/_arquivo_web_replay.js" data-source="' + SOURCE + '"></script>'
            '</head><body><h1>Captured workspace</h1><div id="styled">Style fixture</div></body></html>'
        ),
        EDITOR_FILE: '<!doctype html><html><body><h1 id="editor-ready">Captured editor</h1></body></html>',
        FRAME_FILE: '<!doctype html><html><body><h1 id="embedded-ready">Captured embedded document</h1></body></html>',
        "_arquivo_web_replay.js": replay,
        observed["https://editor.example.org/lazy.js?dpl=one"]: 'window.lazyResult = "captured chunk";',
        observed["https://assets.example.org/editor.css?v=3"]: "#styled { color: rgb(12, 34, 56); }",
        observed["https://editor.example.org/api/state?version=one"]: '{"status":"offline","revision":7}',
        observed["https://editor.example.org/worker.js?v=1"]: (
            'importScripts("/worker-dependency.js?v=2");'
            'self.onmessage = event => self.postMessage({answer: capturedBase + event.data});'
        ),
        observed["https://editor.example.org/worker-dependency.js?v=2"]: "self.capturedBase = 40;",
    }
    return files, observed


class ReplayBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        required = os.environ.get("ARQUIVO_WEB_REQUIRE_BROWSER") == "1"
        if sync_playwright is None:
            if required:
                raise RuntimeError("Playwright é obrigatório nesta execução de testes.")
            raise unittest.SkipTest("Playwright não está instalado.")
        cls.playwright = sync_playwright().start()
        executable = cls.playwright.chromium.executable_path
        if not Path(executable).is_file():
            executable = shutil.which("chromium") or shutil.which("google-chrome")
        if not executable:
            cls.playwright.stop()
            if required:
                raise RuntimeError("Chromium é obrigatório nesta execução de testes.")
            raise unittest.SkipTest("Chromium não está instalado.")
        try:
            cls.browser = cls.playwright.chromium.launch(
                executable_path=executable, headless=True, args=["--no-sandbox"], timeout=15000
            )
        except Exception as exc:
            cls.playwright.stop()
            if required:
                raise RuntimeError("Chromium não iniciou nos testes obrigatórios.") from exc
            raise unittest.SkipTest(f"Chromium indisponível neste ambiente: {type(exc).__name__}.") from exc

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        files, observed = replay_fixture()
        _, _, self.origin, _ = stack.enter_context(
            archive_server(files, observed, source="https://www.example.org/")
        )
        self.context = self.browser.new_context(service_workers="block")
        self.addCleanup(self.context.close)
        self.context.set_default_timeout(5000)
        self.context.set_default_navigation_timeout(8000)
        self.requests = []
        self.external_requests = []
        self.page_errors = []

        def route_request(route):
            if route.request.url.startswith(self.origin + "/"):
                route.continue_()
            else:
                self.external_requests.append(route.request.url)
                route.abort()

        def record_request(request):
            self.requests.append((request.method, request.url))
            if not request.url.startswith(self.origin + "/"):
                self.external_requests.append(request.url)

        self.context.route("**/*", route_request)
        self.context.on("request", record_request)
        self.page = self.context.new_page()
        self.page.on("pageerror", lambda error: self.page_errors.append(str(error)))
        response = self.page.goto(self.origin + "/" + WORKSPACE, wait_until="load")
        self.assertEqual(response.status, 200)

    def tearDown(self):
        self.assertEqual(self.external_requests, [], "O replay tentou acessar a rede externa.")
        self.assertEqual(self.page_errors, [], "O navegador encontrou um erro JavaScript.")

    def test_lazy_resources_requests_and_worker_use_captured_files(self):
        result = self.page.evaluate("""async () => {
            let deadline;
            const work = async () => {
                const script = document.createElement('script');
                const chunkLoaded = new Promise((resolve, reject) => {
                    script.onload = resolve;
                    script.onerror = () => reject(new Error('Captured chunk did not load'));
                });
                script.src = '/lazy.js?dpl=one#loaded';
                document.head.append(script);
                const style = document.createElement('link');
                style.rel = 'stylesheet';
                const cssLoaded = new Promise((resolve, reject) => {
                    style.onload = resolve;
                    style.onerror = () => reject(new Error('Captured stylesheet did not load'));
                });
                style.setAttribute('href', 'https://assets.example.org/editor.css?v=3');
                document.head.append(style);
                const requested = new URL('/api/state?version=one', location.href);
                const response = await fetch(new Request(requested, {headers: {'x-fixture': 'kept'}}));
                const data = await response.json();
                const head = await fetch(new Request(requested, {method: 'HEAD'}));
                const headBody = await head.text();
                const worker = new Worker('/worker.js?v=1');
                let message;
                try {
                    message = await new Promise((resolve, reject) => {
                        worker.onmessage = event => resolve(event.data);
                        worker.onerror = event => reject(new Error(event.message || 'Captured worker failed'));
                        worker.postMessage(2);
                    });
                } finally { worker.terminate(); }
                await Promise.all([chunkLoaded, cssLoaded]);
                return {
                    chunk: window.lazyResult,
                    script: script.getAttribute('src'),
                    css: style.getAttribute('href'),
                    color: getComputedStyle(document.querySelector('#styled')).color,
                    data, getURL: response.url, headURL: head.url,
                    headStatus: head.status, headBody, message,
                };
            };
            try {
                return await Promise.race([
                    work(),
                    new Promise((_, reject) => {
                        deadline = setTimeout(() => reject(new Error('Local replay timed out')), 7000);
                    }),
                ]);
            } finally { clearTimeout(deadline); }
        }""")
        self.assertEqual(result["chunk"], "captured chunk")
        self.assertEqual(result["script"], "/_external/editor.example.org/lazy_one.js#loaded")
        self.assertEqual(result["css"], "/_external/assets.example.org/editor_3.css")
        self.assertEqual(result["color"], "rgb(12, 34, 56)")
        self.assertEqual(result["data"], {"status": "offline", "revision": 7})
        captured_data = self.origin + "/_external/editor.example.org/state_one.json"
        self.assertEqual(result["getURL"], captured_data)
        self.assertEqual(result["headURL"], captured_data)
        self.assertEqual((result["headStatus"], result["headBody"]), (200, ""))
        self.assertEqual(result["message"], {"answer": 42})
        self.assertIn(("GET", self.origin + "/_external/editor.example.org/worker_one.js"), self.requests)
        self.assertIn(("GET", self.origin + "/worker-dependency.js?v=2"), self.requests)
        self.assertIn(("HEAD", captured_data), self.requests)

    def test_hydrated_external_editor_link_navigates_to_local_html(self):
        self.page.evaluate("""url => {
            const link = document.createElement('a');
            link.id = 'open-editor';
            link.textContent = 'Abrir editor';
            link.setAttribute('target', '_self');
            link.setAttribute('href', url + '#/scene?name=demo');
            document.body.append(link);
        }""", EDITOR_URL)
        link = self.page.locator("#open-editor")
        expected = self.origin + "/" + EDITOR_FILE + "#/scene?name=demo"
        self.assertEqual(link.evaluate("node => node.href"), expected)
        self.assertEqual(link.get_attribute("target"), "_self")
        link.click()
        self.page.wait_for_url(expected, wait_until="domcontentloaded", timeout=8000)
        self.assertEqual(self.page.locator("#editor-ready").inner_text(), "Captured editor")
        self.assertEqual(self.page.url, expected)
        self.assertIn(("GET", self.origin + "/" + EDITOR_FILE), self.requests)

    def test_same_origin_iframe_observed_as_html_loads_without_page_map(self):
        # FRAME_URL está em observed e deliberadamente ausente de page_map.
        expected = self.origin + "/" + FRAME_FILE
        with self.page.expect_response(expected, timeout=5000) as loaded:
            self.page.evaluate("""url => {
                const frame = document.createElement('iframe');
                frame.id = 'captured-frame';
                frame.title = 'Captured embedded document';
                frame.setAttribute('src', url + '#canvas');
                document.body.append(frame);
            }""", FRAME_URL)
        self.assertEqual(loaded.value.status, 200)
        policy = loaded.value.headers.get("content-security-policy", "")
        self.assertIn("frame-ancestors 'self'", policy)
        self.assertIn("connect-src 'self'", policy)
        embedded = self.page.frame_locator("#captured-frame").locator("#embedded-ready")
        embedded.wait_for(state="visible", timeout=5000)
        self.assertEqual(embedded.inner_text(), "Captured embedded document")
        frame = self.page.locator("#captured-frame")
        self.assertEqual(frame.evaluate("node => node.src"), expected + "#canvas")
        self.assertEqual(frame.evaluate("node => node.contentWindow.location.origin"), self.origin)
        self.assertIn(("GET", expected), self.requests)


if __name__ == "__main__":
    unittest.main()
