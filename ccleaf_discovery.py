"""Read-only ccLeaf discovery through a genuine login; no authenticated response is archived."""
import os
import re
import time
from urllib.parse import urlsplit

from network import PublicHTTP, NetworkError, public_url

APP = "app.ccleaf.com"
API = "api.ccleaf.com"
CATALOG = "https://app.ccleaf.com/animations?tab=all"
LOGIN = "https://app.ccleaf.com/login"
TRUSTED = {APP, API}
STATIC = {"ccleaf.com", APP, "cdn.ccleaf.com", "assets.ccleaf.com", "storage.googleapis.com"}
MEDIA = re.compile(r"\.(?:mp4|webm|mov|gif|png|jpe?g|webp|svg|avif|mp3|wav|ogg|m4a)$", re.I)
EDITOR = re.compile(r"/animations/[0-9]+(?:/[a-z0-9-]+)?/?$", re.I)
SENSITIVE = re.compile(r"(?:auth|login|account|profile|avatar|private|token|password|subscription|checkout|payment|export|render|user)[/_-]", re.I)
AUTH_PATH = re.compile(r"(?:^|/)(?:auth|authentication|login|log-in|signin|sign-in|token|session|sessions)(?:/|$)", re.I)
HEADERS = {"accept", "accept-language", "content-type", "origin", "referer", "user-agent",
           "authorization", "cookie", "x-csrf-token", "x-xsrf-token", "x-requested-with",
           "access-control-request-method", "access-control-request-headers"}
PRIVATE_HEADERS = {"authorization", "cookie", "x-csrf-token", "x-xsrf-token"}


def editor_url(value):
    try:
        p = public_url(value)
        if p.scheme == "https" and p.hostname == APP and not p.query and not p.fragment and EDITOR.fullmatch(p.path):
            return "https://" + APP + p.path.rstrip("/")
    except (NetworkError, ValueError, TypeError):
        pass
    return None


def preview_url(value):
    try:
        p = public_url(value)
        if (p.scheme != "https" or p.hostname not in STATIC or p.query or p.fragment
                or not MEDIA.search(p.path) or SENSITIVE.search(p.path) or "%" in p.path
                or "@" in p.path):
            return None
        if p.hostname == "storage.googleapis.com" and not p.path.startswith("/ccleaf_assets_bucket/"):
            return None
        return value
    except (NetworkError, ValueError, TypeError):
        return None


def request_allowed(url, method, resource, signing_in):
    try:
        p = public_url(url)
        if p.scheme != "https" or p.hostname not in TRUSTED | STATIC:
            return False
        if p.hostname == "storage.googleapis.com" and not p.path.startswith("/ccleaf_assets_bucket/"):
            return False
        if resource == "document" and p.hostname != APP:
            return False
        if method in {"GET", "HEAD", "OPTIONS"}:
            # No operations that change account state, even if exposed as GET.
            return not re.search(r"/(?:logout|signout|checkout|subscribe|purchase|export|render|delete|trial)(?:/|$)", p.path, re.I)
        return bool(signing_in and method == "POST" and p.hostname in TRUSTED and AUTH_PATH.search(p.path))
    except (NetworkError, ValueError, TypeError):
        return False


def collect(stop, log, seconds=540):
    """Return only sanitized visible routes and unsigned media candidates.
    No cookies, DOM, request bodies, account data or authenticated payloads leave the browser.
    """
    email = os.environ.pop("CAPTURE_EMAIL", "")
    password = os.environ.pop("CAPTURE_PASSWORD", "")
    result = {"authenticated": False, "catalog_complete": False, "editors": [],
              "editors_inspected": 0, "preview_candidates": [], "limitations": []}
    if not email or not password:
        result["limitations"].append("Secrets CAPTURE_EMAIL/CAPTURE_PASSWORD ausentes.")
        return result
    deadline = time.monotonic() + max(1, seconds)
    links, media = set(), set()
    signing_in = True
    pw = browser = None
    http = PublicHTTP(stop)

    def active():
        return not stop.is_set() and time.monotonic() < deadline

    def route_request(route):
        request = route.request
        try:
            if not active() or not request_allowed(request.url, request.method, request.resource_type, signing_in):
                return route.abort()
            p = urlsplit(request.url)
            headers = {k: v for k, v in request.all_headers().items() if k.lower() in HEADERS}
            if p.hostname not in TRUSTED:
                headers = {k: v for k, v in headers.items() if k.lower() not in PRIVATE_HEADERS | {"referer", "origin"}}
            response = http.get(request.url, timeout=12, follow=False, method=request.method,
                                request_headers=headers, body=request.post_data_buffer if request.method == "POST" else None)
            excluded = {"content-encoding", "content-length", "transfer-encoding", "connection", "set-cookie"}
            reply = {k: v for k, v in response.headers.items() if k.lower() not in excluded}
            if p.hostname in TRUSTED:
                cookies = response.raw.headers.getlist("Set-Cookie")
                if cookies:
                    reply["set-cookie"] = "\n".join(cookies)
            route.fulfill(status=response.status_code, headers=reply, body=response.content)
        except Exception:
            try:
                route.abort()
            except Exception:
                pass

    def goto(url):
        page.goto(url, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(1500)

    def visible_form():
        return page.locator('input[type="password"]:visible').count() > 0

    def snapshot(catalog=False):
        # Only use rendered links/media; never copy text, form values or authenticated JSON.
        data = page.evaluate("""() => {
          const visible = el => !!(el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden');
          return {
            links: Array.from(document.querySelectorAll('a[href]')).filter(visible).map(el=>el.href),
            media: Array.from(document.querySelectorAll('video, video source, img, audio, audio source'))
              .filter(el=>visible(el) || (el.parentElement && visible(el.parentElement)))
              .flatMap(el=>[el.currentSrc, el.src, el.poster].filter(Boolean))
          };
        }""")
        if catalog:
            for value in data["links"]:
                url = editor_url(value)
                if url and len(links) < 5000:
                    links.add(url)
        for value in data["media"]:
            url = preview_url(value)
            if url and len(media) < 12000:
                media.add(url)

    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        browser_env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "PLAYWRIGHT_BROWSERS_PATH") if k in os.environ}
        browser = pw.chromium.launch(env=browser_env,
            proxy={"server": "http://127.0.0.1:9", "bypass": "<-loopback>"},
            args=["--disable-background-networking"])
        context = browser.new_context(service_workers="block", accept_downloads=False)
        context.route("**/*", route_request)
        context.route_web_socket("**/*", lambda socket: socket.close())
        page = context.new_page()
        goto(LOGIN)
        if urlsplit(page.url).hostname != APP:
            raise RuntimeError("login origin")
        email_field = page.locator('input[type="email"]:visible, input[name="email"]:visible, input[autocomplete="username"]:visible').first
        password_field = page.locator('input[type="password"]:visible').first
        email_field.wait_for(state="visible", timeout=15000)
        password_field.wait_for(state="visible", timeout=15000)
        email_field.fill(email)
        password_field.fill(password)
        submit = page.get_by_role("button", name=re.compile(r"^(?:log\s*in|sign\s*in|entrar|acessar|login|continue|continuar)$", re.I))
        if submit.count() and submit.first.is_visible():
            submit.first.click(timeout=10000)
        else:
            password_field.press("Enter", timeout=10000)
        # Require a real transition away from the login form; never bypass MFA/CAPTCHA.
        until = min(deadline, time.monotonic() + 30)
        while active() and time.monotonic() < until:
            page.wait_for_timeout(1000)
            if urlsplit(page.url).hostname == APP and not visible_form() and not re.search(r"/(?:login|sign-in|signin|auth)(?:/|$)", urlsplit(page.url).path, re.I):
                break
        else:
            raise RuntimeError("login not confirmed")
        signing_in = False
        goto(CATALOG)
        until = min(deadline, time.monotonic() + 20)
        while active() and time.monotonic() < until:
            if visible_form() or urlsplit(page.url).hostname != APP:
                raise RuntimeError("catalog login redirect")
            snapshot(catalog=True)
            if links:
                break
            page.wait_for_timeout(750)
        if urlsplit(page.url).path.rstrip("/") != "/animations" or visible_form():
            raise RuntimeError("catalog unavailable")
        if not links:
            result["limitations"].append("Catalogo sem links de animacao observaveis; login nao confirmado.")
            return result
        result["authenticated"] = True
        log("ccLeaf: login confirmado pelo catalogo com links visiveis.")
        unchanged = 0
        for _ in range(100):
            if not active():
                break
            before = (len(links), len(media))
            snapshot(catalog=True)
            # Scroll the document and nested scrollable lists to trigger lazy loading.
            page.evaluate("""() => {
              window.scrollBy(0, Math.max(500, innerHeight * .8));
              for (const el of document.querySelectorAll('main, section, div')) {
                if (el.clientHeight > 150 && el.scrollHeight > el.clientHeight + 50 &&
                    ['auto','scroll'].includes(getComputedStyle(el).overflowY)) el.scrollTop += Math.max(400, el.clientHeight*.8);
              }
            }""")
            page.wait_for_timeout(600)
            snapshot(catalog=True)
            unchanged = unchanged + 1 if before == (len(links), len(media)) else 0
            if unchanged >= 5:
                more = page.get_by_role("button", name=re.compile(r"^(?:load more|show more|next(?: page)?|carregar mais|mostrar mais|proxima pagina)$", re.I))
                if more.count() and more.first.is_visible() and more.first.is_enabled():
                    more.first.click(timeout=5000)
                    page.wait_for_timeout(1200)
                    unchanged = 0
                else:
                    result["catalog_complete"] = True
                    break
        log("ccLeaf: %d links e %d candidatos de previa descobertos." % (len(links), len(media)))
        # Inspect ordinary editor navigation only. No preview generation, export, trial or mutation.
        for url in sorted(links):
            if not active():
                break
            try:
                goto(url)
                if visible_form() or not editor_url(page.url):
                    result["limitations"].append("Editor inacessivel ou sessao expirada; inspeção interrompida.")
                    break
                snapshot()
                result["editors_inspected"] += 1
                if result["editors_inspected"] % 20 == 0:
                    log("ccLeaf: %d editores inspecionados sem renderizar." % result["editors_inspected"])
            except Exception:
                result["limitations"].append("Ao menos um editor nao pode ser inspecionado.")
        if not result["catalog_complete"]:
            result["limitations"].append("Varredura do catalogo interrompida ou limitada.")
        if result["editors_inspected"] < len(links):
            result["limitations"].append("Nem todos os editores descobertos foram inspecionados.")
    except Exception:
        # Exception messages can contain URLs or form details; never log them.
        result["limitations"].append("Login/descoberta nao confirmados; verificar formulario, MFA ou acesso.")
    finally:
        result["editors"] = sorted(links)
        result["preview_candidates"] = sorted(media) if result["authenticated"] else []
        if browser:
            browser.close()
        if pw:
            pw.stop()
    return result
