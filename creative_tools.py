"""Prioritized public UI capture for all 17 CreativeStar tools.

No audio downloads, account API requests, credential forwarding or export operations.
The Sound Effects catalog may be saved as HTML/JS, but its download policy remains
with the official site. This is a supplement, not a replacement for a valid account.
"""
import re
from urllib.parse import urlsplit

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
