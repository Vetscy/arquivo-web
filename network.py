"""HTTP para fontes públicas, com validação em cada redirecionamento e conexão."""

import ipaddress
import re
import socket
import threading
import time
from urllib.parse import urljoin, urlsplit

import requests
from requests.structures import CaseInsensitiveDict
from urllib3 import PoolManager, connection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError

MAX_RESPONSE = 128 * 1024 * 1024


class NetworkError(requests.RequestException):
    pass


def safe_component(name):
    name = re.sub(r'[<>:"|?*\\\x00-\x1f]', "_", name)[-120:].rstrip(" .") or "_"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\..*)?", name):
        return "_" + name
    return name


def public_url(url):
    if not isinstance(url, str) or len(url) > 4096 or re.search(r'[\\\x00-\x20\x7f]', url):
        raise NetworkError("Endereço web inválido.")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise NetworkError("Endereço web inválido.") from exc
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
            or port not in (None, 80, 443) or "." not in parsed.hostname):
        raise NetworkError("Informe um endereço HTTP ou HTTPS público.")
    return parsed


def public_addresses(host, port):
    addresses = [
        record for record in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if record[0] in (socket.AF_INET, socket.AF_INET6)
    ]
    for record in addresses:
        address = ipaddress.ip_address(record[4][0])
        if not address.is_global or address.is_multicast or getattr(address, "ipv4_mapped", None):
            raise OSError("Destino de rede não público.")
    return addresses


class PublicConnection:
    def _new_conn(self):
        last_error = None
        try:
            for family, kind, proto, _, address in public_addresses(self._dns_host, self.port):
                sock = socket.socket(family, kind, proto)
                try:
                    for level, option, value in self.socket_options or ():
                        sock.setsockopt(level, option, value)
                    sock.settimeout(self.timeout)
                    if self.source_address:
                        sock.bind(self.source_address)
                    sock.connect(address)
                    return sock
                except OSError as exc:
                    sock.close()
                    last_error = exc
        except OSError as exc:
            last_error = exc
        if isinstance(last_error, TimeoutError):
            raise ConnectTimeoutError(self, "Conexão expirada.") from last_error
        raise NewConnectionError(self, "Não foi possível conectar ao destino público.") from last_error


class PublicHTTPConnection(PublicConnection, connection.HTTPConnection):
    pass


class PublicHTTPSConnection(PublicConnection, connection.HTTPSConnection):
    pass


class PublicHTTPPool(HTTPConnectionPool):
    ConnectionCls = PublicHTTPConnection


class PublicHTTPSPool(HTTPSConnectionPool):
    ConnectionCls = PublicHTTPSConnection


class PublicAdapter(requests.adapters.HTTPAdapter):
    def init_poolmanager(self, connections, maxsize, block=False, **kwargs):
        self.poolmanager = PoolManager(num_pools=connections, maxsize=maxsize, block=block, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": PublicHTTPPool, "https": PublicHTTPSPool}


class PublicSession(requests.Session):
    def resolve_redirects(self, *args, **kwargs):
        return iter(())


class PublicHTTP:
    def __init__(self, stop):
        self.headers = CaseInsensitiveDict()
        self.stop = stop
        self.thread = threading.local()

    def session(self):
        if not hasattr(self.thread, "session"):
            session = PublicSession()
            session.trust_env = False
            adapter = PublicAdapter()
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            self.thread.session = session
        return self.thread.session

    def get(self, url, *, params=None, timeout=15, method="GET", follow=True, request_headers=None, body=None, url_filter=None):
        session = self.session()
        # Credenciais de uma requisicao isolada nunca seguem redirecionamentos.
        if request_headers is not None or body is not None:
            if follow:
                raise NetworkError("Requisicao com sessao exige redirecionamento manual.")
        headers = {**self.headers, **(request_headers or {})}
        deadline = time.monotonic() + min(max(timeout, 10), 40)
        for _ in range(9):
            if self.stop.is_set():
                break
            public_url(url)
            if url_filter is not None and not url_filter(url):
                raise NetworkError("Redirecionamento fora do escopo autorizado.")
            session.cookies.clear()
            try:
                with session.request(method, url, params=params, headers=headers, data=body,
                                     timeout=(5, min(timeout, 12)), allow_redirects=False,
                                     stream=True) as response:
                    if follow and response.is_redirect:
                        url = urljoin(response.url, response.headers["location"])
                        params = None
                        continue
                    data = bytearray()
                    for chunk in response.iter_content(64 * 1024):
                        if self.stop.is_set() or time.monotonic() > deadline:
                            raise NetworkError("Leitura interrompida ou expirada.")
                        data.extend(chunk)
                        if len(data) > MAX_RESPONSE:
                            raise NetworkError("Recurso acima do limite por arquivo.")
                    response._content = bytes(data)
                    response._content_consumed = True
                    return response
            except requests.RequestException as exc:
                raise NetworkError(str(exc)) from exc
        raise NetworkError("Captura interrompida ou com redirecionamentos em excesso.")
