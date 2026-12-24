"""The receiving side of a link: this server's outgoing calls to another pluteus server's /link/v1 API (docs/ROADMAP.md, item 7).

An invite is what the sharing server's admin page shows once: `pluteus-link:<address>/<code>`. The address is typed by an administrator, so the
only rule is the owner's (card 107B): a private address (a home network, Tailscale ...) is used as it is, plain http included; a public
address only over https, with the certificate checked against the name. A redirect is never followed.

send() is the one place that opens a connection, so the tests of two servers in one process replace just that function.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import re
import socket
import ssl
from urllib.parse import urlsplit

PREFIX = "pluteus-link:"
TIMEOUT = 10.0
MAX_ANSWER = 65536
_CODE = re.compile(r"[A-Za-z0-9_-]{8,100}")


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


def send(address: str, method: str, path: str, key: str = "", body: dict | None = None) -> tuple:
    """(status, body bytes) of one call to the server at `address`. Raises LinkError when it cannot be made."""
    scheme, host, port, base = check_address(address)
    headers = {"Accept": "application/json", "User-Agent": "pluteus-link/1"}
    if key:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    if scheme == "https":
        connection = http.client.HTTPSConnection(host, port, timeout=TIMEOUT, context=ssl.create_default_context())
    else:
        connection = http.client.HTTPConnection(host, port, timeout=TIMEOUT)
    try:
        connection.request(method, base + path, body=data, headers=headers)
        response = connection.getresponse()
        return response.status, response.read(MAX_ANSWER)
    except ssl.SSLCertVerificationError:
        raise LinkError("The certificate of %s is not valid for that name, so it is not trusted." % host)
    except (OSError, http.client.HTTPException) as e:
        raise LinkError("%s cannot be reached (%s)." % (host, e.__class__.__name__))
    finally:
        connection.close()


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
    except (ValueError, KeyError, TypeError):
        key = None
    if status != 200 or not isinstance(key, str) or not key.startswith("plk_"):
        raise LinkError("That server did not answer like a Pluteus link server (HTTP %d)." % status)
    return key
