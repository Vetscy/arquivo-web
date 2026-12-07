"""Executa uma captura, acompanha o pedido de parada e prepara o artefato."""

import argparse
import datetime
import json
import os
import re
import shutil
import signal
import stat
import threading
import urllib.error
import urllib.request
import zipfile
from collections import deque
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urldefrag, urlencode, urljoin, urlsplit

ROOT = Path(__file__).resolve().parent
CAPTURE_NAME = "Arquivo Web"
TOKEN = os.environ.get("GH_TOKEN") if os.environ.get("GITHUB_ACTIONS") == "true" else None
REPO = os.environ.get("GITHUB_REPOSITORY")
SHA = os.environ.get("GITHUB_SHA")
RUN_ID = os.environ.get("GITHUB_RUN_ID")
RUN_ATTEMPT = os.environ.get("GITHUB_RUN_ATTEMPT", "1")


def api(path, method="GET", payload=None):
    if not TOKEN:
        return None
    request = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/{path}",
        data=json.dumps(payload).encode() if payload is not None else None,
        method=method,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "arquivo-web-action",
        },
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def check_name(run_id, attempt):
    return f"Arquivo Web {run_id} · {attempt}"


def marker_name(run_id, attempt):
    return f"Pedido de parada do Arquivo Web {run_id} · {attempt}"


def checks(sha, name):
    search = urlencode({"check_name": name, "filter": "all", "per_page": 20})
    return api(f"commits/{sha}/check-runs?{search}")["check_runs"]


def send_stop(target):
    if not re.fullmatch(r"[1-9][0-9]{0,19}", target):
        raise ValueError("Número de execução inválido.")
    run = api(f"actions/runs/{target}")
    if run["path"].split("@")[0] != ".github/workflows/capturar.yml" or not run["display_title"].startswith(
        f"{CAPTURE_NAME} · "
    ):
        raise ValueError("Selecione uma execução de captura do Arquivo Web.")
    if run["status"] == "completed":
        print("A captura já terminou.")
        return
    api("check-runs", "POST", {
        "name": marker_name(target, run.get("run_attempt", 1)), "head_sha": run["head_sha"], "status": "completed",
        "conclusion": "success", "completed_at": now(),
        "output": {"title": "Pedido de parada", "summary": f"Parada solicitada para a execução {target}."},
    })


class Progress:
    def __init__(self, stop, job, restored):
        self.stop = stop
        self.done = threading.Event()
        self.activity = deque(maxlen=65)
        self.lock = threading.Lock()
        self.data = {"note": "Preparando a captura", "percent": 0, "status": "capturing",
                     "request": job, "restored": restored}
        self.check_id = None

    def log(self, msg):
        line = str(msg).strip()
        if not line:
            return
        # Evita interpretar texto fornecido pelo site como um comando do runner.
        line = " ".join(line.splitlines())[:360]
        print(f"[Arquivo Web] {line}", flush=True)
        with self.lock:
            self.activity.append(line)

    def progress(self, percent, note, **metrics):
        with self.lock:
            self.data.update(percent=min(int(percent), 98), note=str(note)[:200], **metrics)

    def snapshot(self, **fields):
        with self.lock:
            return {**self.data, "activity": list(self.activity), **fields}

    def share(self, record):
        if not TOKEN:
            return
        details = f"https://github.com/{REPO}/actions/runs/{RUN_ID}"
        output = {"title": record["note"], "summary": json.dumps(record, ensure_ascii=False)}
        if self.check_id is None:
            created = api("check-runs", "POST", {
                "name": check_name(RUN_ID, RUN_ATTEMPT), "head_sha": SHA, "status": "in_progress",
                "started_at": now(), "details_url": details, "output": output,
            })
            self.check_id = created["id"]
        else:
            api(f"check-runs/{self.check_id}", "PATCH", {"output": output})

    def monitor(self):
        while not self.done.is_set():
            try:
                if checks(SHA, marker_name(RUN_ID, RUN_ATTEMPT)):
                    self.stop.set()
                self.share(self.snapshot())
            except (OSError, ValueError, KeyError) as exc:
                print(f"[Arquivo Web] Atualização de progresso indisponível ({type(exc).__name__}).", flush=True)
            self.done.wait(12)


def validate(data):
    from engine import normalize_url
    from network import NetworkError, public_url

    if not isinstance(data, dict):
        raise ValueError("Informe as opções no formato JSON.")
    url = data.get("url")
    if not isinstance(url, str) or not url.strip() or len(url) > 1500:
        raise ValueError("Informe o endereço do site.")
    url = normalize_url(url)
    try:
        public_url(url)
    except NetworkError as exc:
        raise ValueError(str(exc)) from exc
    mode = data.get("mode", "auto")
    if mode not in {"auto", "live", "archive"}:
        raise ValueError("Modo de captura inválido.")
    snapshot = data.get("snapshot", "")
    if snapshot:
        if not isinstance(snapshot, str) or not re.fullmatch(r"[0-9]{8}", snapshot):
            raise ValueError("Use o formato AAAAMMDD para a data.")
        datetime.datetime.strptime(snapshot, "%Y%m%d")
    result = {"url": url, "mode": mode, "snapshot": snapshot or ""}
    for key, default in {"wide": True, "deep": True, "unlimited": False, "bundles": True,
                         "render": mode != "archive", "demo": False, "fallback": False}.items():
        value = data.get(key, default)
        if not isinstance(value, bool):
            raise ValueError(f"Opção inválida: {key}.")
        result[key] = value
    for key, default, minimum, maximum in (("pages", 100, 1, 1000000), ("depth", 12, 0, 1000),
                                          ("settle_ms", 2500, 1000, 15000)):
        value = data.get(key, default)
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError(f"Informe {key} entre {minimum} e {maximum}.")
        result[key] = value
    extra_urls = data.get("extra_urls", [])
    if not isinstance(extra_urls, list) or len(extra_urls) > 10:
        raise ValueError("Informe no máximo 10 endereços adicionais em extra_urls.")
    result["extra_urls"] = []
    for value in extra_urls:
        if not isinstance(value, str) or not value.strip() or len(value) > 1500:
            raise ValueError("Endereço adicional inválido.")
        value = normalize_url(value)
        try:
            public_url(value)
        except NetworkError as exc:
            raise ValueError("Endereço adicional inválido: " + str(exc)) from exc
        if value != url and value not in result["extra_urls"]:
            result["extra_urls"].append(value)
    resume = data.get("resume", "")
    if not isinstance(resume, str) or (resume and not re.fullmatch(r"[1-9][0-9]{0,19}", resume)):
        raise ValueError("Número de execução anterior inválido.")
    result["resume"] = resume
    catalog = data.get("public_catalog", False)
    if not isinstance(catalog, bool):
        raise ValueError("Opção inválida: public_catalog.")
    if catalog:
        if mode != "live" or urlsplit(url).hostname != "creativestar.store":
            raise ValueError("public_catalog é específico do catálogo público CreativeStar em modo live.")
        result["public_catalog"] = True
    auth = data.get("ccleaf_auth", False)
    if not isinstance(auth, bool):
        raise ValueError("ccleaf_auth precisa ser booleano.")
    if auth:
        hosts = {"ccleaf.com", "app.ccleaf.com"}
        if (mode != "live" or not result["render"] or result["fallback"]
                or any(urlsplit(value).scheme != "https" or urlsplit(value).hostname not in hosts
                       for value in [url, *result["extra_urls"]])):
            raise ValueError("ccleaf_auth exige modo live, Chromium e URLs HTTPS do ccLeaf.")
        if result["resume"]:
            raise ValueError("Para a primeira captura autenticada, nao restaure outro pacote.")
        result["ccleaf_auth"] = True
    tools = data.get("creative_tools", False)
    if not isinstance(tools, bool):
        raise ValueError("creative_tools precisa ser booleano.")
    if tools:
        from creative_tools import START, TARGETS, PUBLIC_SUPPORT
        if url != START or mode != "live" or auth or catalog:
            raise ValueError("creative_tools exige https://creativestar.store/en em modo live, sem outros modos.")
        result.update(creative_tools=True, wide=False, deep=False, unlimited=False,
                      bundles=True, render=True, fallback=False, pages=len(TARGETS)+len(PUBLIC_SUPPORT)+1,
                      depth=0, extra_urls=list(dict.fromkeys((*TARGETS, *PUBLIC_SUPPORT))))
    return result


def restore(source, folder, url):
    from network import safe_component

    seen = set()
    with zipfile.ZipFile(source) as archive:
        prior = json.loads(archive.read("_arquivo_web/captura.json"))
        if urlsplit(prior["url"]).netloc.casefold() != urlsplit(url).netloc.casefold():
            raise ValueError("O pacote anterior precisa pertencer ao mesmo domínio.")
        if sum(item.file_size for item in archive.infolist()) > 2 * 1024 ** 3:
            raise ValueError("O pacote anterior excede o limite de restauração.")
        for item in archive.infolist():
            name = item.filename
            parts = PurePosixPath(name).parts
            if item.is_dir():
                continue
            if (not parts or "/".join(parts) != name
                    or any(part in {".", "..", "/"} or part != safe_component(part) for part in parts)
                    or stat.S_ISLNK(item.external_attr >> 16) or name.casefold() in seen):
                raise ValueError("O pacote anterior contém um caminho incompatível.")
            seen.add(name.casefold())
            dest = folder.joinpath(*parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as source_file, dest.open("wb") as target:
                shutil.copyfileobj(source_file, target)
    return prior


def rewrite_saved_frames(folder, observed, pages):
    """Resolve iframes já presentes no HTML usando somente documentos salvos."""
    from bs4 import BeautifulSoup

    documents = {url: path for url, path in {**observed, **pages}.items()
                 if path.lower().endswith((".html", ".htm"))}
    sources = {}
    for url, path in {**observed, **pages}.items():
        if path.lower().endswith((".html", ".htm")):
            sources[path] = url
    for path, source in sources.items():
        file = folder / path
        try:
            html = file.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if not re.search(r"<(?:iframe|frame)\b", html, re.I):
            continue
        soup = BeautifulSoup(html, "html.parser")
        changed = False
        for frame in soup.find_all(("iframe", "frame"), src=True):
            try:
                url, fragment = urldefrag(urljoin(source, frame["src"]))
            except (ValueError, TypeError):
                continue
            target = documents.get(url)
            if target:
                frame["src"] = "/" + quote(target, safe="/") + ("#" + fragment if fragment else "")
                changed = True
        if changed:
            file.write_text(str(soup), encoding="utf-8")


def package(folder, result, job):
    folder.mkdir(parents=True, exist_ok=True)
    result.parent.mkdir(parents=True, exist_ok=True)

    def existing(index):
        valid = {}
        root = folder.resolve()
        for url, path in index.items() if isinstance(index, dict) else ():
            if (not isinstance(url, str) or not isinstance(path, str) or not path or path.startswith("/")
                    or len(path) > 4096 or "\\" in path or any(ord(char) < 32 for char in path)
                    or any(part in {".", ".."} for part in path.split("/"))):
                continue
            try:
                candidate = (root / path).resolve()
                if candidate.is_relative_to(root) and candidate.is_file():
                    valid[url] = path
            except (OSError, ValueError):
                continue
        return valid

    job = {**job, "observed": existing(job.get("observed", {})), "page_map": existing(job.get("page_map", {}))}
    rewrite_saved_frames(folder, job["observed"], job["page_map"])
    metadata = folder / "_arquivo_web" / "captura.json"
    metadata.parent.mkdir(parents=True, exist_ok=True)
    metadata.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    if job.get("render") or job.get("bundles") or job.get("extra_urls") or job.get("observed"):
        files = {url: "/" + quote(path, safe="/") for url, path in job.get("observed", {}).items()
                 if isinstance(path, str) and not path.startswith("/") and ".." not in path.split("/")}
        pages = {url: "/" + quote(path, safe="/") for url, path in job["page_map"].items()
                 if path.lower().endswith((".html", ".htm"))}
        script = (ROOT / "replay.js").read_text(encoding="utf-8")
        (folder / "_arquivo_web_replay.js").write_text(
            script + "\nreplayCapturedResponses(" + json.dumps(files) + ", document.currentScript.dataset.source, "
            + json.dumps(pages) + ");",
            encoding="utf-8")
    shutil.copyfile(ROOT / "offline_server.py", folder / "_servidor.py")
    (folder / "INICIAR_SITE.bat").write_bytes(
        b'@echo off\r\ncd /d "%~dp0"\r\nwhere py >nul 2>nul\r\n'
        b'if errorlevel 1 (\r\n  python _servidor.py\r\n) else (\r\n  py -3 _servidor.py\r\n)\r\npause\r\n'
    )
    (folder / "INICIAR_SITE.sh").write_text(
        '#!/bin/sh\ncd -- "$(dirname -- "$0")" || exit 1\nexec python3 _servidor.py\n', encoding="utf-8"
    )
    demo = folder / "DEMONSTRACAO_LOCAL.html"
    if job["demo"]:
        shutil.copyfile(ROOT / "web" / "demo.html", demo)
    else:
        demo.unlink(missing_ok=True)
    (folder / "LEIA-ME.txt").write_text(
        "ARQUIVO WEB\n\nExtraia todos os arquivos para uma mesma pasta.\n"
        "Windows: execute INICIAR_SITE.bat com Python 3 instalado.\n"
        "macOS e Linux: na pasta extraída, use sh INICIAR_SITE.sh.\n"
        "Veja _relatorio.txt para os detalhes da captura.\n"
        "Quando incluída, DEMONSTRACAO_LOCAL.html é uma área de testes com perfis fictícios.\n",
        encoding="utf-8",
    )
    temp = result.with_suffix(".tmp")
    with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as target:
        for file in sorted(folder.rglob("*")):
            if file.is_file() and not file.is_symlink():
                target.write(file, file.relative_to(folder).as_posix())
    temp.replace(result)


def capture(raw, folder, result, state, previous, time_limit):
    from engine import SiteDownloader

    job = validate(raw)
    folder.mkdir(parents=True, exist_ok=True)
    prior = None
    if job["resume"]:
        if previous and not previous.is_file() and previous.parent.is_dir():
            candidates = [path for path in previous.parent.iterdir() if path.is_file() and zipfile.is_zipfile(path)]
            if len(candidates) == 1:
                previous = candidates[0]
        if not previous or not previous.is_file():
            raise ValueError("O artefato da execução anterior expirou ou está indisponível.")
        prior = restore(previous, folder, job["url"])
    stop = threading.Event()
    activity = Progress(stop, job, bool(prior))
    if TOKEN:
        monitor = threading.Thread(target=activity.monitor, daemon=True)
        monitor.start()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    def time_up():
        activity.log("Tempo da captura atingido. O pacote incluirá o conteúdo disponível.")
        stop.set()

    timer = threading.Timer(time_limit, time_up)
    timer.daemon = True
    timer.start()
    catalog_meta = {"observed": dict((prior or {}).get("observed", {}))}
    catalog_incomplete = False
    if job.get("public_catalog"):
        from capture_free_templates import collect_into
        activity.progress(2, "Prioridade: templates gratuitos e recursos do catálogo público")
        try:
            catalog_report = collect_into(folder, catalog_meta, seconds=min(240, max(1, time_limit // 3)),
                                          log=activity.log, stop=stop)
            catalog_incomplete = bool(catalog_report.get("catalog_error") or catalog_report.get("deadline_reached")
                                      or any(x.get("errors") for x in catalog_report.get("templates", []))
                                      or any(x.get("error") for x in catalog_report.get("previews", [])))
            activity.progress(4, "Catálogo público processado",
                              free_manifests=catalog_report.get("manifests_available", 0),
                              public_previews=catalog_report.get("previews_available", 0),
                              catalog_error=catalog_report.get("catalog_error"))
        except Exception as exc:
            activity.log("Coleta prioritária incompleta: " + type(exc).__name__)
            catalog_incomplete = True
    auth_report = None
    if job.get("ccleaf_auth"):
        from ccleaf_discovery import collect
        activity.progress(1, "Autenticando e descobrindo catalogo ccLeaf")
        auth_report = collect(stop, activity.log, seconds=min(720, max(1, time_limit // 3)))
        activity.progress(4, "Descoberta ccLeaf concluida",
                          authenticated=auth_report["authenticated"],
                          animations_found=len(auth_report["editors"]),
                          editors_inspected=auth_report["editors_inspected"],
                          preview_candidates=len(auth_report["preview_candidates"]))
        if not auth_report["authenticated"]:
            activity.log("Login nao confirmado; nenhuma captura autenticada sera alegada.")
            catalog_incomplete = True
        elif auth_report["limitations"]:
            catalog_incomplete = True
        # Preserve only sanitized discovery data; never archive session, HTML or API responses.
        report_dir = folder / "_arquivo_web"
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / "ccleaf_discovery.json").write_text(
            json.dumps(auth_report, ensure_ascii=False, indent=2), encoding="utf-8")
    def report_progress(percent, note):
        activity.progress(percent, note, pages=engine.pages_done, files=len(engine.written),
                          failures=len(set(engine.failed_urls)))

    engine = SiteDownloader(
        job["url"], str(folder), max_pages=job["pages"], depth=job["depth"],
        unlimited=job["unlimited"], site_wide=job["wide"], maximo=job["deep"],
        opt_sitemap=job["deep"], opt_js=job["deep"], opt_maps=job["deep"],
        auto_wayback=job["mode"] == "auto", wayback=job["mode"] == "archive" or bool(prior and prior.get("archived")),
        fallback=job["fallback"], snapshot=job["snapshot"] or (prior or {}).get("resolved_snapshot", ""),
        render_js=job["render"], resume=bool(prior), log=activity.log, progress=report_progress, stop=stop,
        bundles=job["bundles"], extra_urls=job["extra_urls"], settle_ms=job["settle_ms"],
    )
    if job.get("creative_tools"):
        from creative_tools import allowed, allowed_response, valid_document, PHOTO_WASM, PUBLIC_APIS
        engine.resource_filter = allowed
        engine.response_filter = allowed_response
        engine.document_filter = valid_document
        engine.prefer_server_html = True
        engine.priority_assets = [PHOTO_WASM, *PUBLIC_APIS]
        engine.limitations.add("Complemento público: não inclui APIs de conta, exportações ou downloads de áudio restritos.")
    if auth_report is not None:
        engine.priority_assets = auth_report["preview_candidates"]
        engine.limitations.add("ccLeaf: login usado apenas para descoberta; downloads independentes sem credenciais.")
        for note in auth_report["limitations"]:
            engine.limitations.add(note)
        if not auth_report["authenticated"]:
            engine.limitations.add("ccLeaf: autenticacao nao confirmada.")
    succeeded = False
    try:
        if auth_report is None or auth_report["authenticated"]:
            succeeded = engine.run()
        else:
            stop.set()
            activity.log("Captura interrompida antes da coleta: autenticacao nao confirmada.")
    except Exception as exc:
        activity.log(f"A captura foi interrompida por um erro: {type(exc).__name__}: {exc}")
        engine.limitations.add("A execução foi interrompida por um erro: " + type(exc).__name__)
        if engine.pages_done:
            stop.set()
    finally:
        timer.cancel()
        # A cópia parcial também precisa informar por que parou, mesmo se run() falhar antes do finally.
        engine.write_report()
        if job.get("creative_tools"):
            from creative_tools import (TARGETS, TOOL_PAGES, RENDER_POSES, PHOTO_EDITOR, PHOTO_FRAME,
                                        PUBLIC_APIS, PUBLIC_SUPPORT, valid_document, wasm_inventory)
            coverage = {**(prior or {}).get("page_map", {}), **engine.page_files}
            def valid_saved(url, mapping):
                path = mapping.get(url)
                try:
                    return bool(path and valid_document((folder / path).read_text(encoding="utf-8")))
                except (OSError, UnicodeError):
                    return False
            targets = (*TARGETS, *PUBLIC_SUPPORT)
            saved_pages = {url: valid_saved(url, coverage) for url in targets}
            fresh_pages = {url: valid_saved(url, engine.page_files) for url in targets}
            observed = {**(prior or {}).get("observed", {}), **engine.observed,
                        **{u: p for u, p in engine.assets.items() if p}}
            wasm = wasm_inventory(folder, observed)
            api_report = {}
            for url in PUBLIC_APIS:
                path = observed.get(url)
                valid = False
                try:
                    if path:
                        value = json.loads((folder / path).read_text(encoding="utf-8"))
                        valid = isinstance(value, (dict, list))
                except (OSError, ValueError, UnicodeError):
                    pass
                api_report[url] = {"json_present": valid, "fresh": bool(valid and engine.assets.get(url))}
            tool_report = {name: {"url": url, "page_present": saved_pages[url],
                                  "captured_this_run": fresh_pages[url],
                                  "functional_test": "not_run"}
                           for name, url in TOOL_PAGES.items()}
            report = {"pages": saved_pages, "fresh_pages": fresh_pages, "tools": tool_report,
                      "tools_present": sum(saved_pages[url] for url in TOOL_PAGES.values()),
                      "tools_total": len(TOOL_PAGES), "wasm_present": bool(wasm), "wasm_inventory": wasm,
                      "public_api_samples": api_report,
                      "runtime_requests": sorted(engine.runtime_requests),
                      "runtime_failures": sorted(engine.runtime_failures),
                      "browser_errors": sorted(engine.browser_errors),
                      "render_studio": {"landing_present": saved_pages[TOOL_PAGES["render_studio"]],
                                        "poses_present": saved_pages[RENDER_POSES],
                                        "interactive_editor": "not_confirmed",
                                        "access": "official_sign_in_or_membership_if_required"},
                      "photostar": {"editor_page_present": saved_pages[PHOTO_EDITOR],
                                    "frame_present": saved_pages[PHOTO_FRAME],
                                    "wasm_valid": bool(wasm), "functional_test": "not_run"},
                      "audio_downloads": "not_attempted", "functional_tests": "not_run"}
            destination = folder / "_arquivo_web" / "creative_tools.json"
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            activity.log("Complemento: %d/%d ferramentas com página presente; %d/%d alvos públicos; WASM válido: %s." %
                         (report["tools_present"], report["tools_total"], sum(saved_pages.values()),
                          len(saved_pages), report["wasm_present"]))
            activity.log("APIs públicas com JSON: %d/%d; falhas de rede em runtime: %d; erros JS: %d." % (
                sum(x["json_present"] for x in api_report.values()), len(api_report),
                len(engine.runtime_failures), len(engine.browser_errors)))
        if auth_report is not None:
            candidates = auth_report["preview_candidates"]
            auth_report["public_previews_downloaded"] = sum(
                bool(engine.assets.get(url) and engine.assets[url] in engine.written) for url in candidates)
            auth_report["public_previews_missing"] = len(candidates) - auth_report["public_previews_downloaded"]
            (folder / "_arquivo_web" / "ccleaf_discovery.json").write_text(
                json.dumps(auth_report, ensure_ascii=False, indent=2), encoding="utf-8")
            activity.progress(activity.data["percent"], "Previews publicas verificadas",
                              public_previews=auth_report["public_previews_downloaded"],
                              public_previews_missing=auth_report["public_previews_missing"])

    partial = stop.is_set() or engine.limitations or engine.failed_urls
    status = "failed" if not engine.pages_done else "paused" if partial or not succeeded else "complete"
    captured_percent = activity.data["percent"]
    try:
        activity.progress(98, "Compactando a cópia")
        entry = engine.local_path(engine.clean_url(engine.page_url), page=True)
        entry_fragment = urlsplit(engine.page_url).fragment
        observed = dict((prior or {}).get("observed", {}))
        observed.update({url: path for url, path in engine.assets.items() if path in engine.written})
        observed.update(engine.observed)
        page_map = dict((prior or {}).get("page_map", {}))
        page_map.update(engine.page_files)
        if entry not in engine.written:
            for page_url, path in page_map.items():
                if path in engine.written:
                    entry, entry_fragment = path, urlsplit(page_url).fragment
                    break
        job_meta = {**job, "archived": engine.wayback, "resolved_snapshot": engine.snapshot,
                    "entry": entry if entry in engine.written else "index.html", "observed": observed,
                    "entry_fragment": entry_fragment, "page_map": page_map}
        if catalog_incomplete and status != "failed":
            status = "paused"
        # Preserve the prioritized public resources even when the page crawler times out.
        observed.update(catalog_meta["observed"])
        package(folder, result, job_meta)
    finally:
        activity.done.set()
        if TOKEN:
            monitor.join(timeout=18)
    final = activity.snapshot(
        status=status, pages=engine.pages_done, files=len(engine.written), failures=len(set(engine.failed_urls)),
        bytes=result.stat().st_size, percent=100 if status == "complete" else captured_percent,
        note={"complete": "Cópia pronta", "paused": "Captura parcial pronta", "failed": "Nenhuma página capturada"}[status],
        checkId=activity.check_id,
    )
    state.write_text(json.dumps(final, ensure_ascii=False), encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(f"### {final['note']}\n\n{engine.pages_done} páginas e {len(engine.written)} arquivos. "
                         f"Falhas registradas: {final['failures']}. Consulte `_relatorio.txt` no ZIP.\n")
    activity.log(f"ZIP de {final['bytes']} bytes preparado.")


def publish(state, outcome):
    data = json.loads(state.read_text(encoding="utf-8"))
    check_id = data.pop("checkId")
    if outcome != "success":
        data.update(status="failed", note="O GitHub não conseguiu armazenar o ZIP")
    if not check_id:
        return data["status"]
    api(f"check-runs/{check_id}", "PATCH", {
        "status": "completed", "completed_at": now(),
        "conclusion": "failure" if data["status"] == "failed" else "neutral" if data["status"] == "paused" else "success",
        "output": {"title": data["note"], "summary": json.dumps(data, ensure_ascii=False)},
    })
    return data["status"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("capture", "stop", "publish"))
    parser.add_argument("--folder", type=Path, default=Path("capture"))
    parser.add_argument("--result", type=Path, default=Path("result/site.zip"))
    parser.add_argument("--state", type=Path, default=Path("capture-state.json"))
    parser.add_argument("--previous", type=Path, default=Path("resume/site.zip"))
    parser.add_argument("--time-limit", type=int, default=2280)
    args = parser.parse_args()
    if args.command == "capture":
        request = json.loads(os.environ.get("CAPTURE_REQUEST") or "{}")
        manual_url = os.environ.get("CAPTURE_URL", "").strip()
        if manual_url and isinstance(request, dict):
            request["url"] = manual_url
        capture(request, args.folder, args.result, args.state, args.previous, args.time_limit)
    elif args.command == "stop":
        send_stop(str(json.loads(os.environ["CAPTURE_REQUEST"])["target"]))
    elif args.state.is_file():
        if publish(args.state, os.environ.get("ARTIFACT_OUTCOME")) == "failed":
            raise SystemExit("A captura não foi concluída. Consulte o relatório da execução.")


if __name__ == "__main__":
    main()
