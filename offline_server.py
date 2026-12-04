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
    "base-uri 'none'; object-src 'none'; frame-ancestors 'self'"
)
STARLIGHT_ORIGIN = "https://starlightskins.lunareclipse.studio"
STARLIGHT_PATHS = ("/create-skin/", "/render/skin-creator/", "/dev-tools/skin-creator-color/",
                   "/dev-tools/skin-creator-code/")
api_sources = " ".join(STARLIGHT_ORIGIN + path for path in STARLIGHT_PATHS)
STARLIGHT_POLICY = POLICY.replace("connect-src 'self';", f"connect-src 'self' {api_sources}; "
                                 f"img-src 'self' data: blob: {api_sources};")

for extension, content_type in ((".wasm", "application/wasm"), (".mjs", "text/javascript"), (".woff2", "font/woff2")):
    mimetypes.add_type(content_type, extension)


def archive_file(name):
    """Aceita somente um arquivo existente dentro da cópia; não abre metadados internos."""
    if (not isinstance(name, str) or not name or name.startswith("/") or "\\" in name
            or any(ord(char) < 32 or ord(char) == 127 for char in name)
            or {".", ".."}.intersection(name.split("/"))):
        return None
    try:
        root = ROOT.resolve()
        candidate = (root / name).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            return None
        relative = candidate.relative_to(root)
        if relative.parts[0].casefold() in {"_arquivo_web", "_servidor.py"}:
            return None
        return relative.as_posix()
    except (OSError, ValueError):
        return None


def web_origin(value):
    """Normalização local de identificadores HTTP; esta função nunca resolve DNS."""
    if not isinstance(value, str):
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or "\\" in parsed.netloc or any(ord(char) < 33 for char in parsed.netloc)):
            return ""
        port = parsed.port
        host = parsed.hostname.lower()
        if ":" in host:
            host = "[" + host + "]"
        if port is not None and port != (443 if parsed.scheme == "https" else 80):
            host += ":" + str(port)
        return parsed.scheme + "://" + host
    except (TypeError, ValueError):
        return ""


def resource_path(value):
    if not isinstance(value, str):
        return None
    path = unquote(value or "/")
    if (not path.startswith("/") or path.startswith("//") or "\\" in path
            or any(ord(char) < 32 or ord(char) == 127 for char in path)
            or {".", ".."}.intersection(path.split("/"))):
        return None
    return path


def entry_url(port, entry, fragment=""):
    url = f"http://127.0.0.1:{port}/" + quote(entry, safe="/")
    if (isinstance(fragment, str) and fragment and len(fragment) <= 1500
            and not any(ord(char) < 32 or ord(char) == 127 for char in fragment)):
        url += "#" + quote(fragment, safe="/?=&-_.~%")
    return url


class CaptureIndex:
    """Aliases de recursos já capturados, separados por origem e query exata."""

    def __init__(self, source, observed):
        self.source = web_origin(source)
        self.responses = {}
        self.paths = set()
        self.local_origins = {}
        self.host_origins = {}
        for original, name in observed.items() if isinstance(observed, dict) else ():
            origin = web_origin(original)
            local = archive_file(name)
            if not origin or not local:
                continue
            parsed = urlsplit(original)
            path = resource_path(parsed.path)
            if path is None:
                continue
            self.responses.setdefault((origin, path, parsed.query), set()).add(local)
            self.paths.add((origin, path))
            self.host_origins.setdefault(parsed.netloc.replace(":", "_"), set()).add(origin)
            aliases = {"/" + local}
            if local.endswith("/index.html"):
                aliases.update({"/" + local[:-10], "/" + local[:-11]})
            elif local == "index.html":
                aliases.add("/")
            for alias in aliases:
                self.local_origins.setdefault(alias, set()).add(origin)

    def lookup(self, origins, path, query):
        candidates = set()
        known = False
        for origin in origins:
            candidates.update(self.responses.get((origin, path, query), ()))
            known |= (origin, path) in self.paths
        return (next(iter(candidates)) if len(candidates) == 1 else None), known

    def external(self, path):
        parts = path.split("/", 3)
        if len(parts) == 4 and parts[1] == "_external":
            return self.host_origins.get(parts[2], set()), "/" + parts[3]
        return set(), path

    def referrer_origins(self, referrer, local_origin):
        if not referrer or web_origin(referrer) != local_origin:
            return set()
        path = resource_path(urlsplit(referrer).path)
        if path is None:
            return set()
        origins = self.local_origins.get(path)
        if origins:
            return origins
        origins, _ = self.external(path)
        return origins


class OfflineHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        editor = self.path.startswith("/apps/skin-creator/") and self.path.endswith(".html")
        self.send_header("Content-Security-Policy", STARLIGHT_POLICY if getattr(self.server, "starlight", False) and editor else POLICY)
        # Permite resolver raízes de CSS/workers locais de subdomínios sem enviar Referer externo.
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def capture_index(self):
        observed = getattr(self.server, "observed", {})
        source = getattr(self.server, "source_url", "")
        if not source and getattr(self.server, "starlight", False):
            source = STARLIGHT_ORIGIN
        stamp = (id(observed), len(observed) if isinstance(observed, dict) else 0, source, str(ROOT))
        if getattr(self.server, "_capture_stamp", None) != stamp:
            self.server._capture_index = CaptureIndex(source, observed)
            self.server._capture_stamp = stamp
        return self.server._capture_index

    def serve_file(self, name):
        local = archive_file(name)
        if local is None:
            self.send_error(404)
            return None
        self.path = quote("/" + local, safe="/")
        return super().send_head()

    def send_head(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self.send_error(403)
            return None
        try:
            url = urlsplit(self.path)
            path = resource_path(url.path)
        except ValueError:
            path = None
        if path is None or url.scheme or url.netloc:
            self.send_error(404)
            return None
        index = self.capture_index()
        online = (getattr(self.server, "starlight", False) and path.startswith(STARLIGHT_PATHS)
                  and "%" not in path)
        remote = STARLIGHT_ORIGIN + url.path + ("?" + url.query if url.query else "") if online else ""
        origins, original_path = index.external(path)
        if not origins:
            # Uma navegação /painel continua sendo /painel. Somente sub-recursos podem
            # herdar a origem de uma página/worker arquivada em /_external/<host>/.
            destination = self.headers.get("Sec-Fetch-Dest")
            if (self.headers.get("Sec-Fetch-Mode") != "navigate"
                    and destination not in {None, "document", "iframe", "frame"}):
                origins = index.referrer_origins(self.headers.get("Referer"),
                                                 f"http://127.0.0.1:{self.server.server_port}")
            if not origins:
                origins = {index.source} if index.source else set()
        saved, known = index.lookup(origins, original_path, url.query)
        if saved:
            return self.serve_file(saved)
        # Não entrega uma resposta de outra query para uma URL de API/chunk conhecida.
        if known and not online:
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
        if not online or not url.query:
            options.extend((path, posixpath.join(path, "index.html"), path + ".html", path + ".json"))
        for option in options:
            if archive_file(option):
                return self.serve_file(option)
        if online:
            self.send_response(307)
            self.send_header("Location", remote)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        self.send_error(404)
        return None


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), OfflineHandler) as server:
        server.starlight = False
        server.observed = {}
        server.source_url = ""
        entry_fragment = ""
        try:
            meta = json.loads((ROOT / "_arquivo_web/captura.json").read_text(encoding="utf-8"))
            server.source_url = meta.get("url", "")
            entry_fragment = meta.get("entry_fragment", "")
            origin = urlsplit(meta.get("url", ""))
            server.starlight = (origin.scheme == "https" and origin.netloc.lower() == "starlightskins.lunareclipse.studio"
                                and (ROOT / "apps/skin-creator").is_dir())
            server.observed = meta.get("observed", {})
            entry = meta["entry"]
            file = (ROOT / entry).resolve()
            entry = file.relative_to(ROOT).as_posix() if file.is_file() else ""
        except (OSError, KeyError, TypeError, ValueError):
            entry = ""
        url = entry_url(server.server_port, entry, entry_fragment)
        print(f"Cópia disponível em {url}\nPressione Ctrl+C para fechar.", flush=True)
        if server.starlight:
            print("Skin Creator: cores e combinações ausentes no ZIP usam a API online do Starlight.", flush=True)
        threading.Timer(0.25, webbrowser.open, args=(url,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
