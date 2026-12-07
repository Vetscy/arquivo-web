"""Bounded public UI capture for missing CreativeStar tools.

No audio downloads, account API requests, credential forwarding or export operations.
The Sound Effects catalog may be saved as HTML/JS, but its download policy remains
with the official site. This is a supplement, not a replacement for a valid account.
"""
import re
from urllib.parse import urlsplit

ROOT = "https://creativestar.store"
TARGETS = (
    ROOT + "/en/tools/sound-effects",
    ROOT + "/en/tools/youtube-thumbnail-preview",
    ROOT + "/en/tools/youtube-thumbnail-tester",
    ROOT + "/es/herramientas/efectos-de-sonido",
    ROOT + "/es/herramientas/vista-previa-miniatura-youtube",
    ROOT + "/es/herramientas/probar-miniaturas-youtube",
    ROOT + "/en/tools",
    ROOT + "/es/herramientas",
    "https://editor.creativestar.store/en/tools/thumbnail-editor",
)
START = ROOT + "/en"
PHOTO_WASM = "https://editor.creativestar.store/photocraft/photocraft-web_bg.wasm"
HOSTS = {"creativestar.store", "assets.creativestar.store", "editor.creativestar.store",
         "app.creativestar.store"}
STATIC = re.compile(r"\.(?:js|mjs|css|woff2?|ttf|otf|png|jpe?g|webp|avif|gif|svg|ico|cur|wasm)$", re.I)
RESTRICTED = re.compile(r"(?:^|/)(?:api|auth|login|logout|account|payment|checkout|download|downloads|exports?|private)(?:/|$)", re.I)


def allowed(url):
    try:
        p = urlsplit(url)
        if (p.scheme != "https" or p.hostname not in HOSTS or p.port not in (None, 443)
                or p.username is not None or p.password is not None or "%" in p.path
                or "\\" in p.path or any(x in {".", ".."} for x in p.path.split("/"))):
            return False
        # Exact public pages only; no arbitrary query variants or API scraping.
        if not p.query and not p.fragment and url.rstrip("/") in {u.rstrip("/") for u in (START, *TARGETS)}:
            return True
        if RESTRICTED.search(p.path):
            return False
        if p.query and not re.fullmatch(r"(?:v|ver|dpl|version|t|hash)=[a-zA-Z0-9._-]{1,128}", p.query):
            return False
        return bool(STATIC.search(p.path))
    except (ValueError, TypeError):
        return False


def allowed_response(content_type):
    value = (content_type or "").split(";", 1)[0].strip().lower()
    return (value.startswith(("image/", "font/")) or value in {
        "text/html", "text/css", "text/javascript", "application/javascript",
        "application/ecmascript", "text/ecmascript", "application/wasm",
        "application/font-woff", "application/x-font-ttf", "application/x-font-opentype",
        "application/vnd.ms-fontobject", "application/octet-stream"
    })
