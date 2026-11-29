"""Servidor local da cópia. Usa somente a biblioteca padrão do Python."""

import hashlib
import json
import mimetypes
import posixpath
import threading
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

ROOT = Path(__file__).resolve().parent
POLICY = (
    "default-src 'self' data: blob:; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; "
    "style-src 'self' 'unsafe-inline' data:; connect-src 'self'; form-action 'none'; "
    "base-uri 'none'; object-src 'none'; frame-ancestors 'none'"
)
for extension, content_type in ((".wasm", "application/wasm"), (".mjs", "text/javascript"), (".woff2", "font/woff2")):
    mimetypes.add_type(content_type, extension)


class OfflineHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header("Content-Security-Policy", POLICY)
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def send_head(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self.send_error(403)
            return None
        url = urlsplit(self.path)
        path = unquote(url.path)
        if not path.startswith("/") or "\\" in path or "\x00" in path:
            self.send_error(404)
            return None
        path = path.lstrip("/")
        stem, extension = posixpath.splitext(path)
        options = []
        if url.query:
            key = hashlib.md5(url.query.encode()).hexdigest()[:8]
            if path.endswith("/") or not path:
                options.append(path + f"index_{key}.html")
            elif extension:
                options.extend((f"{stem}_{key}{extension}", f"{stem}_{key}.html"))
            else:
                options.extend((f"{path}/index_{key}.html", f"{path}_{key}.json"))
        options.extend((path, posixpath.join(path, "index.html"), path + ".html", path + ".json"))
        for option in options:
            candidate = (ROOT / option).resolve()
            if candidate.is_relative_to(ROOT) and candidate.is_file():
                relative = candidate.relative_to(ROOT)
                if relative.parts[0].casefold() not in {"_arquivo_web", "_servidor.py"}:
                    self.path = quote("/" + "/".join(relative.parts), safe="/")
                    return super().send_head()
        self.send_error(404)
        return None


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), OfflineHandler) as server:
        try:
            entry = json.loads((ROOT / "_arquivo_web/captura.json").read_text(encoding="utf-8"))["entry"]
            file = (ROOT / entry).resolve()
            entry = file.relative_to(ROOT).as_posix() if file.is_file() else ""
        except (OSError, KeyError, TypeError, ValueError):
            entry = ""
        url = f"http://127.0.0.1:{server.server_port}/" + quote(entry, safe="/")
        print(f"Cópia disponível em {url}\nPressione Ctrl+C para fechar.", flush=True)
        threading.Timer(0.25, webbrowser.open, args=(url,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
