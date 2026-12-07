"""Motor de captura adaptado do Site Downloader v4 enviado com o projeto."""

import concurrent.futures
import hashlib
import json
import os
import posixpath
import re
import threading
import time
from collections import Counter, deque
from html import unescape
from pathlib import Path
from urllib.parse import quote, unquote, urldefrag, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup
from network import NetworkError, PublicHTTP, safe_component
from javascript import discover_dependencies


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


PAGE_EXT = {"", ".html", ".htm", ".php", ".asp", ".aspx", ".jsp", ".shtml", ".cfm", ".xhtml"}


SKIP_SCHEMES = ("data:", "javascript:", "mailto:", "tel:", "#", "about:", "blob:", "sms:", "whatsapp:")


CSS_URL = re.compile(r'url\(\s*([\'"]?)(.*?)\1\s*\)', re.I)


CSS_IMPORT = re.compile(r'@import\s+([\'"])(.*?)\1', re.I)


SRC_ATTRS = ("src", "data-src", "data-lazy-src", "data-original", "poster", "data-poster")


SRCSET_ATTRS = ("srcset", "data-srcset")


HANDLED_ATTRS = set(SRC_ATTRS) | set(SRCSET_ATTRS)


META_IMAGES = {"og:image", "og:image:url", "og:video", "twitter:image", "msapplication-tileimage",
               "msapplication-square150x150logo", "msapplication-wide310x150logo"}


KNOWN_EXT = ("js|mjs|css|map|json|png|jpe?g|gif|svg|webp|avif|ico|bmp|woff2?|ttf|otf|eot|"
             "mp4|webm|ogg|mp3|wav|m4a|pdf|html?|xml|txt|wasm|zip|csv|webmanifest|glb|gltf|obj|mtl|bin|ktx2|lottie")


JS_STR = re.compile(
    r'''["'`]((?:https?:)?//[^"'`\s<>\\]+?\.(?:EXT)(?:\?[^"'`\s<>\\]*)?|[\w\-./@~+%]+\.(?:EXT)(?:\?[^"'`\s<>\\]*)?)["'`]'''
    .replace("EXT", KNOWN_EXT), re.I)


DATA_URL = re.compile(r'^\s*(?:https?:)?[^\s"\'<>]*\.(?:EXT)(?:\?[^\s"\'<>]*)?\s*$'.replace("EXT", KNOWN_EXT), re.I)


SMAP = re.compile(r'(?://[#@]|/\*[#@])\s*sourceMappingURL=([^\s*]+)')


NON_HTML_EXT = {".js", ".mjs", ".css", ".map", ".json", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp",
                ".avif", ".ico", ".bmp", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp4", ".webm",
                ".ogg", ".mp3", ".wav", ".m4a", ".pdf", ".wasm", ".zip", ".webmanifest", ".glb", ".gltf", ".obj", ".mtl", ".bin", ".ktx2"}


ASSET_EXTS = NON_HTML_EXT | {".xml", ".txt", ".csv", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".rar",
                             ".7z", ".gz", ".tar", ".apk", ".exe", ".mov", ".avi", ".mkv", ".flac", ".aac",
                             ".tiff", ".tif", ".heic", ".rtf", ".odt", ".ods", ".epub", ".swf", ".py"}


SCRIPT_EXT = {".php", ".asp", ".aspx", ".jsp", ".shtml", ".cfm", ".xhtml"}


TRAP_RE = re.compile(r"(?<![a-z0-9])log-?out(?![a-z])|(?<![a-z0-9])sign-?out(?![a-z])|add[-_]to[-_]cart|"
                     r"remove_item|undo_item|wc-ajax|admin-ajax|[?&]action=(?:logout|add|remove|delete)|"
                     r"[?&](?:orderby|sortby|filter_[\w-]+|min_price|max_price|per_page|replytocom|"
                     r"add_to_wishlist|add_to_compare)=", re.I)


TRACK_RE = re.compile(r"(?i)^(utm_\w+|fbclid|gclid|mc_cid|mc_eid|_ga|yclid|msclkid)(=|$)")


def is_page_ext(ext):
    """True para páginas (.html/.php...), sem extensão, ou com 'extensão falsa' (ex.: /produto/tenis-1.5)."""
    return ext in PAGE_EXT or ext not in ASSET_EXTS


IGNORE_HOSTS = ("google-analytics.com", "googletagmanager.com", "doubleclick.net", "facebook.net",
                "facebook.com/tr", "hotjar.com", "w3.org", "schema.org", "googleapis.com/maps",
                "clarity.ms", "connect.facebook")


CT_EXT = [("json", ".json"), ("javascript", ".js"), ("text/css", ".css"), ("svg", ".svg"), ("png", ".png"),
          ("jpeg", ".jpg"), ("webp", ".webp"), ("gif", ".gif"), ("avif", ".avif"), ("woff2", ".woff2"),
          ("font/woff", ".woff"), ("font/ttf", ".ttf"), ("xml", ".xml"), ("pdf", ".pdf"), ("mp4", ".mp4")]


COMMON_FILES = ["/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/site.webmanifest",
                "/manifest.json", "/manifest.webmanifest", "/browserconfig.xml", "/humans.txt", "/ads.txt",
                "/sw.js", "/service-worker.js", "/serviceworker.js", "/404.html", "/offline.html",
                "/robots.txt", "/.well-known/security.txt"]


FEEDS = ["/feed", "/feed/", "/feed.xml", "/rss.xml", "/atom.xml", "/index.xml", "/rss", "/feeds/posts/default"]


GROUPS = [
    ("Páginas HTML", {".html", ".htm"}),
    ("CSS", {".css"}),
    ("JavaScript", {".js", ".mjs"}),
    ("Source maps", {".map"}),
    ("Imagens / ícones / logos", {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".ico", ".bmp"}),
    ("Fontes", {".woff", ".woff2", ".ttf", ".otf", ".eot"}),
    ("Áudio / vídeo", {".mp4", ".webm", ".ogg", ".mp3", ".wav", ".m4a"}),
    ("Dados (JSON/XML/TXT/CSV)", {".json", ".xml", ".txt", ".csv", ".webmanifest"}),
    ("Documentos / arquivos", {".pdf", ".zip", ".doc", ".docx", ".xls", ".xlsx", ".py", ".php", ".wasm"}),
]


TECH = [
    ("WordPress", r"wp-content|wp-includes|wp-json"), ("Next.js", r"/_next/|__NEXT_DATA__"),
    ("Nuxt", r"/_nuxt/|__NUXT__"), ("React", r"react(?:-dom)?[.@/-]|data-reactroot|__REACT"),
    ("Vue", r"vue(?:\.|@|/dist)|data-v-[0-9a-f]{6,}"), ("Angular", r"ng-version|angular(?:\.|/)"),
    ("Svelte", r"svelte-"), ("jQuery", r"jquery"), ("Bootstrap", r"bootstrap"), ("Tailwind CSS", r"tailwind"),
    ("Shopify", r"cdn\.shopify\.com|Shopify\."), ("Wix", r"wixstatic\.com|wix\.com"),
    ("Webflow", r"webflow"), ("Squarespace", r"squarespace"), ("Elementor", r"elementor"),
    ("Google Analytics/GTM", r"googletagmanager|google-analytics|gtag\("), ("Firebase", r"firebase"),
    ("Django (csrf)", r"csrfmiddlewaretoken"), ("Laravel (csrf)", r"name=\"_token\"|laravel"),
    ("Blogger", r"blogger\.com|blogspot"), ("Joomla", r"/media/jui/|joomla"), ("Drupal", r"drupal"),
]


def normalize_url(s):
    """Aceita 'meusite.com.br', 'meusite.com.br\\pagina', 'https://...' etc."""
    s = (s or "").strip().strip("\"'").replace("\\", "/")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", s):
        s = "https://" + s.lstrip("/")
    return s


def decode(r):
    """Decodifica a resposta tentando charset do header, depois UTF-8, depois detecção."""
    m = re.search(r"charset=([\w-]+)", r.headers.get("content-type", ""), re.I)
    if m:
        try:
            return r.content.decode(m.group(1), errors="replace")
        except LookupError:
            pass
    try:
        return r.content.decode("utf-8")
    except UnicodeDecodeError:
        return r.content.decode(r.apparent_encoding or "latin-1", errors="replace")


def md5(text):
    return hashlib.md5(text.encode("utf-8", "ignore")).hexdigest()


class SiteDownloader:
    def __init__(self, url, out_dir, max_pages=3000, depth=12, wayback=False, snapshot="",
                 render_js=False, fallback=False, opt_sitemap=True, opt_js=True, opt_maps=True,
                 maximo=True, site_wide=True, auto_wayback=True, log=print, stop=None, delay=0.08,
                 unlimited=False, progress=None,
                 resume=False, bundles=True, extra_urls=None, settle_ms=2500):
        self.resume = bool(resume)
        self.unlimited = bool(unlimited)
        if self.unlimited or not max_pages:
            max_pages = 10_000_000
        if self.unlimited:
            depth = 10_000
        self.progress = progress
        self._pct = 0.0
        self.page_url = normalize_url(url)
        p = urlparse(self.page_url)
        self.start = f"{p.scheme}://{p.netloc}/" if site_wide else self.page_url
        self.out = out_dir
        self.max_pages = max_pages
        self.max_depth = depth
        self.wayback = wayback
        self.snapshot = snapshot.strip()
        self.maximo = maximo
        self.auto_wayback = auto_wayback
        self.force_render = bool(render_js)
        self.render_js = render_js
        self.rendered = 0
        self.pages_failed = 0
        self.skipped_traps = 0
        self.query_count = Counter()
        self.query_cap = 5000 if self.unlimited else 400
        self.fallback = fallback and not wayback
        self.opt_sitemap = opt_sitemap or maximo
        self.opt_js = opt_js or maximo
        self.opt_maps = opt_maps or maximo
        self.log = log
        self.stop = stop or threading.Event()
        self.delay = delay
        self.root_host = self._strip(p.netloc)
        self.bundles = bool(bundles)
        self.extra_urls = list(dict.fromkeys(normalize_url(value) for value in (extra_urls or [])))
        self.page_hosts = {self.root_host, *(self._strip(urlparse(value).netloc) for value in self.extra_urls)}
        self.settle_ms = max(1000, min(int(settle_ms), 15000))
        self.dependencies = set()
        self.dependency_queue = deque()  # imports/chunks confirmados têm prioridade entre páginas
        self.scanned_scripts = set()
        self.script_documents = {}
        self.external_pages = set()
        self.browser_errors = set()
        self.dependency_limit = 20000
        self.session = PublicHTTP(self.stop)
        self.session.headers.update({"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"})
        self.assets = {}          # url -> caminho local (ou None se falhou)
        self.written = set()      # caminhos locais já gravados
        self.resumed_skipped = 0  # quantos arquivos já existiam na pasta e foram pulados (modo continuar)
        self._lock = threading.Lock()  # protege self.assets/self.written/contadores quando baixa em paralelo
        self.planned = set()      # páginas planejadas (chave = caminho local)
        self.extra = []           # arquivos extras a baixar (sitemap / CDX / WordPress)
        self.priority_assets = []  # recursos publicos prioritarios
        self.resource_filter = None
        self.response_filter = None
        self.document_filter = None
        self.prefer_server_html = False
        self.runtime_requests = set()
        self.runtime_failures = set()
        self.limitations = set()
        self.observed = {}  # URL de GET vista no navegador -> arquivo que existe no ZIP
        self.page_files = {}  # páginas HTML salvas, separadas das respostas de recursos
        self.pending_responses = {}
        self.pending_bytes = 0
        self.captured = set()     # URLs vistas pelo navegador (Playwright)
        self.cdx_ts = {}          # chave da URL -> timestamp de uma cópia 200 no Wayback
        self.failed_urls = []
        self.pages_done = 0
        self.found_icon = False
        self.pw_page = None
        self.guess_budget = (12000 if self.unlimited else 2500) if maximo else 1000
        self.techs = set()
        self.first_page_seen = False
        self.recovered_sources = 0
        self.from_wayback = 0
        self.shell_hash = None
        self.todo_ref = deque()
        self.mode_note = ""
        self.disk_bytes = 0
        self.disk_limit = 2 * 1024 ** 3

    # ------------------------------------------------------------------ progresso
    def _prog(self, phase, done=0, total=0, note=""):
        """Deixa os 2% finais para o empacotamento no runner."""
        if not self.progress:
            return
        lo, hi = {"prep": (0, 5), "paginas": (5, 85), "extras": (85, 98),
                  "fim": (98, 98)}[phase]
        frac = min(1.0, done / total) if total else (1.0 if phase == "fim" else 0.0)
        self._pct = max(self._pct, lo + (hi - lo) * frac)
        try:
            self.progress(self._pct, note)
        except Exception:
            pass

    def clean_url(self, url):
        p = urlparse(url)
        if not p.query:
            return url
        q = [kv for kv in p.query.split("&") if kv and not TRACK_RE.match(kv)]
        return urlunparse(p._replace(query="&".join(q)))

    # ------------------------------------------------------------------ utilidades
    @staticmethod
    def _strip(host):
        host = host.lower()
        return host[4:] if host.startswith("www.") else host

    def same_site(self, host):
        return self._strip(host) == self.root_host

    def page_allowed(self, host):
        """Só navega no domínio inicial e nos domínios informados explicitamente."""
        return self._strip(host) in self.page_hosts

    def _ukey(self, url):
        p = urlparse(url)
        return f"{self._strip(p.netloc)}{p.path or '/'}?{p.query}"

    def rehost(self, scheme, host):
        for attr in ("start", "page_url"):
            pu = urlparse(getattr(self, attr))
            setattr(self, attr, urlunparse((scheme, host, pu.path, pu.params, pu.query, pu.fragment)))

    def local_path(self, url, page=False, force_ext=None):
        p = urlparse(url)
        path = unquote(p.path) or "/"
        if page:
            ext = posixpath.splitext(path)[1].lower()
            if path.endswith("/"):
                path += "index.html"
            elif ext in (".html", ".htm"):
                pass
            elif ext in SCRIPT_EXT:
                path = path[:-len(ext)] + ".html"
            else:
                path += "/index.html"
        else:
            if path.endswith("/"):
                path += "index"
            if force_ext and not path.lower().endswith(force_ext):
                path += force_ext
        if p.query:
            root, ext = posixpath.splitext(path)
            path = f"{root}_{hashlib.md5(p.query.encode()).hexdigest()[:8]}{ext}"
        if not self.same_site(p.netloc):
            path = f"/_external/{p.netloc.replace(':', '_')}{path}"
        parts = [safe_component(s) for s in path.split("/") if s not in ("", ".", "..")]
        if parts and parts[0].casefold() in {
            "_arquivo_web", "_arquivo_web_replay.js", "_servidor.py", "iniciar_site.bat", "iniciar_site.sh",
            "demonstracao_local.html", "leia-me.txt", "_relatorio.txt",
        }:
            parts[0] = "_capturado_" + parts[0]
        if len("/".join(parts)) > 220:
            parts = ["_caminhos", md5(path), parts[-1]]
        return "/".join(parts) or "index.html"

    @staticmethod
    def rel(frm, to):
        r = posixpath.relpath(to, posixpath.dirname(frm) or ".")
        return quote(r, safe="/._-~")

    def write(self, local, data):
        dest = os.path.join(self.out, *local.split("/"))
        try:
            with self._lock:
                previous = os.path.getsize(dest) if os.path.isfile(dest) else 0
                delta = len(data) - previous
                diagnostic = local in {"_relatorio.txt", "_arquivo_web/cobertura.json"} and len(data) <= 4 * 1024 ** 2
                if self.disk_bytes + delta > self.disk_limit and not diagnostic:
                    self.stop.set()
                    self.log("Limite de armazenamento do pacote atingido.")
                    return False
                self.disk_bytes += delta
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
            return True
        except OSError as e:
            with self._lock:
                self.disk_bytes -= delta if "delta" in locals() else 0
            self.log(f"  [erro ao gravar] {local}: {e}")
            return False

    # ------------------------------------------------------------------ rede
    @staticmethod
    def _wb(url, ts):
        return f"https://web.archive.org/web/{ts}id_/{url}"

    def _get(self, target, quiet, label):
        for attempt in range(3):
            if self.stop.is_set():
                return None
            try:
                options = {"url_filter": self.resource_filter} if self.resource_filter else {}
                r = self.session.get(target, timeout=30, **options)
                if r.status_code == 200:
                    self.stop.wait(self.delay)
                    return r
                if r.status_code in (429, 500, 502, 503, 504):
                    if r.status_code == 429:   # o site pediu calma: reduz a velocidade sozinho
                        self.delay = min(max(self.delay * 2, 0.4), 3.0)
                        ra = r.headers.get("Retry-After", "")
                        self.stop.wait(min(int(ra), 30) if ra.isdigit() else 2 * (attempt + 1))
                    else:
                        self.stop.wait(2 * (attempt + 1))
                    continue
                if not quiet:
                    self.log(f"  [{r.status_code}] {label}")
                return None
            except NetworkError:
                self.stop.wait(1.5)
        if not quiet:
            self.log(f"  [falhou] {label}")
        return None

    def fetch(self, url, quiet=False, allow_fb=True):
        if self.resource_filter and not self.resource_filter(url):
            return None
        if self.stop.is_set() or TRAP_RE.search(url):
            return None
        key = self._ukey(url)
        if self.wayback:
            r = self._get(self._wb(url, self.snapshot), quiet, url)
            if r is None and self.cdx_ts.get(key) and self.cdx_ts[key] != self.snapshot:
                r = self._get(self._wb(url, self.cdx_ts[key]), True, url)
            return r
        r = self._get(url, quiet, url)
        if r is not None and self.response_filter and not self.response_filter(r.headers.get("content-type", ""), r.url):
            return None
        if r is None and self.fallback and allow_fb and not self.stop.is_set():
            r = self._get(self._wb(url, self.cdx_ts.get(key, "20991231")), True, url)
            if r is not None:
                self.from_wayback += 1
                self.log(f"  (recuperado do Wayback) {url}")
        return r

    def probe(self):
        """Verifica se o site está no ar (testa http/https e com/sem www). Retorna ok | blocked | down."""
        p = urlparse(self.start)
        hosts = [p.netloc, p.netloc[4:] if p.netloc.lower().startswith("www.") else "www." + p.netloc]
        schemes = [p.scheme, "http" if p.scheme == "https" else "https"]
        self.log("Verificando se o site está no ar...")
        blocked = False
        for sch in schemes:
            for h in hosts:
                u = f"{sch}://{h}/"
                try:
                    r = self.session.get(u, timeout=20)
                except NetworkError:
                    continue
                if r.status_code == 200:
                    fp = urlparse(r.url)
                    sch2, h2 = (fp.scheme, fp.netloc) if fp.netloc and self.same_site(fp.netloc) else (sch, h)
                    self.rehost(sch2, h2)
                    self.shell_hash = md5(decode(r))
                    self.log(f"Site no ar: {sch2}://{h2}/")
                    return "ok"
                if r.status_code in (401, 403, 429):
                    blocked = True
        return "blocked" if blocked else "down"

    def resolve_snapshot(self):
        for target in dict.fromkeys([self.start, self.page_url]):
            try:
                r = self.session.get("https://archive.org/wayback/available",
                                 params={"url": target, "timestamp": self.snapshot or "20991231"}, timeout=40)
                snap = r.json().get("archived_snapshots", {}).get("closest")
                if snap and re.fullmatch(r"[0-9]{14}", snap.get("timestamp", "")):
                    self.snapshot = snap["timestamp"]
                    ts = self.snapshot
                    self.log(f"Usando cópia do Wayback de {ts[6:8]}/{ts[4:6]}/{ts[0:4]}")
                    return True
            except Exception as e:
                self.log(f"Erro consultando o Wayback: {e}")
                self.snapshot = self.snapshot or "20991231"
                return True
        self.log("Nenhuma cópia desse site foi encontrada no Wayback Machine.")
        return False

    # ------------------------------------------------------------------ assets
    def asset(self, url, hint=None, quiet=False, guess=False):
        url = urldefrag(url)[0]
        if self.resource_filter and not self.resource_filter(url):
            return None
        resumed = None
        with self._lock:
            if url in self.assets:
                return self.assets[url]
            local = self.local_path(url, False, hint)
            if local in self.written:
                self.assets[url] = local
                return local
            if self.resume and url not in self.pending_responses and posixpath.splitext(local)[1]:
                full = os.path.join(self.out, *local.split("/"))
                if os.path.isfile(full) and os.path.getsize(full) > 0:
                    self.assets[url] = local
                    self.written.add(local)
                    self.resumed_skipped += 1
                    resumed = local
            self.assets[url] = local  # marca antes para evitar loops (dentro do lock: evita 2 threads baixando o mesmo arquivo)
        if resumed:
            # Retomar uma captura antiga também precisa descobrir chunks que ela deixou de baixar.
            if self.bundles and resumed.lower().endswith((".js", ".mjs")):
                self.discover_script_dependencies(Path(self.out, resumed).read_text(encoding="utf-8", errors="replace"), url)
            return resumed
        r = self.pending_responses.pop(url, None)
        if r is not None:
            self.pending_bytes -= len(r.content)
        else:
            r = self.fetch(url, quiet=quiet or guess, allow_fb=not guess)
        if r is not None and "text/html" in r.headers.get("content-type", "").lower():
            ext = posixpath.splitext(urlparse(url).path)[1].lower()
            if ext in NON_HTML_EXT or (guess and ext not in (".html", ".htm")):
                r = None  # "soft 404": o servidor devolveu uma página HTML no lugar do arquivo
            elif guess and self.shell_hash and md5(decode(r)) == self.shell_hash:
                r = None
        if r is None:
            self.assets[url] = None
            if not guess:
                self.failed_urls.append(url)
            return None

        ctype = r.headers.get("content-type", "").lower()
        if not posixpath.splitext(local)[1]:
            for key, ext in CT_EXT:
                if key in ctype:
                    local += ext
                    break
        is_css = "text/css" in ctype or local.lower().endswith(".css")
        is_js = "javascript" in ctype or "ecmascript" in ctype or local.lower().endswith((".js", ".mjs"))
        text = None
        if is_css:
            text = decode(r)
            data = self.css(text, url, local).encode("utf-8")
        else:
            data = r.content
        if local.lower().endswith(".gltf"):
            try:
                model = json.loads(data)
                for ref in model.get("images", []) + model.get("buffers", []):
                    if isinstance(ref.get("uri"), str):
                        ref["uri"] = self.ref(ref["uri"], url, local)
                data = json.dumps(model).encode("utf-8")
            except (ValueError, TypeError, AttributeError):
                self.limitations.add("Modelo glTF inválido: " + url)
        if not self.write(local, data):
            self.assets[url] = None
            if not guess:
                self.failed_urls.append(url)
            return None
        self.written.add(local)
        self.assets[url] = local
        self.log(f"  + {local}")

        name = posixpath.basename(local).lower()
        if is_js:
            text = decode(r)
            if self.bundles:
                self.discover_script_dependencies(text, url)
            if self.opt_js:
                self.discover_in_js(text, url)
            if re.search(r"`https?://[^`\s]+/[^`\s]*\$\{", text):
                self.limitations.add("URLs geradas em JavaScript: somente respostas capturadas podem ser reproduzidas offline. " + url)
        if text is not None and (is_css or is_js):
            self.handle_sourcemap(text, url)
        if name.endswith(".webmanifest") or name in ("manifest.json",):
            self.process_manifest(decode(r), url)
        elif name == "browserconfig.xml":
            for s in re.findall(r'src="([^"]+)"', decode(r)):
                self.asset(urljoin(url, s), quiet=True)
        return local

    def process_manifest(self, text, url):
        try:
            data = json.loads(text)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        icons = data.get("icons") or []
        screenshots = data.get("screenshots") or []
        srcs = [item.get("src") for items in (icons, screenshots) if isinstance(items, list)
                for item in items if isinstance(item, dict)]
        for sc in data.get("shortcuts", []) or []:
            if isinstance(sc, dict) and isinstance(sc.get("icons"), list):
                srcs += [i.get("src") for i in sc["icons"] if isinstance(i, dict)]
        for s in srcs:
            if isinstance(s, str) and s:
                self.asset(urljoin(url, s), quiet=True)
        if data.get("start_url"):
            self.found_icon = True

    def ref(self, raw, base, from_local, hint=None):
        """Baixa o recurso apontado e devolve o caminho relativo local (ou a URL original)."""
        raw = (raw or "").strip()
        if not raw or raw.lower().startswith(SKIP_SCHEMES):
            return raw
        joined = urljoin(base, raw)
        if urlparse(joined).scheme not in ("http", "https"):
            return raw
        absu, frag = urldefrag(joined)
        local = self.asset(absu, hint)
        if not local:
            return joined
        return self.rel(from_local, local) + (f"#{frag}" if frag else "")

    def css(self, text, base, from_local):
        def repl_url(m):
            q, u = m.group(1), m.group(2)
            return f"url({q}{self.ref(u, base, from_local)}{q})"

        def repl_imp(m):
            q, u = m.group(1), m.group(2)
            return f"@import {q}{self.ref(u, base, from_local, '.css')}{q}"

        return CSS_URL.sub(repl_url, CSS_IMPORT.sub(repl_imp, text))

    def srcset(self, val, base, local):
        out = []
        for part in re.split(r",\s+", val.strip()):
            bits = part.strip().split()
            if bits:
                bits[0] = self.ref(bits[0], base, local)
                out.append(" ".join(bits))
        return ", ".join(out)

    # ------------------------------------------------------------------ cavando em JS / HTML / maps

    def discover_script_dependencies(self, text, script_url, document_url=None):
        """Enfileira imports e chunks declarados sem executar o JavaScript baixado."""
        document_url = document_url or self.script_documents.get(script_url)
        scan_key = (script_url, document_url)
        with self._lock:
            if scan_key in self.scanned_scripts:
                return
            self.scanned_scripts.add(scan_key)
        warnings = []
        for url in discover_dependencies(text, script_url, warnings=warnings, document_url=document_url):
            if self.stop.is_set():
                break
            if any(host in url for host in IGNORE_HOSTS) or TRAP_RE.search(url):
                continue
            if self.resource_filter and not self.resource_filter(url):
                continue
            with self._lock:
                if url in self.dependencies:
                    continue
                if len(self.dependencies) >= self.dependency_limit:
                    self.limitations.add("O limite de dependências JavaScript foi atingido.")
                    break
                self.dependencies.add(url)
                if document_url:
                    self.script_documents.setdefault(url, document_url)
                if self.assets.get(url) is None:
                    # Uma tentativa especulativa anterior não esgota a referência agora confirmada.
                    self.assets.pop(url, None)
                    self.extra.append(url)
                    self.dependency_queue.append(url)
        for warning in warnings:
            self.limitations.add(f"Dependência dinâmica não resolvida: {warning} ({script_url})")

    def fetch_declared_dependencies(self, max_downloads=64):
        """Consome um lote limitado de referências confirmadas antes da próxima página.

        A fila separada impede que imports/chunks aguardem todo o sitemap. O
        limite por lote mantém páginas progredindo mesmo em grafos grandes; o
        limite global de descoberta, o orçamento de disco e a parada continuam
        sendo aplicados. Não promove URLs especulativas de ``extra``.
        """
        attempted = 0
        while attempted < max_downloads and not self.stop.is_set():
            with self._lock:
                if not self.dependency_queue:
                    break
                url = self.dependency_queue.popleft()
                if url in self.assets:
                    # Já salvo, tentado ou em andamento no pool de extras.
                    continue
            attempted += 1
            try:
                self.asset(url, quiet=True)
            except Exception as exc:
                # Uma dependência inválida não impede salvar as demais páginas.
                with self._lock:
                    self.assets[url] = None
                    self.failed_urls.append(url)
                detail = str(exc).splitlines()
                self.log(f"  Erro em dependência declarada: {(detail[0] if detail else type(exc).__name__)[:160]}")
        return attempted


    def discover_in_js(self, text, js_url, depth=0):
        """Procura caminhos de arquivos, URLs do site e rotas dentro de JS/HTML e tenta baixar."""
        seen = set()
        for m in JS_STR.finditer(text):
            if self.stop.is_set() or self.guess_budget <= 0:
                break
            s = m.group(1)
            if s in seen or len(s) > 300:
                continue
            seen.add(s)
            if s.startswith("//") or s.lower().startswith("http"):
                cands = [urljoin(js_url, s)]
            elif s.startswith("/"):
                cands = [urljoin(js_url, s)]
            else:
                cands = [urljoin(js_url, s)]
            for c in dict.fromkeys(cands):
                c = urldefrag(c)[0]
                if urlparse(c).scheme not in ("http", "https") or any(h in c for h in IGNORE_HOSTS):
                    continue
                if c in self.dependencies:
                    continue  # A fila declarada preserva erros reais e recuperação pelo Wayback.
                if c in self.assets:
                    if self.assets[c]:
                        break
                    continue
                self.guess_budget -= 1
                if self.asset(c, quiet=True, guess=True):
                    break

    def handle_sourcemap(self, text, url):
        if not self.opt_maps:
            return
        m = SMAP.search(text[-3000:])
        if not m or m.group(1).startswith("data:"):
            return
        lp = self.asset(urljoin(url, m.group(1).strip()), quiet=True, guess=True)
        if lp:
            self.extract_sources(lp)

    def extract_sources(self, local_map):
        try:
            with open(os.path.join(self.out, *local_map.split("/")), encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        sources = data.get("sources") or []
        contents = data.get("sourcesContent") or []
        if not isinstance(sources, list) or not isinstance(contents, list):
            return
        base = "_sources/" + re.sub(r"\.map$", "", posixpath.basename(local_map))
        n = 0
        for i, s in enumerate(sources):
            if not isinstance(s, str) or i >= len(contents) or not isinstance(contents[i], str) or "node_modules" in s:
                continue
            clean = re.sub(r"\?.*$", "", re.sub(r"^[a-zA-Z\-]+:/+", "", s))
            parts = [safe_component(x) for x in clean.split("/") if x not in ("", ".", "..")]
            if not parts or parts[0] == "webpack":
                continue
            if self.write(f"{base}/{'/'.join(parts)}", contents[i].encode("utf-8")):
                n += 1
        if n:
            self.recovered_sources += n
            self.log(f"  ★ código-fonte original recuperado: {n} arquivos em {base}/")

    # ------------------------------------------------------------------ descoberta de páginas
    def get_text(self, url):
        r = self.fetch(url, quiet=True, allow_fb=False)
        if r is None:
            return None
        ctype = r.headers.get("content-type", "").lower()
        txt = decode(r)
        if "html" in ctype and self.shell_hash and md5(txt) == self.shell_hash:
            return None
        local = self.local_path(url, False)
        if self.write(local, r.content):
            self.written.add(local)
        return txt

    def discover_sitemaps(self, todo):
        self.log("Procurando robots.txt, sitemaps e feeds...")
        stack = []
        robots = self.get_text(urljoin(self.start, "/robots.txt"))
        if robots:
            stack += re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots)
        for p in ("/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml", "/wp-sitemap.xml", "/sitemap.txt"):
            stack.append(urljoin(self.start, p))
        seen = set()
        while stack and len(seen) < (1500 if self.unlimited else 80) and not self.stop.is_set():
            sm = stack.pop(0)
            if sm in seen or sm.endswith(".gz") or not self.same_site(urlparse(sm).netloc):
                continue
            seen.add(sm)
            txt = self.get_text(sm)
            if not txt:
                continue
            if sm.endswith(".txt"):
                locs = re.findall(r"https?://\S+", txt)
            else:
                locs = [unescape(x) for x in re.findall(r"<loc>\s*(.*?)\s*</loc>", txt, re.S | re.I)]
            if "<sitemapindex" in txt.lower():
                stack += locs
                continue
            self.log(f"  sitemap encontrado: {sm} ({len(locs)} URLs)")
            for u in locs:
                pu = urlparse(u)
                if not self.same_site(pu.netloc):
                    continue
                if is_page_ext(posixpath.splitext(unquote(pu.path))[1].lower()):
                    self.plan_page(u, 1, todo)
                else:
                    self.extra.append(u)
        for f in FEEDS:
            if self.stop.is_set():
                break
            txt = self.get_text(urljoin(self.start, f))
            if txt and re.search(r"<(rss|feed|rdf)", txt[:2000], re.I):
                links = re.findall(r"<link>\s*([^<\s]+)\s*</link>", txt) + re.findall(r'<link[^>]+href="([^"]+)"', txt)
                links += re.findall(r"<guid[^>]*>\s*(https?://[^<\s]+)\s*</guid>", txt)
                self.log(f"  feed encontrado: {f} ({len(links)} links)")
                for u in links:
                    if self.same_site(urlparse(u).netloc) and is_page_ext(posixpath.splitext(unquote(urlparse(u).path))[1].lower()):
                        self.plan_page(unescape(u), 1, todo)

    def discover_common_files(self):
        self.log("Procurando arquivos comuns (favicon, manifest, service worker...)")
        for p in COMMON_FILES:
            if self.stop.is_set():
                break
            self.asset(urljoin(self.start, p), quiet=True, guess=True)

    def discover_wordpress(self, todo):
        if "WordPress" not in self.techs or self.wayback:
            return
        self.log("WordPress detectado: listando todas as páginas/posts/mídias pela API pública...")
        base = urljoin(self.start, "/wp-json/wp/v2/")
        for kind in ("pages", "posts", "categories", "tags", "media"):
            page = 1
            while page <= 60 and not self.stop.is_set():
                r = self.fetch(f"{base}{kind}?per_page=100&page={page}", quiet=True, allow_fb=False)
                if r is None:
                    break
                try:
                    items = r.json()
                except Exception:
                    break
                if not isinstance(items, list) or not items:
                    break
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    if kind == "media":
                        if isinstance(it.get("source_url"), str):
                            self.extra.append(it["source_url"])
                        details = it.get("media_details")
                        sizes = details.get("sizes") if isinstance(details, dict) else None
                        for sz in sizes.values() if isinstance(sizes, dict) else ():
                            if isinstance(sz, dict) and isinstance(sz.get("source_url"), str):
                                self.extra.append(sz["source_url"])
                    elif isinstance(it.get("link"), str):
                        self.plan_page(it["link"], 1, todo)
                if len(items) < 100:
                    break
                page += 1


    def discover_cdx(self, todo):
        """Lista todas as URLs do domínio que o archive.org guardou."""
        self.log("Consultando o índice do Wayback (todas as URLs já arquivadas do domínio)...")
        total = 0
        for host in {self.root_host, "www." + self.root_host}:
            if self.stop.is_set():
                break
            try:
                r = self.session.get("https://web.archive.org/cdx/search/cdx", timeout=180, params={
                    "url": host + "/*", "output": "json", "fl": "original,mimetype,timestamp",
                    "filter": "statuscode:200", "collapse": "urlkey",
                    "limit": "300000" if self.unlimited else "30000"})
                rows = r.json()[1:]
            except Exception as e:
                self.log(f"  índice indisponível para {host}: {e}")
                continue
            for row in rows:
                if not isinstance(row, list) or len(row) != 3 or not all(isinstance(v, str) for v in row):
                    continue
                orig, mime, ts = row
                if not re.fullmatch(r"[0-9]{14}", ts):
                    continue
                pu = urlparse(orig)
                if not self.same_site(pu.netloc):
                    continue
                url = f"https://{pu.netloc.replace(':80', '')}{pu.path or '/'}" + (f"?{pu.query}" if pu.query else "")
                self.cdx_ts[self._ukey(url)] = ts
                if "html" in (mime or ""):
                    self.plan_page(url, 1, todo)
                elif (mime or "") != "warc/revisit":
                    self.extra.append(url)
                total += 1
        self.log(f"  {total} URLs encontradas no arquivo do Wayback.")

    # ------------------------------------------------------------------ páginas
    @staticmethod
    def _needs_render(html):
        """Página 'casca' (React/Vue/Angular) que só fica completa rodando o JavaScript?"""
        soup = BeautifulSoup(html, "html.parser")
        for t in soup(["script", "style", "noscript", "template"]):
            t.decompose()
        text = re.sub(r"\s+", " ", soup.get_text(" ")).strip()
        links = len(soup.find_all("a", href=True))
        if len(text) < 400 or links < 3:
            return True
        return bool(soup.select_one("#root, #app, #__next, #__nuxt, [ng-app], [data-reactroot]")) and len(text) < 2000

    def route_browser(self, route):
        request = route.request
        if self.resource_filter and (request.resource_type == "media" or not self.resource_filter(request.url)):
            return route.abort()
        if any(host in request.url for host in IGNORE_HOSTS):
            return route.abort()
        if request.method not in ("GET", "HEAD"):
            self.limitations.add("O aplicativo utiliza operações de servidor além de GET/HEAD: " + urlparse(request.url).netloc)
            return route.abort()
        if self.stop.is_set() or TRAP_RE.search(request.url):
            return route.abort()
        if request.resource_type == "document" and not self.page_allowed(urlparse(request.url).netloc):
            if len(self.external_pages) < 200:
                self.external_pages.add(request.url)
            return route.abort()
        try:
            response = self.session.get(request.url, timeout=12, follow=False, method=request.method)
        except NetworkError:
            self.failed_urls.append(request.url)
            if self.resource_filter:
                self.runtime_failures.add(request.url)
            return route.abort()
        if self.resource_filter:
            self.runtime_requests.add(request.url)
            if response.is_redirect:
                if not self.resource_filter(urljoin(request.url, response.headers.get("location", ""))):
                    self.runtime_failures.add(request.url)
                    return route.abort()
            elif self.response_filter and not self.response_filter(response.headers.get("content-type", ""), request.url):
                self.runtime_failures.add(request.url)
                return route.abort()
            if response.status_code >= 400:
                self.runtime_failures.add(request.url)
        excluded = {"content-encoding", "content-length", "transfer-encoding", "connection", "set-cookie"}
        headers = {key: value for key, value in response.headers.items() if key.lower() not in excluded}
        resource = request.resource_type
        if request.method == "GET" and resource != "document" and not any(h in request.url for h in IGNORE_HOSTS):
            if response.status_code == 200 and "text/html" not in response.headers.get("content-type", "").lower():
                self.captured.add(request.url)
                # Reutiliza a resposta exata, inclusive texturas geradas e URLs temporárias.
                if (request.url not in self.assets and request.url not in self.pending_responses
                        and self.pending_bytes + len(response.content) <= 64 * 1024 ** 2):
                    self.pending_responses[request.url] = response
                    self.pending_bytes += len(response.content)
            elif response.status_code >= 400:
                self.failed_urls.append(request.url)
        route.fulfill(status=response.status_code, headers=headers, body=response.content)

    def _render(self, url):
        target = self._wb(url, self.snapshot) if self.wayback else url
        # "load" em vez de "networkidle": sites com áudio/vídeo/streaming contínuo nunca deixam a rede
        # "parada", então esperar networkidle travava a página até estourar o tempo limite inteiro.
        try:
            self.pw_page.goto(target, wait_until="load", timeout=20000)
        except Exception:
            self.pw_page.goto(target, wait_until="domcontentloaded", timeout=20000)
        self.pw_page.wait_for_timeout(self.settle_ms)
        self.pw_page.evaluate(
            "async()=>{for(let y=0;y<Math.min(document.body.scrollHeight,7200);y+=600){window.scrollTo(0,y);"
            "await new Promise(r=>setTimeout(r,120));}window.scrollTo(0,0)}")
        try:
            self.pw_page.wait_for_load_state("networkidle", timeout=6000)
        except Exception:
            pass
        # Recursos lazy declarados pelo aplicativo podem ficar fora da área visível.
        for address in self.pw_page.locator("img[src], source[src], video[poster]").evaluate_all(
                "(nodes) => nodes.map(n => n.currentSrc || n.src || n.poster)"):
            if isinstance(address, str) and address.startswith(("https://", "http://")) and not any(h in address for h in IGNORE_HOSTS):
                self.captured.add(address)
        self.rendered += 1
        return self.pw_page.content()

    def get_html(self, url):
        """Retorna (html, url_final) ou None. Baixa o HTML normal (rápido) e só usa o navegador real
        quando a página parece vazia sem JavaScript (ou se você marcou 'forçar navegador real')."""
        cache = "_arquivo_web/paginas/" + md5(url) + ".json"
        cache_path = os.path.join(self.out, *cache.split("/"))
        if self.resume and not self.pw_page and os.path.isfile(cache_path):
            try:
                with open(cache_path, encoding="utf-8") as f:
                    data = json.load(f)
                if data["url"] == url and isinstance(data["html"], str):
                    self.resumed_skipped += 1
                    return data["html"], data["base"]
            except (OSError, ValueError, KeyError, TypeError):
                pass
        r = self.fetch(url)
        plain = None
        if r is not None:
            if not self.wayback and not self.page_allowed(urlparse(r.url).netloc):
                self.external_pages.add(r.url)
                self.limitations.add("Redirecionamento para página fora do escopo: " + r.url)
                return None
            text = decode(r)
            if "html" not in r.headers.get("content-type", "").lower() and not text.lstrip().startswith("<"):
                self.log(f"  (ignorado, não é HTML) {url}")
                return None
            final = r.url if (not self.wayback and self.page_allowed(urlparse(r.url).netloc)) else url
            plain = (text, final)
        if plain and self.document_filter and not self.document_filter(plain[0]):
            self.limitations.add("HTML de erro rejeitado: " + url)
            plain = None
        if self.pw_page is not None and ((plain is not None and (self.force_render or self._needs_render(plain[0])))
                                         or (plain is None and self.force_render)):
            try:
                rendered = self._render(url)
                # Aplicações com módulos montam a interface ao iniciar. Reexecutar sobre
                # o DOM já montado duplica controles e pode deixar a tela de carga presa.
                if self.document_filter and not self.document_filter(rendered):
                    self.limitations.add("DOM de erro rejeitado; HTML do servidor preservado quando válido: " + url)
                    self.log("  DOM com erro rejeitado: " + url)
                elif not (plain and self.prefer_server_html) and (plain is None or not re.search(r"""<script\b[^>]*type\s*=\s*["']module["']""", plain[0], re.I)):
                    plain = (rendered, self.pw_page.url)
            except Exception as exc:
                self.limitations.add(f"Renderização incompleta: {url}")
                self.log(f"  Navegador não renderizou esta página: {exc}")
        if plain and self.document_filter and not self.document_filter(plain[0]):
            return None
        if plain:
            self.write(cache, json.dumps({"url": url, "html": plain[0], "base": plain[1]}, ensure_ascii=False).encode())
        return plain

    def plan_page(self, url, depth, todo, preserve_fragment=False):
        """Registra uma página para download se couber nos limites. Retorna True se será baixada."""
        url = self.clean_url(url if preserve_fragment else urldefrag(url)[0])
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not self.page_allowed(parsed.netloc):
            return False
        key = (self.local_path(url, True), parsed.fragment if preserve_fragment else "")
        if key in self.planned:
            return True
        if TRAP_RE.search(url):   # logout, adicionar ao carrinho, filtros infinitos...
            self.skipped_traps += 1
            return False
        if depth > self.max_depth or len(self.planned) >= self.max_pages:
            self.limitations.add("O limite de páginas ou de profundidade deixou links fora da captura.")
            return False
        pu = urlparse(url)
        if pu.query:
            qk = self._strip(pu.netloc) + pu.path
            if self.query_count[qk] >= self.query_cap:
                self.limitations.add("O limite de variantes de uma URL foi atingido.")
                return False
            self.query_count[qk] += 1
        self.planned.add(key)
        todo.append((url, depth))
        return True

    def link_page_or_asset(self, tag, attr, base, local, depth, todo, allow_asset=True):
        href = (tag.get(attr) or "").strip()
        if not href or href.lower().startswith(SKIP_SCHEMES):
            return
        absu = urljoin(base, href)
        pu = urlparse(absu)
        if pu.scheme not in ("http", "https"):
            return
        if not self.page_allowed(pu.netloc):
            if is_page_ext(posixpath.splitext(unquote(pu.path))[1].lower()):
                if len(self.external_pages) < 200 and not any(host in absu for host in IGNORE_HOSTS):
                    self.external_pages.add(urldefrag(absu)[0])
            return
        ext = posixpath.splitext(unquote(pu.path))[1].lower()
        frag = f"#{pu.fragment}" if pu.fragment else ""
        if is_page_ext(ext):
            clean = self.clean_url(urldefrag(absu)[0])
            if self.plan_page(clean, depth + 1, todo):
                tag[attr] = self.rel(local, self.local_path(clean, True)) + frag
            else:
                tag[attr] = absu
        elif allow_asset:
            lp = self.asset(absu)
            tag[attr] = (self.rel(local, lp) + frag) if lp else absu

    def model_variants(self, script, base, catalogs):
        """Expande caminhos de modelos com uma única opção enumerada nos dados da página."""
        pattern = r"`((?:/|https?://)[^\s`${}]*?)\$\{[\w$.]+\.([\w$]+)\}([^\s`${}]*\.(?:obj|glb|gltf))`"
        for prefix, field, suffix in re.findall(pattern, script, re.I):
            for options in catalogs.get(field, ()):
                if self.stop.is_set():
                    return
                self.asset(urljoin(base, prefix + options + suffix), quiet=True)

    @staticmethod
    def model_catalogs(soup):
        catalogs = {}
        decoder = json.JSONDecoder()
        for tag in soup.find_all("script", src=False):
            text = (tag.string or "").strip()
            match = re.match(r"(?:\s*(?:const|var|let)\s+)?[\w.$]+\s*=\s*(?=\{)", text)
            if not match and tag.get("type") != "application/json":
                continue
            try:
                data, _ = decoder.raw_decode(text[match.end():] if match else text)
            except (ValueError, RecursionError):
                continue
            pending = [data]
            while pending:
                item = pending.pop()
                if not isinstance(item, dict):
                    continue
                for key, group in item.items():
                    if isinstance(group, dict):
                        pending.append(group)
                        if 0 < len(group) <= 100 and all(isinstance(v, dict) for v in group.values()):
                            catalogs.setdefault(key, set()).update(v for v in group if re.fullmatch(r"[\w-]{1,80}", v))
        return catalogs

    def localize_modules(self, soup, base, page):
        """Mantém a resolução dos módulos por documento, inclusive aliases e escopos de importmap."""
        modules = soup.select('script[type="module"]')
        if not modules:
            return
        catalogs = self.model_catalogs(soup)
        maps = soup.select('script[type="importmap"]')
        imports, scopes = {}, {}
        for tag in maps:
            try:
                spec = json.loads(tag.string or "{}")
                imports.update(spec.get("imports", {}))
                for scope, entries in spec.get("scopes", {}).items():
                    scopes.setdefault(urljoin(base, scope), {}).update(entries)
            except (AttributeError, TypeError, ValueError):
                self.limitations.add("Mapa de módulos inválido: " + base)
                return

        def address(value, parent):
            return urljoin(parent, value) if value.startswith(("/", "./", "../", "https://", "http://")) else value

        def resolve(name, parent):
            key = address(name, parent)
            for entries in [scopes[k] for k in sorted(scopes, key=len, reverse=True) if parent.startswith(k)] + [imports]:
                for raw in sorted(entries, key=len, reverse=True):
                    alias = address(raw, base)
                    if key == alias or (alias.endswith("/") and key.startswith(alias)):
                        target = entries[raw]
                        if not isinstance(target, str):
                            return None
                        return urljoin(base, target) + key[len(alias):]
            return key if key.startswith(("http://", "https://")) else None

        # Cada módulo guarda seus aliases no escopo da própria cópia local. Isso
        # preserva imports relativos, parâmetros e mapas diferentes entre páginas.
        pattern = re.compile(r"""(?:\bfrom\s*|\bimport\s*(?:\(\s*)?)(["'])([^"'\n]+)\1""")
        bindings, visited, pending = {}, set(), []
        for tag in modules:
            if tag.get("src"):
                url = urljoin(base, tag["src"])
                path = self.asset(url)
                if path:
                    pending.append((url, path, None))
            else:
                pending.append((base, page, tag.string or ""))
        while pending and not self.stop.is_set():
            parent, path, script = pending.pop()
            if script is None:
                if parent in visited:
                    continue
                visited.add(parent)
                try:
                    script = (Path(self.out) / path).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
            if catalogs and "${" in script:
                self.model_variants(script, parent, catalogs)
            local_url = "/" + quote(path, safe="/")
            for _, name in pattern.findall(script):
                source = resolve(name, parent)
                if not source:
                    if not name.startswith(("data:", "blob:")):
                        self.limitations.add(f"Importação sem resolução local: {name[:140]} em {parent}")
                    continue
                target = self.asset(source, quiet=True)
                if target:
                    bindings.setdefault(local_url, {})[address(name, local_url)] = "/" + quote(target, safe="/")
                    if source not in visited:
                        pending.append((source, target, None))
        if bindings or maps:
            # Conserva aliases que só serão escolhidos durante a execução.
            for entries in [imports, *scopes.values()]:
                for key, val in list(entries.items()):
                    if not isinstance(val, str):
                        continue
                    url = urljoin(base, val)
                    if val.endswith("/"):
                        directory = posixpath.dirname(self.local_path(url + "module.js"))
                        entries[key] = "/" + (quote(directory, safe="/") + "/" if directory else "")
                    else:
                        target = self.asset(url)
                        if target:
                            entries[key] = "/" + quote(target, safe="/")
            offline_scopes = {}
            for scope, entries in scopes.items():
                directory = scope.endswith("/")
                path = self.local_path(scope + "module.js" if directory else scope)
                offline_scopes["/" + quote(posixpath.dirname(path) + "/" if directory else path, safe="/")] = entries
            for scope, entries in bindings.items():
                offline_scopes.setdefault(scope, {}).update(entries)
            tag = soup.new_tag("script", type="importmap")
            tag.string = json.dumps({"imports": imports, "scopes": offline_scopes}).replace("<", "\\u003c")
            for old in maps:
                old.decompose()
            (soup.head or soup).insert(0, tag)

    def process_page(self, url, html, depth, todo, final=None):
        local = self.local_path(url, True)
        soup = BeautifulSoup(html, "html.parser")

        if not self.first_page_seen:
            self.first_page_seen = True
            for name, pat in TECH:
                if re.search(pat, html, re.I):
                    self.techs.add(name)

        base = final or url
        b = soup.find("base", href=True)
        if b:
            base = urljoin(base, b["href"])
        for b in soup.find_all("base"):
            b.decompose()
        for m in soup.find_all("meta"):
            he = (m.get("http-equiv") or "").lower()
            if m.get("charset") or he in ("content-type", "content-security-policy"):
                m.decompose()

        if self.bundles:
            for index, tag in enumerate(soup.find_all("script")):
                if tag.get("src"):
                    script_url = urljoin(base, tag["src"])
                    self.script_documents.setdefault(script_url, base)
                    cached = self.assets.get(script_url)
                    if cached and cached in self.written:
                        self.discover_script_dependencies(
                            Path(self.out, cached).read_text(encoding="utf-8", errors="replace"), script_url, base)
                elif (tag.get("type") or "").lower() in ("", "module", "text/javascript", "application/javascript"):
                    self.discover_script_dependencies(tag.string or "", base + f"#inline-{index}", base)

        self.localize_modules(soup, base, local)
        if self.opt_js:  # cava no HTML bruto: comentários, JSON-LD, onclick, strings...
            self.discover_in_js(html, base, depth)

        for tag in soup.find_all(True):
            name = tag.name

            if name == "link" and tag.get("href"):
                rel = " ".join(tag.get("rel", [])).lower()
                typ = (tag.get("type") or "").lower()
                if "alternate" in rel and any(k in typ for k in ("rss", "atom", "json", "xml")):
                    tag["href"] = self.ref(tag["href"], base, local)
                elif any(k in rel for k in ("alternate", "next", "prev", "amphtml")):
                    self.link_page_or_asset(tag, "href", base, local, depth, todo, allow_asset=False)
                elif any(k in rel for k in ("stylesheet", "icon", "manifest", "preload", "prefetch", "apple-touch",
                                            "mask-icon", "modulepreload", "image_src")):
                    if "icon" in rel:
                        self.found_icon = True
                    tag["href"] = self.ref(tag["href"], base, local, ".css" if "stylesheet" in rel else None)
                    tag.attrs.pop("integrity", None)
                    tag.attrs.pop("crossorigin", None)

            elif name == "a" and tag.get("href"):
                self.link_page_or_asset(tag, "href", base, local, depth, todo)

            elif name in ("iframe", "frame") and tag.get("src"):
                self.link_page_or_asset(tag, "src", base, local, depth, todo)

            elif name == "meta":
                key = (tag.get("property") or tag.get("name") or "").lower()
                he = (tag.get("http-equiv") or "").lower()
                if key in META_IMAGES and tag.get("content"):
                    tag["content"] = self.ref(tag["content"], base, local)
                elif he == "refresh" and tag.get("content"):
                    mm = re.search(r"url\s*=\s*['\"]?([^'\";]+)", tag["content"], re.I)
                    if mm:
                        fake = {"c": mm.group(1).strip()}
                        self.link_page_or_asset(fake, "c", base, local, depth, todo, allow_asset=False)
                        tag["content"] = re.sub(r"(url\s*=\s*)['\"]?[^'\";]+", lambda x: x.group(1) + fake["c"],
                                                tag["content"], flags=re.I)

            elif name == "style" and tag.string:
                tag.string = self.css(tag.string, base, local)

            elif name in ("image", "use"):
                for attr in ("href", "xlink:href"):
                    if tag.get(attr):
                        tag[attr] = self.ref(tag[attr], base, local)

            elif name in ("script", "img", "source", "video", "audio", "track", "embed", "input", "object"):
                for attr in SRC_ATTRS:
                    if tag.get(attr):
                        tag[attr] = self.ref(tag[attr], base, local)
                for attr in SRCSET_ATTRS:
                    if tag.get(attr):
                        tag[attr] = self.srcset(tag[attr], base, local)
                if name == "object" and tag.get("data"):
                    tag["data"] = self.ref(tag["data"], base, local)
                if name == "script":
                    tag.attrs.pop("integrity", None)
                    tag.attrs.pop("crossorigin", None)

            if name not in ("script",) and isinstance(tag.get("style"), str) and "url(" in tag["style"]:
                tag["style"] = self.css(tag["style"], base, local)

            # atributos data-* (lazy-load, backgrounds, sliders...) que apontam para arquivos
            for attr, val in list(tag.attrs.items()):
                if attr in HANDLED_ATTRS or not attr.startswith("data-") or not isinstance(val, str):
                    continue
                if "url(" in val:
                    tag[attr] = self.css(val, base, local)
                elif DATA_URL.match(val):
                    tag[attr] = self.ref(val, base, local)

        meta = soup.new_tag("meta", charset="utf-8")
        (soup.head.insert(0, meta) if soup.head else soup.insert(0, meta))
        if self.render_js or self.bundles or self.extra_urls:
            hook = soup.new_tag("script", src="/_arquivo_web_replay.js")
            hook["data-source"] = final or url
            (soup.head or soup).insert(0, hook)
        if self.write(local, soup.decode().encode("utf-8")):
            self.written.add(local)
            self.pages_done += 1
            self.observed[urldefrag(url)[0]] = local
            self.page_files[url] = local
            if final:
                self.observed[urldefrag(final)[0]] = local
                self.page_files[final] = local

    def fetch_captured(self):
        """Baixa tudo que o navegador viu (APIs, chunks JS, fontes, lazy-load)."""
        if self.wayback or not self.captured:
            return
        for url in sorted(self.captured):
            if self.stop.is_set():
                break
            local = self.asset(url, quiet=True)
            if local and local in self.written:
                self.observed[url] = local
        self.pending_responses.clear()
        self.pending_bytes = 0
        self.captured.clear()

    # ------------------------------------------------------------------ execução
    def run(self):
        os.makedirs(self.out, exist_ok=True)
        self.disk_bytes = sum(
            os.path.getsize(os.path.join(base, name)) for base, _, names in os.walk(self.out) for name in names
        )
        if self.stop.is_set():
            self.write_report()
            return False
        if self.priority_assets:
            self.log("Verificando %d candidatos de previa por GET sem autenticacao." % len(self.priority_assets))
            # Bounded concurrency, with cancellation honored before dispatching each batch.
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                for offset in range(0, len(self.priority_assets), 16):
                    if self.stop.is_set():
                        break
                    batch = self.priority_assets[offset:offset + 16]
                    for _ in pool.map(lambda url: self.asset(url, quiet=True), batch):
                        pass
        if self.maximo:
            self.log("Descoberta ampliada ativada para recursos públicos referenciados.")
        self.log(f"Começando pela página solicitada: {self.page_url}")

        if not self.wayback and not self.resume:
            state = self.probe()
            if state == "down":
                if self.auto_wayback:
                    self.log("⚠ O site não respondeu. Ativando automaticamente a recuperação pelo Wayback Machine...")
                    self.wayback = True
                    self.fallback = False
                    self.delay = max(self.delay, 0.5)
                    self.guess_budget = min(self.guess_budget, 1500)
                    self.mode_note = "automático (site fora do ar)"
                else:
                    self.log("⚠ O site não respondeu. Tentando mesmo assim...")
            elif state == "blocked":
                self.log("O site respondeu com restrição de acesso ou limite de requisições.")
        elif self.wayback:
            self.delay = max(self.delay, 0.5)
        self._prog("prep", 1, 5, "Site verificado")
        if self.wayback and not self.resolve_snapshot():
            self.write_report()
            if self.progress:
                self.progress(self._pct, "Nenhuma cópia encontrada no Wayback")
            return False

        pw = browser = extra_pool = None
        if self.render_js and not self.wayback:
            try:
                from playwright.sync_api import sync_playwright
                pw = sync_playwright().start()
                browser_env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "PLAYWRIGHT_BROWSERS_PATH")
                               if key in os.environ}
                browser = pw.chromium.launch(env=browser_env, proxy={"server": "http://127.0.0.1:9", "bypass": "<-loopback>"},
                                             args=["--disable-background-networking", "--enable-unsafe-swiftshader"])
                context = browser.new_context(user_agent=UA, service_workers="block", accept_downloads=False)
                context.route("**/*", self.route_browser)
                context.route_web_socket("**/*", lambda socket: socket.close())
                self.pw_page = context.new_page()
                def record_browser_error(error):
                    if len(self.browser_errors) < 100:
                        self.browser_errors.add(str(error).splitlines()[0][:300])
                self.pw_page.on("pageerror", record_browser_error)

                self.log("Chromium ativado para carregar JavaScript e recursos públicos das páginas.")
            except Exception as e:
                self.limitations.add("O Chromium não iniciou. Recursos carregados por JavaScript podem faltar.")
                self.log(f"Navegador real indisponível ({str(e).splitlines()[0][:90]}). Seguindo sem ele.")

        todo = deque()
        self.todo_ref = todo
        self.plan_page(self.page_url, 0, todo, preserve_fragment=True)
        for extra_url in self.extra_urls:
            self.plan_page(extra_url, 0, todo, preserve_fragment=True)
        if self.page_url != self.start:
            self.plan_page(self.start, 0, todo)
        first_done = False
        try:
            if self.opt_sitemap:
                self._prog("prep", 2, 5, "Procurando sitemaps e feeds...")
                self.discover_sitemaps(todo)
            if self.maximo and not self.wayback:
                self._prog("prep", 3, 5, "Procurando arquivos comuns...")
                self.discover_common_files()
            if self.wayback or (self.maximo and self.fallback):
                self._prog("prep", 4, 5, "Consultando o índice do Wayback...")
                self.discover_cdx(todo)
            self._prog("prep", 5, 5, "Começando as páginas")

            # Imports/chunks declarados recebem um lote antes de cada página.
            # Outros extras aguardam o fim da fila de páginas; não promovemos
            # toda a descoberta especulativa em detrimento das páginas pedidas.
            # Os extras são baixados em paralelo (várias conexões ao mesmo tempo) — é o que mais pesa em
            # velocidade, já que antes era um arquivo de cada vez, esperando a resposta pra só então pedir o próximo.
            EXTRA_WORKERS = 10
            extra_i = 0
            extras_announced = False
            extra_inflight = {}
            while not self.stop.is_set():
                # Não soma um download na thread principal aos dez workers ativos.
                if not extra_inflight and self.fetch_declared_dependencies():
                    finished = self.pages_done + self.pages_failed
                    self._prog("paginas", finished, finished + len(todo),
                               f"Recursos sob demanda · {len(self.written)} arquivos salvos")
                if self.stop.is_set():
                    break
                if todo:
                    url, depth = todo.popleft()
                    finished = self.pages_done + self.pages_failed
                    self.log(f"[página {finished + 1} | fila {len(todo)}] {url}")
                    res = self.get_html(url)
                    if res is None:
                        self.failed_urls.append(url)
                        self.pages_failed += 1
                    else:
                        self.process_page(url, res[0], depth, todo, res[1])
                        self.fetch_captured()
                        if not first_done:
                            first_done = True
                            if self.maximo and not self.wayback:
                                self.discover_wordpress(todo)
                    finished = self.pages_done + self.pages_failed
                    self._prog("paginas", finished, finished + len(todo),
                               f"Páginas {finished} de {finished + len(todo)} · {len(self.written)} arquivos baixados")
                elif extra_i < len(self.extra) or extra_inflight:
                    if not extras_announced:
                        extras_announced = True
                        extra_pool = concurrent.futures.ThreadPoolExecutor(max_workers=EXTRA_WORKERS)
                        self.log(f"Baixando {len(self.extra)} arquivos extras (sitemap / API / arquivo do "
                                 f"Wayback) com {EXTRA_WORKERS} conexões em paralelo...")
                    while extra_i < len(self.extra) and len(extra_inflight) < EXTRA_WORKERS and not self.stop.is_set():
                        fut = extra_pool.submit(self.asset, self.extra[extra_i], None, True)
                        extra_inflight[fut] = extra_i
                        extra_i += 1
                    if extra_inflight:
                        done, _ = concurrent.futures.wait(list(extra_inflight.keys()),
                                                           return_when=concurrent.futures.FIRST_COMPLETED,
                                                           timeout=30)
                        for fut in done:
                            extra_inflight.pop(fut, None)
                            error = fut.exception()
                            if error:
                                self.log(f"  Erro em recurso adicional: {str(error).splitlines()[0][:160]}")
                    done_count = extra_i - len(extra_inflight)
                    self._prog("extras", done_count, len(self.extra),
                               f"Arquivos extras {done_count} de {len(self.extra)} (em paralelo)")
                else:
                    break

            if not self.found_icon and not self.stop.is_set():
                self.asset(urljoin(self.start, "/favicon.ico"), quiet=True, guess=True)

            if "index.html" not in self.written:
                start_local = self.local_path(self.page_url, True)
                if start_local != "index.html" and start_local in self.written:
                    self.write("index.html",
                           f'<meta charset="utf-8"><meta http-equiv="refresh" content="0; url={quote(start_local, safe="/._-~")}">'.encode())
        finally:
            if extra_pool:
                extra_pool.shutdown(wait=True, cancel_futures=True)
            if browser:
                browser.close()
            if pw:
                pw.stop()
            if self.resume and self.resumed_skipped:
                self.log(f"↻ Modo continuar: {self.resumed_skipped} arquivo(s) já existiam na pasta e não foram baixados de novo.")
            self.write_report()
            if self.stop.is_set():
                if self.progress:
                    self.progress(self._pct, "■ Interrompido (o que já baixou está na pasta)")
            else:
                self._prog("fim", 1, 1, "Captura finalizada")
        return self.pages_done > 0 or self.stop.is_set()


    def write_report(self):
        def saved(url):
            path = self.assets.get(url) or self.observed.get(url)
            return bool(path and path in self.written and (Path(self.out) / path).is_file())

        missing_dependencies = sorted(url for url in self.dependencies if not saved(url))
        if missing_dependencies:
            self.limitations.add(f"Dependências JavaScript declaradas ausentes: {len(missing_dependencies)}.")
        related_pages = sorted(url for url in self.external_pages
                               if self._strip(urlparse(url).netloc).endswith("." + self.root_host))
        if related_pages:
            self.limitations.add("Há links para aplicativos em subdomínios fora do escopo. "
                                 "Use Outros endereços do aplicativo para incluí-los.")
        counts = Counter()
        for f in self.written:
            ext = posixpath.splitext(f)[1].lower()
            for name, exts in GROUPS:
                if ext in exts:
                    counts[name] += 1
                    break
            else:
                counts["Outros"] += 1
        self.failed_urls = [url for url in dict.fromkeys([*self.failed_urls, *sorted(self.runtime_failures)]) if not saved(url)]
        mode = "Wayback Machine " + (self.mode_note or "") + f" (cópia {self.snapshot})" if self.wayback else "site online"
        lines = ["RELATÓRIO DO DOWNLOAD", "=" * 40, f"Endereço solicitado: {self.page_url}", f"Origem: {self.start}", f"Modo: {mode}",
                 f"Páginas HTML baixadas: {self.pages_done}"]
        if self.limitations or self.failed_urls or self.stop.is_set():
            lines.append("Resultado: captura parcial.")
            lines.extend(sorted(self.limitations))
        else:
            lines.append("Resultado: recursos descobertos salvos; funcionamento integral não certificado.")
        if self.extra_urls:
            lines += ["Endereços adicionais incluídos no escopo:", *["  " + url for url in self.extra_urls]]
        if self.dependencies:
            lines.append(f"Dependências JavaScript declaradas: {len(self.dependencies)}; "
                         f"salvas: {len(self.dependencies) - len(missing_dependencies)}; "
                         f"ausentes: {len(missing_dependencies)}.")
        if missing_dependencies:
            lines += ["Arquivos declarados que ainda faltam:", *["  " + url for url in missing_dependencies[:100]]]
        if related_pages:
            lines += ["Aplicativos relacionados fora do escopo:", *["  " + url for url in related_pages[:40]]]
        if self.pages_failed:
            lines.append(f"Páginas que falharam: {self.pages_failed}")
        if self.skipped_traps:
            lines.append(f"Links de ação/filtro ignorados (sair, carrinho, ordenar...): {self.skipped_traps}")
        if self.rendered:
            lines.append(f"Páginas renderizadas no navegador real (SPA/JS): {self.rendered}")
        if self.browser_errors:
            lines += [f"Erros de JavaScript observados no navegador ({len(self.browser_errors)}):",
                      *["  " + error for error in sorted(self.browser_errors)]]
        if self.from_wayback:
            lines.append(f"Arquivos/páginas que não existiam mais no site e vieram do Wayback: {self.from_wayback}")
        lines += ["", "Arquivos por tipo:"]
        for name, n in counts.most_common():
            lines.append(f"  {name}: {n}")
        if self.recovered_sources:
            lines.append(f"  Código-fonte original recuperado (source maps): {self.recovered_sources}  → pasta _sources/")
        lines += ["", "Tecnologias detectadas no front-end: " + (", ".join(sorted(self.techs)) or "nenhuma identificada")]
        lines += ["", "ATENÇÃO: o código do servidor (PHP, Python, Node, banco de dados, painel admin) NÃO é",
                  "entregue ao navegador e não pode ser baixado. Para recuperá-lo você precisa de backup,",
                  "FTP/SSH, painel da hospedagem ou do repositório (GitHub etc.).",
                  "Esta captura não autentica contas, não remove controles de acesso e não recria APIs.",
                  "Arquivos sob demanda só podem ser salvos quando sua URL é observada ou deduzida de declarações públicas.",
                  "Diagnóstico detalhado: _arquivo_web/cobertura.json.", ""]
        if self.failed_urls:
            lines.append(f"Falhas ({len(self.failed_urls)}):")
            lines += [f"  {u}" for u in self.failed_urls[:400]]
        self.write("_relatorio.txt", "\n".join(lines).encode("utf-8"))
        coverage = {
            "schema_version": 1,
            "source": self.page_url,
            "extra_urls": self.extra_urls,
            "page_hosts": sorted(self.page_hosts),
            "pages_saved": self.pages_done,
            "files_saved": len(self.written),
            "stopped": self.stop.is_set(),
            "functionality_verified": False,
            "declared_dependency_count": len(self.dependencies),
            "missing_dependency_count": len(missing_dependencies),
            "declared_dependencies": sorted(self.dependencies),
            "missing_dependencies": missing_dependencies,
            "external_pages_not_followed": sorted(self.external_pages),
            "browser_errors": sorted(self.browser_errors),
            "failed_urls": self.failed_urls,
            "limitations": sorted(self.limitations),
        }
        diagnostic = json.dumps(coverage, ensure_ascii=False, indent=2).encode("utf-8")
        if len(diagnostic) > 4 * 1024 ** 2:
            coverage["details_truncated"] = True
            for key, value in list(coverage.items()):
                if isinstance(value, list):
                    coverage[key] = value[:200]
            diagnostic = json.dumps(coverage, ensure_ascii=False, indent=2).encode("utf-8")
        self.write("_arquivo_web/cobertura.json", diagnostic)

        status = "Parcial" if self.stop.is_set() or self.limitations or self.failed_urls else "Concluído"
        nfiles = len(self.written)
        self.log(f"\n{status}! {self.pages_done} páginas, {nfiles} arquivos, {len(self.failed_urls)} falhas.")
        if self.techs:
            self.log("Tecnologias detectadas: " + ", ".join(sorted(self.techs)))
        if self.recovered_sources:
            self.log(f"Código-fonte original recuperado: {self.recovered_sources} arquivos (pasta _sources).")


