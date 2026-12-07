"""Mutation slice: the real transport checks the certificate of an https site and reads no proxy from the environment.
Both servers run on 127.0.0.1 on a port the OS picks; the certificate is a throw-away self-signed one made with openssl in tmp."""
import http.server
import shutil
import ssl
import subprocess
import threading
import urllib.request
from pathlib import Path

import pytest

from lantern.mowe.net import http_transport
from lantern.mowe.transport import TransportError, TransportRequest

HOST = "www.example.org"


class Hello(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "5")
        self.end_headers()
        self.wfile.write(b"hello")


def serve(tls: ssl.SSLContext | None = None):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hello)
    if tls is not None:
        srv.socket = tls.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def req(port: int, scheme: str) -> TransportRequest:
    return TransportRequest(scheme=scheme, host=HOST, ip="127.0.0.1", port=port, target="/",
                            headers={"User-Agent": "Lantern-test", "Accept-Encoding": "identity"}, timeout=5.0, max_bytes=1000)


@pytest.fixture
def tls_server(tmp_path: Path):
    if shutil.which("openssl") is None:
        pytest.skip("openssl is needed to make the throw-away certificate")
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", f"/CN={HOST}",
                    "-addext", f"subjectAltName=DNS:{HOST}", "-keyout", str(key), "-out", str(cert)],
                   check=True, capture_output=True, timeout=60)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    srv = serve(ctx)
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_an_https_site_with_a_certificate_no_authority_signed_is_refused(tls_server: int) -> None:
    insecure = ssl.create_default_context()
    insecure.check_hostname, insecure.verify_mode = False, ssl.CERT_NONE
    with urllib.request.urlopen(f"https://127.0.0.1:{tls_server}/", context=insecure, timeout=5) as r:  # control: the server answers
        assert r.read() == b"hello"
    with pytest.raises(TransportError, match="^ConnectError$"):
        http_transport(req(tls_server, "https"))


def test_proxy_settings_in_the_environment_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    srv = serve()
    try:
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy", "HTTPS_PROXY", "https_proxy"):
            monkeypatch.setenv(name, "http://127.0.0.1:9")  # nothing listens there: a fetch through it would fail
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        r = http_transport(req(srv.server_address[1], "http"))
        assert r.status == 200 and r.body == b"hello"
    finally:
        srv.shutdown()
        srv.server_close()
