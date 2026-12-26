"""The status page (/status): who may see it (questions 112C), what is on it (113B), and its helpers."""
import logging
import socket
import struct
import threading
from dataclasses import replace

import pytest
from conftest import FAST, basic
from starlette.testclient import TestClient

from pluteus import status
from pluteus.app import create_app
from pluteus.auth import hash_password
from pluteus.config import parse_config

LOCAL = ("127.0.0.1", 50000)
REMOTE = ("192.168.1.50", 50000)
HTML = {"accept": "text/html"}


def make_cfg(tmp_path, **server):
    books = tmp_path / "books"
    books.mkdir()
    (books / "a.epub").write_bytes(b"x")
    (tmp_path / "comics").mkdir()                       # an empty library
    data = {"server": {"host": "0.0.0.0", "data_dir": str(tmp_path / "data"), **server},
            "roots": [{"name": "books", "path": str(books)}, {"name": "comics", "path": str(tmp_path / "comics")},
                      {"name": "gone", "path": str(tmp_path / "missing")}],
            "users": [{"name": "boss", "password_hash": hash_password("boss-password", **FAST), "admin": True, "roots": ["*"]},
                      {"name": "alice", "password_hash": hash_password("alice-password", **FAST), "roots": ["*"]}]}
    return parse_config(data, check_roots=False)


@pytest.fixture
def fake_net(monkeypatch):
    """A Tailscale address and a hotspot address, whatever this machine really has; the Tailscale name comes back at once."""
    monkeypatch.setattr(status, "addresses", lambda: [("Tailscale", "100.101.102.103"), ("Local network", "192.168.1.38")])
    monkeypatch.setattr(status, "tailscale_name", lambda ip: "old-phone")


def client(cfg, where):
    return TestClient(create_app(cfg), base_url="http://127.0.0.1:8080", client=where, follow_redirects=False)


def test_on_the_machine_itself_it_opens_without_a_login(tmp_path, fake_net):
    r = client(make_cfg(tmp_path), LOCAL).get("/status", headers=HTML)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    page = r.text
    assert "http://old-phone:8080/" in page and "http://100.101.102.103:8080/" in page and "http://192.168.1.38:8080/" in page
    assert page.count("<svg class='pl-qr'") == 2                      # one QR code per address
    assert "Tailscale" in page and "Local network" in page and "Port 8080" in page
    assert "books" in page and "comics" in page and "gone" in page and "cannot be read" in page and "empty" in page
    assert "Running" in page


def test_from_elsewhere_only_an_administrator_sees_it(tmp_path, fake_net):
    c = client(make_cfg(tmp_path), REMOTE)
    assert c.get("/status", headers=HTML).status_code == 303                       # to the login page
    assert c.get("/status").status_code == 401
    assert c.get("/status", headers=basic("alice", "alice-password")).status_code == 404
    r = c.get("/status", headers=basic("boss", "boss-password"))
    assert r.status_code == 200 and "http://old-phone:8080/" in r.text


@pytest.mark.parametrize("header", ["x-forwarded-for", "forwarded", "via", "x-forwarded-host", "x-forwarded-proto"])
def test_a_request_through_a_proxy_is_never_local(tmp_path, fake_net, header):
    """Caddy or nginx on the same machine makes every visitor come from 127.0.0.1."""
    c = client(make_cfg(tmp_path), LOCAL)
    assert c.get("/status", headers={header: "203.0.113.9"}).status_code == 401


def test_a_proxy_that_sends_no_such_header_is_known_by_the_name_in_the_address_or_by_allowed_hosts(tmp_path, fake_net):
    cfg = make_cfg(tmp_path)
    c = client(cfg, LOCAL)
    for host, code in (("books.example.org", 401), ("192.168.1.38:8080", 401), ("localhost:8080", 200), ("[::1]:8080", 200)):
        assert c.get("/status", headers={"host": host}).status_code == code, host
    assert client(replace(cfg, allowed_hosts=("books.example.org",)), LOCAL).get("/status").status_code == 401     # nginx hides the name: Host is 127.0.0.1


def test_with_trust_proxy_on_nobody_is_local(tmp_path, fake_net):
    c = client(make_cfg(tmp_path, trust_proxy=True), LOCAL)
    assert c.get("/status").status_code == 401
    assert c.get("/status", headers=basic("boss", "boss-password")).status_code == 200


def test_site_port_and_base_path_are_in_the_addresses(tmp_path, fake_net):
    page = client(make_cfg(tmp_path, site_port=8100, base_path="/lib"), LOCAL).get("/lib/status").text
    assert "http://old-phone:8100/lib/" in page and "Port 8100" in page


def test_only_addresses_the_server_listens_on_are_listed(tmp_path, fake_net):
    cfg = make_cfg(tmp_path, host="127.0.0.1")
    page = client(cfg, LOCAL).get("/status").text
    assert "listens only on 127.0.0.1" in page and "<svg class='pl-qr'" not in page
    page = client(replace(cfg, host="192.168.1.38"), LOCAL).get("/status").text
    assert "http://192.168.1.38:8080/" in page and page.count("<svg class='pl-qr'") == 1


def test_no_address_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(status, "addresses", lambda: [])
    assert "No network address found" in client(make_cfg(tmp_path), LOCAL).get("/status").text


def test_the_last_lines_of_the_log_are_shown_and_escaped(tmp_path, fake_net):
    c = client(make_cfg(tmp_path), LOCAL)
    for i in range(status.RECENT_LINES + 5):
        logging.getLogger("pluteus").warning("line number %d <b>", i)
    page = c.get("/status").text
    assert "line number %d &lt;b&gt;" % (status.RECENT_LINES + 4) in page
    assert "line number 4 &lt;b&gt;" not in page                              # only the last ones are kept
    assert "<b>\n" not in page


def test_the_log_handler_is_hung_on_only_once(tmp_path):
    create_app(make_cfg(tmp_path))
    status.install_recent_log()
    assert logging.getLogger("pluteus").handlers.count(status.RECENT) == 1


# ---- helpers ----------------------------------------------------------------------------------------------------------------------
def test_addresses_put_tailscale_first_and_leave_out_loopback(monkeypatch):
    routes = {status.TAILSCALE_DNS: "100.101.102.103", "192.0.2.1": "192.168.1.38"}
    monkeypatch.setattr(status, "_route_ip", lambda target: routes[target])
    monkeypatch.setattr("pluteus.share.other_addresses", lambda primary: ["127.0.0.1", "169.254.3.4", "192.168.1.38", "172.16.0.2"])
    assert status.addresses() == [("Tailscale", "100.101.102.103"), ("Local network", "192.168.1.38"), ("Local network", "172.16.0.2")]


def test_kinds():
    assert status.kind_of("100.64.0.1") == "Tailscale" and status.kind_of("100.127.255.254") == "Tailscale"
    assert status.kind_of("192.168.1.2") == "Local network" and status.kind_of("8.8.8.8") == "Public"


def test_qr_code_is_an_svg():
    svg = status.qr_svg("http://old-phone:8080/")
    assert svg.startswith("<svg class='pl-qr'") and "<path d='M" in svg and "old-phone" in svg


def _ptr_answer(query: bytes, name: str) -> bytes:
    qid = query[:2]
    question = query[12:]
    rdata = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    answer = b"\xc0\x0c" + struct.pack(">HHIH", 12, 1, 60, len(rdata)) + rdata          # the name points back at the question
    return qid + struct.pack(">HHHHH", 0x8180, 1, 1, 0, 0) + question + answer


def test_reverse_name_reads_a_ptr_answer():
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    seen = []

    def answer():
        data, peer = server.recvfrom(1500)
        seen.append(data)
        server.sendto(_ptr_answer(data, "old-phone.tail1234.ts.net"), peer)
    t = threading.Thread(target=answer, daemon=True)
    t.start()
    try:
        assert status.reverse_name("100.101.102.103", server="127.0.0.1", port=port) == "old-phone.tail1234.ts.net"
    finally:
        t.join(2)
        server.close()
    assert b"\x03103\x03102\x03101\x03100\x07in-addr\x04arpa\x00" in seen[0]


def test_reverse_name_gives_up_quietly():
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))                       # never answers
    try:
        assert status.reverse_name("100.101.102.103", server="127.0.0.1", port=server.getsockname()[1], timeout=0.2) == ""
    finally:
        server.close()


def test_tailscale_name_is_the_short_name_and_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(status, "_names", {})
    monkeypatch.setattr(status, "reverse_name", lambda ip: calls.append(ip) or "old-phone.tail1234.ts.net")
    assert status.tailscale_name("100.1.2.3") == "old-phone" and status.tailscale_name("100.1.2.3") == "old-phone"
    assert calls == ["100.1.2.3"]
