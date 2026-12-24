"""The status page (/status): which addresses this server can be reached on, with a QR code for each, and whether it is well.

Meant for a server without a screen of its own, above all an old Android phone running pluteus under Termux: nothing on the
phone says which address to type elsewhere. Opened on the machine itself (http://127.0.0.1:<port>/status) it needs no login;
from anywhere else only a signed-in administrator sees it (the rule is in app.py, see `local_visit`).

It shows the addresses and port with QR codes, the Tailscale name when Tailscale's own resolver knows it, how long the server
has run, the version, each library and whether its folder can be read, and the last lines of the server's log.
"""
from __future__ import annotations

import collections
import ipaddress
import logging
import os
import random
import socket
import struct
import threading
import time
from html import escape

from . import __version__

RECENT_LINES = 20
TAILSCALE_DNS = "100.100.100.100"          # Tailscale's own resolver (MagicDNS), on every device in a tailnet
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
NAME_CACHE_SECONDS = 300


# ---- the last lines of the log ------------------------------------------------------------------------------------------
class RecentLog(logging.Handler):
    """Keeps the last few log lines in memory, so the page can show them however the server was started (a terminal, a
    file it is redirected to, the tray's log file)."""

    def __init__(self, size: int = RECENT_LINES):
        super().__init__(logging.INFO)
        self.lines: collections.deque = collections.deque(maxlen=size)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.lines.append(self.format(record))
        except Exception:                                     # a broken record must never stop the server
            self.handleError(record)


RECENT = RecentLog()
_installed = threading.Lock()


def install_recent_log() -> None:
    """Hang RECENT on pluteus's own loggers (the access log is a child, so it comes along) and uvicorn's, once per process."""
    with _installed:
        for name in ("pluteus", "uvicorn.error"):
            logger = logging.getLogger(name)
            if RECENT not in logger.handlers:
                logger.addHandler(RECENT)


# ---- addresses --------------------------------------------------------------------------------------------------------
def _route_ip(target: str) -> str:
    """The local address the system would send from to reach `target` (no packet is sent), or ''."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((target, 9))
            return s.getsockname()[0]
    except OSError:
        return ""


def _usable(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and not (a.is_loopback or a.is_link_local or a.is_unspecified or a.is_multicast)


def kind_of(ip: str) -> str:
    a = ipaddress.ip_address(ip)
    if a in TAILSCALE_NET:
        return "Tailscale"
    return "Local network" if a.is_private else "Public"


def addresses() -> list:
    """[(kind, ip)]: the addresses other devices may use, Tailscale first, then the local network, then the rest."""
    from .share import other_addresses
    found = [_route_ip(TAILSCALE_DNS), _route_ip("192.0.2.1")]     # Tailscale's route (when it is up), then the default route
    found += other_addresses("")
    seen, out = set(), []
    for ip in found:
        if ip and ip not in seen and _usable(ip):
            seen.add(ip)
            out.append((kind_of(ip), ip))
    order = {"Tailscale": 0, "Local network": 1, "Public": 2}
    return sorted(out, key=lambda pair: order[pair[0]])


def _dns_name(data: bytes, offset: int, depth: int = 0) -> tuple:
    """(name, next offset) from a DNS message, following compression pointers."""
    parts, jumped, end = [], False, offset
    while depth < 20:
        length = data[offset]
        if length & 0xC0 == 0xC0:
            pointer = struct.unpack(">H", data[offset:offset + 2])[0] & 0x3FFF
            if not jumped:
                end = offset + 2
            jumped, offset, depth = True, pointer, depth + 1
            continue
        if length == 0:
            if not jumped:
                end = offset + 1
            break
        parts.append(data[offset + 1:offset + 1 + length].decode("ascii", "replace"))
        offset += 1 + length
    return ".".join(parts), end


def reverse_name(ip: str, server: str = TAILSCALE_DNS, timeout: float = 1.0, port: int = 53) -> str:
    """The PTR name of `ip` from `server` (Tailscale's resolver knows every machine in the tailnet), or ''. Asked directly over
    UDP, because Termux's own resolver does not go through Android's (and so never reaches MagicDNS)."""
    try:
        query_id = random.randrange(1 << 16)
        qname = b"".join(bytes([len(p)]) + p.encode() for p in reversed(ip.split("."))) + b"\x07in-addr\x04arpa\x00"
        packet = struct.pack(">HHHHHH", query_id, 0x0100, 1, 0, 0, 0) + qname + struct.pack(">HH", 12, 1)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            s.sendto(packet, (server, port))
            data = s.recv(1500)
        rid, flags, qd, an = struct.unpack(">HHHH", data[:8])
        if rid != query_id or flags & 0x000F or not an:
            return ""
        offset = 12
        for _ in range(qd):
            _, offset = _dns_name(data, offset)
            offset += 4
        for _ in range(an):
            _, offset = _dns_name(data, offset)
            rtype, _, _, rdlength = struct.unpack(">HHIH", data[offset:offset + 10])
            offset += 10
            if rtype == 12:
                return _dns_name(data, offset)[0].rstrip(".")
            offset += rdlength
    except (OSError, ValueError, IndexError, struct.error):
        pass
    return ""


_names: dict = {}


def tailscale_name(ip: str) -> str:
    """The machine's short Tailscale name (old-phone from old-phone.tail1234.ts.net), cached for a few minutes; '' if unknown."""
    hit = _names.get(ip)
    if hit and time.monotonic() - hit[0] < NAME_CACHE_SECONDS:
        return hit[1]
    full = reverse_name(ip)
    short = full.split(".")[0] if full else ""
    _names[ip] = (time.monotonic(), short)
    return short


# ---- QR code ----------------------------------------------------------------------------------------------------------
def qr_svg(text: str, size: int = 168) -> str:
    """The text as an inline SVG QR code (black on white, with a quiet border), or '' when qrcodegen is missing."""
    try:
        from qrcodegen import QrCode
    except ImportError:
        return ""
    qr = QrCode.encode_text(text, QrCode.Ecc.MEDIUM)
    n, border = qr.get_size(), 3
    cells = "".join("M%d %dh1v1h-1z" % (x + border, y + border) for y in range(n) for x in range(n) if qr.get_module(x, y))
    full = n + 2 * border
    return ("<svg class='pl-qr' xmlns='http://www.w3.org/2000/svg' viewBox='0 0 %d %d' width='%d' height='%d' role='img' "
            "aria-label='QR code for %s' shape-rendering='crispEdges'><rect width='100%%' height='100%%' fill='#fff'/>"
            "<path d='%s' fill='#000'/></svg>" % (full, full, size, size, escape(text), cells))


# ---- the libraries --------------------------------------------------------------------------------------------------------
def library_state(roots) -> list:
    """[{name, ok, empty}] for each library: can its folder be listed right now?"""
    from .fs import longpath
    out = []
    for r in roots:
        ok, empty = False, False
        try:
            with os.scandir(longpath(r.path)) as it:
                empty = next(it, None) is None
            ok = True
        except OSError:
            pass
        out.append({"name": r.name, "ok": ok, "empty": empty})
    return out


# ---- the page -----------------------------------------------------------------------------------------------------------
def collect(cfg, roots, started: float) -> dict:
    port = cfg.site_port or cfg.port
    everywhere = cfg.host in ("", "0.0.0.0", "::")
    found = []
    for kind, ip in addresses():
        if not everywhere and ip != cfg.host:              # the server does not listen on this one
            continue
        name = tailscale_name(ip) if kind == "Tailscale" else ""
        found.append({"kind": kind, "ip": ip, "name": name,
                      "url": "http://%s:%d%s/" % (ip, port, cfg.base_path),
                      "name_url": "http://%s:%d%s/" % (name, port, cfg.base_path) if name else ""})
    return {"version": __version__, "port": port, "uptime": time.time() - started, "started": started,
            "only_host": "" if everywhere else cfg.host, "addresses": found, "libraries": library_state(roots), "log": list(RECENT.lines)}


STYLE = ("<style>.pl-status-addr{display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start}"
         ".pl-status-addr figure{margin:0;text-align:center}.pl-status-addr figcaption{margin-top:6px;font-size:1.05em}"
         ".pl-qr{display:block;border-radius:6px}.pl-status-log{white-space:pre-wrap;word-break:break-word;font-size:.85em;"
         "max-height:28em;overflow:auto}.pl-status-big{font-size:1.3em;font-weight:600;word-break:break-all}</style>")


def render(ctx, d: dict) -> str:
    from .adminweb import _box, _light, _table, duration
    from .web import layout
    cards = []
    for a in d["addresses"]:
        url = a["name_url"] or a["url"]
        extra = "<br><span class='pl-muted'>%s</span>" % escape(a["url"]) if a["name_url"] else ""
        cards.append("<figure>%s<figcaption><b>%s</b><br><a class='pl-status-big' href='%s'>%s</a>%s</figcaption></figure>"
                     % (qr_svg(url), escape(a["kind"]), escape(url), escape(url), extra))
    if cards:
        where, hint = "<div class='pl-status-addr'>%s</div>" % "".join(cards), "Scan a code with another device, or type the address there."
    elif d["only_host"]:
        where = "<p>%s</p>" % _light("warn", "Other devices cannot connect directly: the server listens only on %s." % d["only_host"])
        hint = ("To let them in, set host = &quot;0.0.0.0&quot; in config.toml and restart Pluteus. Behind a reverse proxy, use the "
                "proxy's address.")
    else:
        where, hint = "<p>%s</p>" % _light("bad", "No network address found: is Wi-Fi on?"), ""
    where += "<p class='pl-muted'>Port %d. %s</p>" % (d["port"], hint)
    libs = _table(["Library", "Folder"], [[escape(r["name"]),
                                          _light("bad", "cannot be read") if not r["ok"] else
                                          _light("warn", "empty") if r["empty"] else _light("ok", "ok")] for r in d["libraries"]],
                  "No libraries yet.")
    server = "<p>%s &middot; pluteus %s &middot; running for %s, since %s</p>" % (
        _light("ok", "Running"), escape(d["version"]), duration(d["uptime"]),
        escape(time.strftime("%Y-%m-%d %H:%M", time.localtime(d["started"]))))
    log = ("<pre class='pl-status-log'>%s</pre>" % escape("\n".join(d["log"])) if d["log"]
           else "<p class='pl-muted'>Nothing logged since the start.</p>")
    body = ("<main class='pl-main pl-admin'><h1>Pluteus status</h1>%s%s%s%s"
            "<p class='pl-muted pl-foot'>This page opens without a login only on the machine itself; elsewhere only an "
            "administrator sees it.</p></main>"
            % (_box("Connect from another device", where), _box("Server", server), _box("Libraries", libs),
               _box("Last %d lines of the log" % RECENT_LINES, log)))
    return layout("Pluteus status", STYLE + body, ctx, bar=False)
