"""The receiving side of a link: this server's outgoing calls to another pluteus server's /link/v1 API (docs/ROADMAP.md, item 7).

An invite is what the sharing server's admin page shows once: `pluteus-link:<address>/<code>`. The address is typed by an administrator, so the
only rule is the owner's (card 107B): a private address (a home network, Tailscale ...) is used as it is, plain http included; a public
address only over https, with the certificate checked against the name. A redirect is never followed.

send() (a small JSON answer) and stream() (a file, read piece by piece) are the two places that open a connection, so the tests of two servers
in one process replace just those two functions.
"""
from __future__ import annotations

import contextlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

PREFIX = "pluteus-link:"
TIMEOUT = 10.0                      # seconds without a single byte
DEADLINE = 30.0                     # seconds for a whole small answer, or for a file to start
MIN_SPEED = 1024                    # bytes a second: a file that comes slower than this for DEADLINE seconds of waiting is given up
MAX_ANSWER = 4 * 1024 * 1024        # a folder page of 200 books with their details is well over 64 KB
CHUNK = 64 * 1024
_CODE = re.compile(r"[A-Za-z0-9_-]{8,100}")
_KEY = re.compile(r"plk_[A-Za-z0-9_-]{8,100}")          # it goes into a header: nothing else, and above all no line break


class LinkError(Exception):
    """The reason, in words for the administrator, why the link could not be made."""


def parse_invite(text: str) -> tuple:
    """(address, host, code) of a pasted invite, or LinkError."""
    text = (text or "").strip()
    if not text.startswith(PREFIX):
        raise LinkError("That is not an invite. An invite starts with %s" % PREFIX)
    address, _, code = text[len(PREFIX):].rpartition("/")
    try:
        host = urlsplit(address).hostname
    except ValueError:
        host = None
    if not host or not _CODE.fullmatch(code):
        raise LinkError("That invite is not complete. It looks like %shttp://home:8080/pli_..." % PREFIX)
    return address, host, code


def check_address(address: str) -> tuple:
    """(scheme, host, port, path in front of /link/v1) of a linked server's address, or LinkError when it may not be used."""
    try:
        parts = urlsplit(address)
        scheme, host, port = parts.scheme, parts.hostname, parts.port
    except ValueError:
        raise LinkError("That is not a web address.")
    if scheme not in ("http", "https") or not host or parts.username or parts.password or parts.query or parts.fragment:
        raise LinkError("That is not a plain web address (http:// or https://, a host name, perhaps a port).")
    port = port or (443 if scheme == "https" else 80)
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise LinkError("The name %s is not known from this server." % host)
    for _, _, _, _, sockaddr in found:
        try:
            private = not ipaddress.ip_address(sockaddr[0]).is_global
        except ValueError:
            private = False                                   # anything odd counts as public: the stricter rule
        if not private and scheme != "https":
            raise LinkError("%s is a public address. Over the internet a link needs https (an address that starts with https://); "
                            "plain http is only for a home network or Tailscale." % host)
    return scheme, host, port, parts.path.rstrip("/")


def _connect(address: str) -> tuple:
    """(connection, host, path in front of /link/v1) for a linked server's address; nothing is sent yet."""
    scheme, host, port, base = check_address(address)
    if scheme == "https":
        return http.client.HTTPSConnection(host, port, timeout=TIMEOUT, context=ssl.create_default_context()), host, base
    return http.client.HTTPConnection(host, port, timeout=TIMEOUT), host, base


@contextlib.contextmanager
def _in_time(connection: http.client.HTTPConnection) -> Iterator[None]:
    """Connects, and hangs up when what is done inside takes longer than DEADLINE. The socket's own timeout starts again at every byte, so a
    server that sends one now and then would never reach it."""
    connection.connect()
    sock, late = connection.sock, threading.Event()

    def hang_up() -> None:
        late.set()
        with contextlib.suppress(OSError):                      # already closed
            socket.socket.shutdown(sock, socket.SHUT_RDWR)      # not SSLSocket.shutdown: that takes the TLS layer away under the reading thread

    timer = threading.Timer(DEADLINE, hang_up)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
    if late.is_set():
        raise TimeoutError


def _unreachable(error: Exception, host: str) -> LinkError:
    if isinstance(error, ssl.SSLCertVerificationError):
        return LinkError("The certificate of %s is not valid for that name, so it is not trusted." % host)
    return LinkError("%s cannot be reached (%s)." % (host, error.__class__.__name__))


def _reader_header(reader: str) -> dict:
    """The header that tells a trusted link who is reading. A user name may hold any character but a colon, and a header holds ASCII: so the
    name goes percent-encoded (linkapi.py decodes it)."""
    return {"X-Pluteus-Reader": quote(reader, safe="")} if reader else {}


def send(address: str, method: str, path: str, key: str = "", body: dict | None = None, reader: str = "") -> tuple:
    """(status, body bytes) of one call to the server at `address`. reader: the user this call is for, on a trusted link (see _reader_header).
    Raises LinkError when it cannot be made."""
    connection, host, base = _connect(address)
    headers = {"Accept": "application/json", "User-Agent": "pluteus-link/1", **_reader_header(reader)}
    if key:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    try:
        with _in_time(connection):
            connection.request(method, base + path, body=data, headers=headers)
            response = connection.getresponse()
            answer = response.read(MAX_ANSWER + 1)
    except (OSError, http.client.HTTPException) as e:
        raise _unreachable(e, host)
    finally:
        connection.close()
    if len(answer) > MAX_ANSWER:                                # cut-off JSON would only fail later and say nothing
        raise LinkError("%s sent an answer that is too large." % host)
    return response.status, answer


@dataclass
class Stream:
    """An answer whose body is read piece by piece (a file passing through): its status, its headers (names in lower case), the body as an
    iterator of bytes, and close(), which ends the call whether or not the body was read."""
    status: int
    headers: dict
    body: Iterator[bytes]
    close: Callable[[], None]


def stream(address: str, path: str, key: str, headers: dict | None = None, reader: str = "") -> Stream:
    """A GET to the linked server with the body left unread. `headers` are sent as they are (the caller picks which). Raises LinkError."""
    connection, host, base = _connect(address)
    sent = {"Authorization": "Bearer " + key, "User-Agent": "pluteus-link/1", "Accept-Encoding": "identity", **(headers or {}), **_reader_header(reader)}
    try:
        with _in_time(connection):
            connection.request("GET", base + path, headers=sent)
            response = connection.getresponse()
    except (OSError, http.client.HTTPException) as e:
        connection.close()
        raise _unreachable(e, host)

    def pieces():
        waited, size = 0.0, 0                                   # only the time spent on the other server: a slow browser is no reason to stop
        try:
            while True:
                start = time.monotonic()
                piece = response.read1(CHUNK)                   # what has come so far: read() would wait for a full piece, however slowly it comes
                waited, size = waited + time.monotonic() - start, size + len(piece)
                if not piece or (waited > DEADLINE and size < waited * MIN_SPEED):
                    return
                yield piece
        except (OSError, http.client.HTTPException):
            return                                              # the other end dropped: the file ends short, which the client sees
        finally:
            connection.close()
    return Stream(response.status, {k.lower(): v for k, v in response.getheaders()}, pieces(), connection.close)


def accept(address: str, code: str) -> str:
    """Swap an invite's code for the link key at the sharing server. Returns the key; LinkError says in words why not."""
    status, answer = send(address, "POST", "/link/v1/accept", body={"code": code})
    if status in (404, 405):
        raise LinkError("That server does not answer as a Pluteus link server of this version: it may be older or newer than this one.")
    if status == 403:
        raise LinkError("The invite is not valid. It was already used, or it has expired. Make a new one.")
    if status == 429:
        raise LinkError("That server has had too many wrong invites from this address. Wait a few minutes and try again.")
    try:
        key = json.loads(answer)["key"]
    except (ValueError, KeyError, TypeError, RecursionError):
        key = None
    if status != 200 or not isinstance(key, str) or not _KEY.fullmatch(key):
        raise LinkError("That server did not answer like a Pluteus link server (HTTP %d)." % status)
    return key
