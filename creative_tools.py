"""Prioritized public UI capture for all 17 CreativeStar tools.

No audio downloads, account API requests, credential forwarding or export operations.
The Sound Effects catalog may be saved as HTML/JS, but its download policy remains
with the official site. This is a supplement, not a replacement for a valid account.
"""
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = "https://creativestar.store"
# The first entries are the highest priority. The 17 official tool landing
# pages are represented exactly once; additional public supporting pages follow.
TOOL_PAGES = {
    "render_studio": ROOT + "/en/tools/minecraft-render-studio",
    "photostar": ROOT + "/en/tools/photostar",
    "sound_effects": ROOT + "/en/tools/sound-effects",
    "youtube_preview": ROOT + "/en/tools/youtube-thumbnail-preview",
    "thumbnail_tester": ROOT + "/en/tools/youtube-thumbnail-tester",
    "mobs": ROOT + "/en/tools/minecraft-mobs",
    "icons": ROOT + "/en/tools/minecraft-icons",
    "armor_trims": ROOT + "/en/tools/minecraft-armor-trim-generator",
    "skin_renders": ROOT + "/en/tools/skins",
    "avatars": ROOT + "/en/tools/minecraft-avatar-maker",
    "chibi": ROOT + "/en/tools/minecraft-chibi",
    "totems": ROOT + "/en/tools/minecraft-totem-generator",
    "nametags": ROOT + "/en/tools/minecraft-nametag-generator",
    "youtube_downloader": ROOT + "/en/tools/youtube-thumbnail-downloader",
    "comments": ROOT + "/en/tools/comment-generator",
    "instagram_tags": ROOT + "/en/tools/instagram-tag-generator",
    "instagram_location": ROOT + "/en/tools/instagram-location-generator",
}
RENDER_POSES = ROOT + "/en/tools/minecraft-render-studio/poses"
PHOTO_EDITOR = "https://editor.creativestar.store/en/tools/thumbnail-editor"
TARGETS = (
    TOOL_PAGES["render_studio"],
    RENDER_POSES,
    TOOL_PAGES["photostar"],
    PHOTO_EDITOR,
    *(url for key, url in TOOL_PAGES.items() if key not in {"render_studio", "photostar"}),
    ROOT + "/en/tools",
    ROOT + "/es/herramientas",
    ROOT + "/es/herramientas/efectos-de-sonido",
    ROOT + "/es/herramientas/vista-previa-miniatura-youtube",
    ROOT + "/es/herramientas/probar-miniaturas-youtube",
)
START = ROOT + "/en"
PHOTO_WASM = "https://editor.creativestar.store/photocraft/photocraft-web-96078dfceb636567_bg.wasm"
PHOTO_FRAME = "https://editor.creativestar.store/photocraft/index.html"
PUBLIC_APIS = ("https://api.creativestar.store/v1/status",
               "https://api.creativestar.store/v1/templates/niches",
               "https://api.creativestar.store/v1/templates")
# The versioned asset must be discovered from the public editor or from the restored manifest.
WASM_URL = re.compile(r"^https://editor\.creativestar\.store/photocraft/photocraft-web(?:-[a-f0-9]+)?_bg\.wasm(?:\?[^#]+)?$")
PUBLIC_SUPPORT = (PHOTO_FRAME, ROOT + "/en/tools/photostar/templates",
                  ROOT + "/es/herramientas/photostar/plantillas",
                  "https://app.creativestar.store/")
HOSTS = {"creativestar.store", "assets.creativestar.store", "editor.creativestar.store",
         "app.creativestar.store", "api.creativestar.store", "fonts.googleapis.com", "fonts.gstatic.com"}
STATIC = re.compile(r"\.(?:js|mjs|css|woff2?|ttf|otf|png|jpe?g|webp|avif|gif|svg|ico|cur|wasm|glb|gltf|ktx2|bin)$", re.I)
RESTRICTED = re.compile(r"(?:^|/)(?:api|auth|login|logout|account|payment|checkout|download|downloads|exports?|private)(?:/|$)", re.I)


def allowed(url):
    try:
        p = urlsplit(url)
        path = unquote(p.path)
        if (p.scheme != "https" or p.hostname not in HOSTS or p.port not in (None, 443)
                or p.username is not None or p.password is not None or p.fragment
                or "\\" in path or "%" in path or any(ord(c) < 32 for c in path)
                or any(x in {".", ".."} for x in path.split("/"))
                or re.search(r"%(?!5[bBdD])", p.path)):
            return False
        if p.hostname == "api.creativestar.store":
            return url in PUBLIC_APIS
        if p.hostname == "fonts.googleapis.com":
            return p.path in {"/css", "/css2"} and len(p.query) <= 800 and bool(
                re.fullmatch(r"[A-Za-z0-9+%:;,.&=_-]+", p.query))
        if p.hostname == "fonts.gstatic.com":
            return path.startswith("/s/") and not p.query and bool(re.search(r"\.(?:woff2?|ttf)$", path, re.I))
        if not p.query and url.rstrip("/") in {u.rstrip("/") for u in (START, *TARGETS, *PUBLIC_SUPPORT)}:
            return True
        if RESTRICTED.search(path):
            return False
        if p.query and not re.fullmatch(r"(?:v|ver|dpl|version|t|hash)=[a-zA-Z0-9._-]{1,128}", p.query):
            return False
        if path.lower().endswith((".glb", ".gltf", ".ktx2", ".bin")):
            # Static assets in public application namespaces only, not arbitrary project files.
            return path.startswith(("/_next/static/", "/photocraft/", "/photostar/"))
        return bool(STATIC.search(path))
    except (ValueError, TypeError):
        return False


def allowed_response(content_type, url=None):
    value = (content_type or "").split(";", 1)[0].strip().lower()
    if url in PUBLIC_APIS:
        return value == "application/json"
    return (value.startswith(("image/", "font/")) or value in {
        "text/html", "text/css", "text/javascript", "application/javascript",
        "application/ecmascript", "text/ecmascript", "application/wasm",
        "application/font-woff", "application/x-font-ttf", "application/x-font-opentype",
        "application/vnd.ms-fontobject", "application/octet-stream",
        "model/gltf-binary", "model/gltf+json", "image/ktx2"
    })


def valid_document(html):
    """Reject actual framework error shells, not strings embedded inside scripts."""
    from bs4 import BeautifulSoup
    if not html:
        return False
    soup = BeautifulSoup(html, "html.parser")
    if soup.html and soup.html.get("id") == "__next_error__":
        return False
    if not soup.body:
        return False
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    text = soup.body.get_text(" ", strip=True)
    if re.search(r"^(Application error:|Internal Server Error|Bad Gateway|404\s+This page could not be found)", text, re.I):
        return False
    return bool(soup.title or soup.find(["main", "h1", "canvas"]) or len(text) > 100)


def wasm_inventory(folder, observed):
    results = {}
    root = Path(folder).resolve()
    for url, path in observed.items():
        if not isinstance(url, str) or not WASM_URL.fullmatch(url) or not isinstance(path, str):
            continue
        try:
            candidate = (root / path).resolve()
            if not candidate.is_relative_to(root) or not candidate.is_file():
                continue
            with candidate.open("rb") as stream:
                if stream.read(4) == b"\x00asm":
                    results[url] = {"file": path, "bytes": candidate.stat().st_size}
        except (OSError, ValueError):
            continue
    return results
