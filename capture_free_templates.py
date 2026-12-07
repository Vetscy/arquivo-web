"""Collect publicly available free CreativeStar template manifests and declared assets.
Does not authenticate, guess protected URLs, or execute downloaded code.
"""
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit, urljoin
import requests

HOST = "assets.creativestar.store"
CATALOG = "https://api.creativestar.store/v1/templates"
CAT_PATH = "_external/api.creativestar.store/v1/templates.json"
META = "_arquivo_web/captura.json"
REPORT = "_arquivo_web/templates_gratuitos.json"
EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".bmp", ".ico",
       ".woff", ".woff2", ".ttf", ".otf", ".glb", ".gltf", ".bin", ".mp4",
       ".webm", ".mp3", ".wav", ".ogg", ".m4a"}
MAX_FILE = 48 * 1024 * 1024
MAX_TOTAL = 350 * 1024 * 1024

def free(entry):
    return (isinstance(entry, dict) and entry.get("minTier") == "free"
            and not entry.get("locked") and not entry.get("freePaused")
            and not entry.get("maintenance"))

def base_ok(base, ident):
    return (isinstance(base, str) and isinstance(ident, str)
            and bool(re.fullmatch(r"[a-z0-9][a-z0-9-]*", ident))
            and bool(re.fullmatch(r"https://assets\.creativestar\.store/templates/"
                                  + re.escape(ident) + r"/[a-zA-Z0-9_-]+/", base)))

def asset_url(base, src):
    if not isinstance(src, str) or not src or len(src) > 2048:
        raise ValueError("invalid source")
    if any(x in src for x in ("\\", "%", "?", "#")):
        raise ValueError("unsupported URL encoding or query")
    u = urljoin(base, src)
    p = urlsplit(u)
    if (p.scheme != "https" or p.netloc != HOST or not u.startswith(base)
        or any(x in (".", "..") for x in p.path.split("/"))
        or PurePosixPath(p.path).suffix.lower() not in EXT):
        raise ValueError("asset outside public template scope or unsupported format")
    return u

def destination(url):
    p = urlsplit(url)
    return "_external/" + p.netloc + p.path

def retrieve(session, url, max_bytes):
    with session.get(url, timeout=(8, 18), stream=True, allow_redirects=False) as r:
        if r.status_code != 200:
            raise ValueError("HTTP " + str(r.status_code))
        ct = r.headers.get("Content-Type", "").lower()
        if any(x in ct for x in ("text/html", "javascript", "x-msdownload")):
            raise ValueError("unexpected content type")
        buf = bytearray()
        for chunk in r.iter_content(65536):
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise ValueError("size limit")
        if not buf:
            raise ValueError("empty response")
        if bytes(buf[:256]).lstrip().lower().startswith((b"<!doctype html", b"<html", b"<script", b"MZ".lower())):
            raise ValueError("unexpected executable or HTML signature")
        return bytes(buf)

def json_data(raw):
    return json.loads(raw.decode("utf-8-sig"))

def inspect_doc(doc, ident):
    if (not isinstance(doc, dict) or doc.get("id") != ident or doc.get("version") != 1
        or not isinstance(doc.get("assets"), dict) or not isinstance(doc.get("layers"), list)
        or not isinstance(doc.get("params"), dict)):
        raise ValueError("unexpected template document schema")
    return [(key, value.get("src")) for key, value in doc["assets"].items()
            if isinstance(value, dict)]

def run():
    sources = list(Path("resume").rglob("*.zip"))
    if len(sources) != 1:
        raise SystemExit("Expected exactly one previous site.zip in resume/")
    output = Path("result/site.zip")
    output.parent.mkdir(exist_ok=True)
    report = {"scope": "free public catalog only", "original_runtime_tested": False,
              "templates": [], "catalog_error": None}
    saved = {}
    total = 0
    with zipfile.ZipFile(sources[0]) as old, requests.Session() as session:
        session.trust_env = False
        session.headers["User-Agent"] = "ArquivoWeb-public-template-capture/1.0"
        original = json_data(old.read(CAT_PATH))
        meta = json_data(old.read(META))
        wanted = {x["id"] for x in original if free(x)}
        try:
            live = json_data(retrieve(session, CATALOG, 8*1024*1024))
            if not isinstance(live, list):
                raise ValueError("unexpected catalog")
            candidates = {x["id"]: x for x in live if free(x) and x.get("id") in wanted}
        except Exception as exc:
            report["catalog_error"] = str(exc)
            candidates = {}
        for ident in sorted(wanted):
            row = {"id": ident, "manifest": False, "assets": [], "errors": []}
            report["templates"].append(row)
            entry = candidates.get(ident)
            if entry is None:
                row["errors"].append("not confirmed free in current public catalog")
                continue
            base = entry.get("baseUrl")
            if not base_ok(base, ident):
                row["errors"].append("invalid or unavailable public base URL")
                continue
            manifest_url = base + "template.json"
            try:
                raw = retrieve(session, manifest_url, 8*1024*1024)
                refs = inspect_doc(json_data(raw), ident)
                if total + len(raw) > MAX_TOTAL:
                    raise ValueError("total download limit")
                saved[manifest_url] = raw
                total += len(raw)
                row["manifest"] = True
                row["base_url"] = base
            except Exception as exc:
                row["errors"].append("manifest: " + str(exc))
                continue
            for key, src in refs:
                try:
                    u = asset_url(base, src)
                    if u not in saved:
                        if total >= MAX_TOTAL:
                            raise ValueError("total download limit")
                        data = retrieve(session, u, min(MAX_FILE, MAX_TOTAL-total))
                        saved[u] = data
                        total += len(data)
                    row["assets"].append({"key": key, "url": u, "bytes": len(saved[u])})
                    if u.endswith(".gltf"):
                        row["errors"].append("GLTF may reference additional files; not recursively resolved")
                except Exception as exc:
                    row["errors"].append(str(key) + ": " + str(exc))
            print(ident, "manifest", row["manifest"], "assets", len(row["assets"]), "errors", len(row["errors"]), flush=True)
        report["manifests_saved"] = sum(x["manifest"] for x in report["templates"])
        report["assets_saved"] = len(saved)-report["manifests_saved"]
        report["downloaded_bytes"] = total
        report["templates_without_reported_errors"] = sum(x["manifest"] and not x["errors"] for x in report["templates"])
        replacements = {destination(u): data for u, data in saved.items()}
        meta["observed"].update({u: destination(u) for u in saved})
        replacements[META] = json.dumps(meta, ensure_ascii=False).encode()
        replacements[REPORT] = json.dumps(report, indent=2, ensure_ascii=False).encode()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as out:
            for info in old.infolist():
                if info.filename not in replacements:
                    with old.open(info) as src, out.open(info.filename, "w") as dst:
                        shutil.copyfileobj(src, dst)
            for name, data in replacements.items():
                out.writestr(name, data)
    summary = ("Public free manifests: " + str(report["manifests_saved"]) + "/" + str(len(wanted))
               + "; assets: " + str(report["assets_saved"]) + "; no reported errors: "
               + str(report["templates_without_reported_errors"]))
    print(summary, flush=True)
    import os
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("## Free template capture\n\n" + summary + "\n\nRuntime not tested. See " + REPORT + ".\n")
    if report["catalog_error"]:
        print("Catalog access failed:", report["catalog_error"], flush=True)

def self_test():
    b = "https://assets.creativestar.store/templates/test/abc/"
    assert base_ok(b, "test") and not base_ok(b, "other")
    assert free({"minTier":"free"}) and not free({"minTier":"pro"})
    assert not free({"minTier":"free","locked":True})
    assert asset_url(b,"assets/mesh.glb") == b+"assets/mesh.glb"
    for bad in ("../paid.glb", "https://evil.test/a.png", "assets/x.js", "assets/%2e%2e/x.png"):
        try:
            asset_url(b,bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    assert inspect_doc({"id":"test","version":1,"params":{},"layers":[],"assets":{}}, "test") == []
    print("Self-test passed")

if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        run()


def collect_into(folder, meta, seconds=240, log=print, stop=None):
    """Enrich a restored capture using only explicitly public catalog resources."""
    import time
    folder = Path(folder)
    deadline = time.monotonic() + seconds
    report = {"scope": "public previews and explicitly free templates", "catalog_error": None,
              "templates": [], "previews": [], "downloaded_bytes": 0,
              "runtime_tested": False, "deadline_reached": False}
    observed = meta.setdefault("observed", {})
    def interrupted():
        return time.monotonic() >= deadline or (stop is not None and stop.is_set())
    def save(session, u, limit, validate=None):
        if interrupted():
            report["deadline_reached"] = True
            raise ValueError("time limit")
        if u in observed and (folder / observed[u]).is_file():
            p = folder / observed[u]
            if validate is not None:
                validate(p.read_bytes())
            return "existing"
        remaining = MAX_TOTAL - report["downloaded_bytes"]
        if remaining <= 0:
            raise ValueError("total download limit")
        raw = retrieve(session, u, min(limit, remaining))
        if validate is not None:
            validate(raw)
        p = folder / destination(u)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw)
        observed[u] = destination(u)
        report["downloaded_bytes"] += len(raw)
        return "downloaded"
    try:
        with requests.Session() as session:
            session.trust_env = False
            session.headers["User-Agent"] = "ArquivoWeb-public-catalog/1.0"
            live = json_data(retrieve(session, CATALOG, 8*1024*1024))
            if not isinstance(live, list):
                raise ValueError("unexpected catalog")
            for entry in live:
                if not free(entry):
                    continue
                ident = entry.get("id")
                base = entry.get("baseUrl")
                row = {"id": ident, "manifest": None, "assets": [], "errors": []}
                report["templates"].append(row)
                if not base_ok(base, ident):
                    row["errors"].append("invalid public base")
                    continue
                if interrupted():
                    report["deadline_reached"] = True
                    row["errors"].append("time limit")
                    continue
                refs = []
                def validate(raw):
                    refs.extend(inspect_doc(json_data(raw), ident))
                try:
                    row["manifest"] = save(session, base+"template.json", 8*1024*1024, validate)
                except Exception as exc:
                    row["errors"].append("manifest: "+str(exc))
                    continue
                for key, src in refs:
                    if interrupted():
                        report["deadline_reached"] = True
                        row["errors"].append("time limit; remaining assets not attempted")
                        break
                    try:
                        u = asset_url(base, src)
                        row["assets"].append({"key": key, "url": u, "status": save(session,u,MAX_FILE)})
                        if u.endswith(".gltf"):
                            row["errors"].append("GLTF nested references not checked")
                    except Exception as exc:
                        row["errors"].append(str(key)+": "+str(exc))
                log("Template gratuito: "+str(ident)+"; manifest="+str(row["manifest"]))
            for entry in live:
                if not isinstance(entry, dict):
                    continue
                preview = entry.get("preview")
                if not isinstance(preview, dict):
                    continue
                for key in ("poster","video"):
                    u = preview.get(key)
                    if not isinstance(u,str) or not re.fullmatch(
                        r"https://assets\.creativestar\.store/media/[a-fA-F0-9]{64}\.(?:jpg|jpeg|png|webp|mp4|webm)",u):
                        continue
                    if interrupted():
                        report["deadline_reached"] = True
                        break
                    try:
                        report["previews"].append({"url":u,"status":save(session,u,MAX_FILE)})
                    except Exception as exc:
                        report["previews"].append({"url":u,"error":str(exc)})
                if report["deadline_reached"]:
                    break
            report["catalog_entries"] = len(live)
    except Exception as exc:
        report["catalog_error"] = str(exc)
    report["manifests_available"] = sum(bool(x["manifest"]) for x in report["templates"])
    report["templates_without_reported_errors"] = sum(bool(x["manifest"]) and not x["errors"] for x in report["templates"])
    report["previews_available"] = sum("status" in x for x in report["previews"])
    p = folder / REPORT
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    log("Catalogo publico: "+str(report["manifests_available"])+" manifestos; "+str(report["previews_available"])+" previas verificadas.")
    return report
