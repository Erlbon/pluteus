"""The Starlette application: routes, identity (session cookie or HTTP Basic), error mapping.

Who is asking is decided in this order: a valid session cookie (browser), HTTP Basic credentials (reader
apps), then the optional anonymous user. Browsers without a login are redirected to /login; reader apps and
API calls get a plain 401 so they can show their own login prompt.
"""
from __future__ import annotations

import asyncio
import contextvars
import errno
import functools
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
import time
from types import SimpleNamespace
from pathlib import Path
from html import escape as escape_attr
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit

from python_multipart.exceptions import MultipartParseError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import (FileResponse, HTMLResponse, JSONResponse, PlainTextResponse,
                                 RedirectResponse, Response, StreamingResponse)
from starlette.routing import Route

from . import aboutfiles, cast, castdevices, cbz, debuglog, ereader, fetchimage, keypath, kinds, m3uimport, markdown, mediainfo, notes, officedoc, officesheet, opds, opds2, radio, relay, stationsave, streams, subtitles, tabular, thumbs, textview, uploads, vault, web, ziputil
from . import status as statuspage
from .auth import Authenticator
from .bodies import read_limited
from .cbz import CbzError
from .config import MIME_TYPES, UPLOADS_ROOT, Config
from .fs import SORTS, Library, NotFound, PathError, Unavailable, clamp_time, longpath, sort_entries
from .logingate import LoginGate
from .meta import MetaCache, MetaService
from .ratelimit import FailureLimiter
from .reload import UsersReloader
from .sessions import COOKIE, DEVICE_COOKIE, DEVICE_DAYS, SessionManager
from .state import StateDB, passing_by
from .themes import DEFAULT, Themes
from .urls import Urls, with_page

log = logging.getLogger("pluteus")
STATIC_DIR = Path(__file__).resolve().parent / "static"
LOGO_UPLOAD_MAX = 1_500_000          # the largest picture accepted for a station logo (bytes)
LOGO_UPLOAD_SIDE = 512              # it is made no larger than this many pixels wide or tall
LOGIN_FORM_COOKIE = "pluteus_login_form"   # the login form's token (see login_page_response)
_PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "forwarded", "via")
_PLAIN_HOST = re.compile(r"[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\]")       # a host name or address, nothing that could break out of a link
current_admin_link: contextvars.ContextVar = contextvars.ContextVar("current_admin_link", default="")   # set per request
# What the Android share sheet may hand over. Explicit types and extensions, not "*/*": some Chrome versions refuse to build the
# installed app (WebAPK) from a share target that accepts everything.
SHARE_ACCEPT = ["image/*", "video/*", "audio/*", "text/*", "application/*", ".epub", ".cbz", ".cbr", ".cb7", ".cbt", ".m4b"]
SERVICE_WORKER = chr(10).join([
    "// pluteus: does nothing but make the site installable as an app. No caching; every request goes to the network as usual.",
    "self.addEventListener('install', function () { self.skipWaiting(); });",
    "self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });",
    "self.addEventListener('fetch', function () { /* no respondWith: the browser handles the request itself */ });",
    ""])
STATIC_ALLOWED ={".css", ".js", ".mjs", ".svg", ".png", ".ico", ".woff2", ".webmanifest", ".pfb", ".ttf", ".wasm"}
# Browsers refuse an ES module that is not served as JavaScript, and WebAssembly only compiles when it is served as
# application/wasm; mimetypes knows neither everywhere.
STATIC_TYPES = {".mjs": "text/javascript", ".pfb": "application/octet-stream", ".wasm": "application/wasm"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "PROPFIND"}       # PROPFIND (WebDAV) only reads
CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline' blob:; img-src 'self' data: blob:; "
       "font-src 'self' data: blob:; connect-src 'self'; frame-src 'self' blob:; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'self'")
# the radio page plays streams from other servers (the addresses come from files in the library), so only it may load media from anywhere
RADIO_CSP = CSP.replace("default-src 'self';", "default-src 'self'; media-src 'self' http: https:;", 1)
# the live-channel page also fetches the stream itself (hls.js, no worker) and plays it from a media source
IPTV_CSP = (RADIO_CSP.replace("media-src 'self' http: https:;", "media-src 'self' blob: http: https:;", 1)
            .replace("connect-src 'self';", "connect-src 'self' http: https:;", 1))
NO_CACHE = {"Cache-Control": "no-cache"}
# what a browser would run or apply if a page pointed a <script> or <link> at it: downloads of these go out as plain bytes
_ACTIVE_TYPES = {"text/javascript", "application/javascript", "application/x-javascript", "application/ecmascript", "text/ecmascript",
                 "text/css", "application/wasm", "text/html", "application/xhtml+xml", "image/svg+xml", "text/xml", "application/xml"}
NO_SHUFFLE_MARKERS = (".noshuffle", "noshuffle", "noshuffle.txt")      # an empty file with one of these names keeps a folder out of Shuffle


# An OSError that means "the share or drive is away for the moment" (answered 503, try again); every other one is a real failure (500).
_OFFLINE_ERRNOS = {getattr(errno, name) for name in ("EIO", "ENETDOWN", "ENETUNREACH", "ENETRESET", "EHOSTDOWN", "EHOSTUNREACH",
                                                     "ETIMEDOUT", "ESTALE", "ENODEV", "ENXIO", "ENOTCONN") if hasattr(errno, name)}
_OFFLINE_WINERRORS = {21, 51, 53, 55, 59, 64, 67, 121, 1231, 1232}      # device not ready, network path/name gone, timeouts
_SECRET_QUERY = {"p", "apikey", "t", "s", "password", "token", "key", "secret"}
access_log = logging.getLogger("pluteus.access")
MAX_OFFICE_BYTES = 64 * 1024 * 1024     # a Word, PowerPoint or Excel file bigger than this is a download only (it is read whole to be shown)
_LOG_UNSAFE = re.compile(r'[\x00-\x1f\x7f"\u0085  ]')      # control characters, line separators and the quote the line is wrapped in


def _logged_target(scope) -> str:
    """The request line for the access log with every secret removed: Subsonic apps send p= (the key, or even the password),
    apiKey=, t= and s= in the address, and /join/TOKEN is a one-time access link."""
    path = keypath.masked(scope.get("path", ""))                 # /k/<app key>/opds: the key in an address
    if "/join/" in path:
        path = path.split("/join/")[0] + "/join/***"
    query = scope.get("query_string", b"").decode("latin-1")
    if query:
        shown = []
        for pair in query.split("&"):
            name, sep, value = pair.partition("=")
            shown.append(name + sep + ("***" if sep and name.lower() in _SECRET_QUERY else value))
        path += "?" + "&".join(shown)
    # The path arrives percent-DECODED: a %0A in the address must not start a new (invented) line in the log.
    return _LOG_UNSAFE.sub(lambda m: "%%%02X" % ord(m.group()), path)


class AccessLog:
    """One line per request (client, request, status) with secrets removed; replaces uvicorn's own access log, which prints the
    full query string."""

    def __init__(self, app, debug=None):
        self.app = app
        self.debug = debug                            # debuglog.DebugLog, or None

    def debug_entry(self, scope, status: int, note: dict) -> dict:
        """The fields of one request for the debug log: names and kinds, never values of passwords, keys, cookies or query parameters."""
        headers = {}
        for key, value in scope.get("headers", ()):
            headers.setdefault(key.decode("latin-1").lower(), value.decode("latin-1"))
        client = scope.get("client")
        query = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
        target = keypath.masked(scope.get("raw_path", b"").decode("latin-1").split("?", 1)[0] or scope.get("path", ""))
        if query:
            target += "?" + "&".join(sorted({k[:30] for k, _ in query})[:10]) + " (names only)"
        forwarded = ", ".join("%s=%s" % (k[2:], headers[k][:60]) for k in ("x-forwarded-for", "x-forwarded-proto", "x-forwarded-host") if k in headers)
        cookies = ", ".join(sorted({c.split("=", 1)[0].strip()[:20] for c in headers.get("cookie", "").split(";") if "=" in c})[:6])
        scheme = headers.get("authorization", "").split(" ", 1)[0][:12]
        names = ", ".join(sorted(h for h in headers if h not in ("host", "user-agent", "accept", "cookie", "authorization"))[:14])
        return {"headers": names, "method": scope.get("method", "-"), "target": target[:200], "status": status, "client": client[0] if client else "-",
                "forwarded": forwarded, "agent": headers.get("user-agent", "")[:120], "accept": headers.get("accept", "")[:80],
                "login": note.get("login") or (("%s header (not checked)" % scheme) if scheme else ""),
                "cookies": cookies, "note": note.get("note", "")}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        status = [0]
        started = time.monotonic()
        sent = {"bytes": 0, "type": "", "length": ""}
        note: dict = {}
        scope["pluteus_debug"] = note                 # resolve() adds what it learned about the login; read when the response is done

        async def wrapped(message):
            if message["type"] == "http.response.start":
                status[0] = message["status"]
                for key, value in message.get("headers", ()):
                    name = key.decode("latin-1").lower()
                    if name == "content-type":
                        sent["type"] = value.decode("latin-1")[:60]
                    elif name == "content-length":
                        sent["length"] = value.decode("latin-1")[:12]
            elif message["type"] == "http.response.body":
                sent["bytes"] += len(message.get("body", b""))
            await send(message)
        try:
            await self.app(scope, receive, wrapped)
        finally:
            client = scope.get("client")
            access_log.info('%s - "%s %s" %s', client[0] if client else "-", scope.get("method", "-"), _logged_target(scope), status[0])
            if self.debug is not None and self.debug.active():
                entry = self.debug_entry(scope, status[0], note)
                entry["took"] = "%.2f s" % (time.monotonic() - started)
                entry["answer"] = "%s, %d bytes sent%s" % (sent["type"] or "no content type", sent["bytes"],
                                                           (" (declared %s)" % sent["length"]) if sent["length"] else "")
                entry["http"] = scope.get("http_version", "")
                self.debug.record(entry)


def csp_for_page() -> str:
    """The content policy of a page. An administrator who is shown the Admin link also lets the page ask that one address whether it
    is reachable (adminlink.js); nothing else may be fetched from another origin."""
    link = current_admin_link.get()
    if link:
        parts = urlsplit(link)
        if parts.scheme in ("http", "https") and parts.netloc:
            return CSP.replace("connect-src 'self';", "connect-src 'self' %s://%s;" % (parts.scheme, parts.netloc), 1)
    return CSP


class SecurityHeaders:
    """Adds the same hardening headers to every response without buffering it (downloads stream)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("Referrer-Policy", "same-origin")
                headers.setdefault("X-Frame-Options", "SAMEORIGIN")
                if headers.get("content-type", "").startswith("text/html"):
                    headers.setdefault("Content-Security-Policy", csp_for_page())
            await send(message)

        await self.app(scope, receive, wrapped)


class Reload:
    """Picks up changed users (config.toml edited by hand, the command line or the admin page) before ANY request is answered: the
    login form, Subsonic, KOReader sync and the address-key route log people in without passing through resolve(), and a removed
    user or a changed password must stop working there too. The check itself is one stat() at most every few seconds."""

    def __init__(self, app, reloader=None):
        self.app, self.reloader = app, reloader

    async def __call__(self, scope, receive, send):
        if self.reloader is not None and scope["type"] == "http":
            self.reloader.maybe_reload()
        await self.app(scope, receive, send)


class StripBase:
    """Serve under a URL prefix whether the reverse proxy removes it or not: a request that still carries the
    prefix has it taken off, so routes always see plain paths and every link we emit carries the prefix."""

    def __init__(self, app, base: str):
        self.app, self.base = app, base
        self.state = app.state

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and self.base:
            path = scope.get("path", "")
            if path == self.base or path.startswith(self.base + "/"):
                scope = dict(scope)
                scope["path"] = path[len(self.base):] or "/"
                raw = scope.get("raw_path")
                if raw and raw.startswith(self.base.encode()):
                    scope["raw_path"] = raw[len(self.base):] or b"/"
        await self.app(scope, receive, send)


def _parts(path: str) -> tuple:
    path = path.rstrip("/")
    return tuple(path.split("/")) if path else ()


def _page_number(request: Request) -> int:
    try:
        return int(request.query_params.get("page", "1"))
    except ValueError:
        return 1


def _safe_next(target: str, base: str, fallback: str) -> str:
    """Only a path on this server may be used as a post-login destination (no open redirects)."""
    if (not target or not target.startswith("/") or target.startswith("//") or "\\" in target
            or "\r" in target or "\n" in target):
        return fallback
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc:
        return fallback
    if base and not (target == base or target.startswith(base + "/")):
        return fallback
    return target


def not_modified(request: Request, etag: str) -> bool:
    """True when the client says it already has this version (If-None-Match). The header may list several tags, and a proxy that
    compresses the answer marks ours weak (W/"..."): both still mean "the same file"."""
    sent = request.headers.get("if-none-match", "")
    if not sent:
        return False
    tags = {t.strip().removeprefix("W/") for t in sent.split(",")}
    return etag in tags or "*" in tags


def file_etag(info) -> str:
    """The version tag of a library file as it is on disk: it changes when the size or the date does."""
    return '"%s"' % hashlib.md5(("%s-%s" % (info.size, info.mtime)).encode(), usedforsecurity=False).hexdigest()


def too_big(request: Request, limit: int) -> bool:
    """True when the client announces a body above `limit` bytes, before any of it is read into memory."""
    try:
        return int(request.headers.get("content-length", "0")) > limit
    except ValueError:
        return True


def _form(body: bytes) -> dict:
    """application/x-www-form-urlencoded -> {name: first value}. Bounded; no multipart dependency."""
    if len(body) > 16384:
        return {}
    return {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True).items()}


def _host_name_without_port(host: str) -> str:
    """'name' for a Host value that carries no port ('name', '[::1]'), else '' (a Host with a port never matches another port)."""
    try:
        parts = urlsplit("//" + host)
        return (parts.hostname or "").lower() if parts.port is None else ""
    except ValueError:
        return ""


def create_app(cfg: Config, config_path: str | None = None, reload_interval: float = 2.0) -> Starlette:
    lib = Library(cfg)
    statuspage.install_recent_log()                  # the status page shows the last lines of the log
    meta = MetaService(MetaCache(cfg.cache_dir or cfg.data_dir), enabled=cfg.metadata)
    state = StateDB(cfg.data_dir)
    auth = Authenticator(cfg.users, cfg.auth_cache_seconds, appkeys=state.get_appkey)
    sessions = SessionManager(state, cfg.session_days)
    limiter = FailureLimiter()
    login_gate = LoginGate()
    themes = Themes(cfg.themes_dir)
    reloader = UsersReloader(config_path, auth, reload_interval, on_config=lambda c: lib.set_roots(c.roots, c.subsonic_uploads),
                              on_removed=state.purge_user) if config_path else None
    urls = Urls(cfg.base_path)
    thumb_cache = thumbs.ThumbCache(cfg.cache_dir or cfg.data_dir)
    thumb_gate = threading.BoundedSemaphore(3)       # inside the worker: never more than three pictures decoded at once, whoever asks
    thumb_turns = asyncio.Semaphore(3)               # in front of it, on the event loop: those who wait hold no worker thread
    fetch_slots: dict = {}                           # user name -> asyncio.Semaphore (see fetch_turn); one per user, so it stays small
    upload_locks: dict = {}                          # user name -> asyncio.Lock (see upload_turn)
    backup_dir = os.path.join(cfg.data_dir, "backups") if cfg.data_dir else ""
    housekeeping_due = [0.0]
    # Only the realm: some reader apps parse the challenge themselves and give up on the optional charset part (RFC 7617), and then never send
    # a login. Every browser and app sends UTF-8 anyway, and the Latin-1 of older apps is read as well (auth.parse_basic).
    challenge = {"WWW-Authenticate": 'Basic realm="%s"' % cfg.realm}
    cookie_path = cfg.base_path or "/"

    # ---- identity ---------------------------------------------------------------
    def client_ip(request: Request) -> str:
        if cfg.trust_proxy:
            forwarded = request.headers.get("x-forwarded-for", "")
            if forwarded:
                # The LAST entry is the one our own proxy appended; earlier ones are whatever the client claimed.
                return forwarded.split(",")[-1].strip()
        return request.client.host if request.client else "?"

    def limiter_ip(request: Request) -> str:
        """The address the login throttle counts against. Behind a proxy that hides the real client (Docker Desktop
        makes every visitor look like one private address), counting by address would let a few bad guesses from
        anywhere lock EVERYONE out, so a private address from a trusted proxy is not counted; the per-name limit
        still protects every account."""
        ip = client_ip(request)
        if cfg.trust_proxy:
            try:
                if not ipaddress.ip_address(ip).is_global:
                    return ""
            except ValueError:
                return ""
        return ip

    def cookie_secure(request: Request) -> bool:
        if cfg.cookie_secure != "auto":
            return cfg.cookie_secure == "always"
        scheme = request.url.scheme
        if cfg.trust_proxy:
            scheme = request.headers.get("x-forwarded-proto", scheme).split(",")[0].strip()
        return scheme == "https"

    def csrf_ok(request: Request) -> bool:
        """State-changing requests must come from this site (Origin, else Referer, must match Host)."""
        if request.method in SAFE_METHODS:
            return True
        origin = request.headers.get("origin") or request.headers.get("referer") or ""
        if not origin:
            return False
        accepted = {request.headers.get("host", "").lower(), *cfg.allowed_hosts}
        if cfg.trust_proxy:                       # a proxy that rewrote Host says what the browser really used
            accepted.add(request.headers.get("x-forwarded-host", "").split(",")[0].strip().lower())
        accepted.discard("")
        sent = urlsplit(origin)
        if sent.netloc.lower() in accepted:
            return True
        # Some proxies pass Host on without the port the browser used (https://name:8443 arrives as Host: name). A Host with no
        # port therefore accepts the same name on any port; a Host that carries a port must still match it exactly.
        try:
            name = (sent.hostname or "").lower()
        except ValueError:
            return False
        return bool(name) and any(_host_name_without_port(h) == name for h in accepted)

    def device_state(request: Request, username: str):
        """(known, device id, last address): has this browser logged in as `username` before (it still has its device
        cookie and the password has not changed since)? Known devices are not stopped by a lock on the account."""
        found = sessions.device_for(request.cookies.get(DEVICE_COOKIE), username, auth.users)
        return (True, found[0], found[1]) if found else (False, "", "")

    def note_failure(name: str, ip: str, device_id: str, known: bool) -> None:
        seconds, number = limiter.failure(name, ip, device=device_id, known=known)
        if seconds:                                    # one line per new lock, so a guessing attack is visible in the log
            log.warning("login for %r is locked for %d s after repeated wrong passwords (lock number %d)",
                        (name or "")[:40], seconds, number)

    def refusal_reason(creds, length: bool = True) -> str:
        """Why a Basic login was refused, with hints about the usual reader-app slips (never the password itself). How LONG the password
        was is for the debug log only (length=True): the normal log keeps the slips (a space around it, an empty one) but never a count,
        which would tell a reader of the log roughly how long the real password is when the owner mistypes it."""
        if creds is None:
            return "the Authorization header could not be read"
        name, password = creds
        if auth.canonical_name(name) not in auth.users:
            near = [n for n in auth.users if n.lower() == name.strip().lower()]
            return "no such user" + (" (a name that differs only in letter case matches more than one user)" if len(near) > 1 else "")
        hints = []
        if password != password.strip():
            hints.append("the password has a space or line break at the start or end")
        if name != name.strip():
            hints.append("the name has a space around it")
        if not password:
            hints.append("the password is empty")
        if length:
            hints.insert(0, "%d characters" % len(password))
        return "wrong password" + (" (%s)" % "; ".join(hints) if hints else "")

    def mark(request: Request, text: str, key: str = "login") -> None:
        """Tell the debug log (when it is on) what happened to this request's login."""
        if debug.active():
            holder = request.scope.get("pluteus_debug")
            if holder is not None:
                holder[key] = (holder.get(key, "") + " " + text).strip()

    def describe_login(creds) -> str:
        if creds is None:
            return "Basic header that could not be read"
        name, password = creds
        who = "exactly" if name in auth.users else ("ignoring case and spaces" if auth.canonical_name(name) in auth.users else "no such user")
        return "Basic, name %d characters (matches a user: %s), password %d characters" % (len(name), who, len(password))

    async def resolve(request: Request):
        """(user or None, seconds to wait when throttled). Password hashing and the hourly housekeeping run on
        worker threads, never on the event loop. (Changed users are picked up before this, for every request: see Reload.)"""
        now = time.monotonic()
        if now >= housekeeping_due[0]:
            housekeeping_due[0] = now + 3600
            await run_in_threadpool(state.housekeeping, backup_dir)
            await run_in_threadpool(state.purge_appkeys, set(auth.users))
        user = sessions.user_for(request.cookies.get(COOKIE), auth.users)
        if user:
            mark(request, "session cookie accepted for the signed-in user")
            return user, 0
        header = request.headers.get("authorization")
        if header:
            user = auth.cached_user(header)
            if user:
                mark(request, "Basic login accepted (checked a moment ago)")
                return user, 0
            if auth.known_bad(header):                  # the same wrong credentials again: no hashing, no new strike
                mark(request, "Basic login refused: exactly these credentials failed a moment ago")
                return None, 0
            creds = auth.parse_basic(header)
            mark(request, describe_login(creds) + ".")
            name, ip = (auth.canonical_name(creds[0]) if creds else ""), limiter_ip(request)       # the throttle counts the user a login means, however it is spelled
            # The app key first: it is no guess at a password, so a lock on the name does not stop it and it does not lift one either.
            user = await run_in_threadpool(auth.key_user, header)
            if user:
                mark(request, "Accepted as %r (app key)." % user.name)
                return user, 0
            known, device_id, _ = device_state(request, name)
            async with login_gate.turn(name):           # one check at a time per name: the throttle is read AFTER the checks before this one
                user = auth.cached_user(header)
                if user:
                    mark(request, "Basic login accepted (checked a moment ago)")
                    return user, 0
                if auth.known_bad(header):
                    mark(request, "Basic login refused: exactly these credentials failed a moment ago")
                    return None, 0
                wait = limiter.wait_seconds(name, ip, device=device_id, known=known)
                if wait:
                    # Locked for strangers. Credentials that were verified earlier (a reader app that has logged in before)
                    # still work: only someone who already knows the password can send them.
                    trusted = auth.trusted_user(header)
                    mark(request, "Locked for %d s for a new device%s." % (wait, "; accepted because these credentials were verified earlier" if trusted else ""))
                    return (trusted, 0) if trusted else (None, wait)
                user = await run_in_threadpool(auth.authenticate, header)
                if user:
                    if not user.read_only:              # only a proven password clears the name's failures and locks
                        limiter.success(name, device_id)
                    mark(request, "Accepted as %r." % user.name)
                    return user, 0
                note_failure(name, ip, device_id, known)
            mark(request, "Refused: " + refusal_reason(creds) + ".")          # the debug log (off unless asked for) gets the hints
            log.warning("login refused for %r from %s: %s", (name or "")[:40], ip, refusal_reason(creds, length=False))
            return None, 0
        if cfg.anonymous_user:
            return auth.users.get(cfg.anonymous_user), 0
        return None, 0

    def theme_for(username: str, prefs=None) -> str:
        choice = (state.get_prefs(username) if prefs is None else prefs).get("theme") if username else None
        for name in (choice, cfg.theme):
            if name and themes.exists(name):
                return name
        return DEFAULT

    def admin_link_for(request: Request, user) -> str:
        """Where the admin page is, for an administrator who opened the site directly on the local network (same host name
        or address, the admin port). Empty for everyone else, and always empty through a proxy: the admin page is not
        reachable from outside, so the public site does not even hint at it."""
        if user.admin and cfg.admin_url:                    # the owner said where it is: shown to administrators wherever they come from
            return cfg.admin_url
        if not (cfg.admin_port and user.admin) or any(h in request.headers for h in _PROXY_HEADERS):
            return ""
        host = request.headers.get("host", "")
        host = host.rsplit(":", 1)[0] if not host.endswith("]") else host            # drop the port (a bracketed IPv6 has none after it)
        if not _PLAIN_HOST.fullmatch(host):
            return ""
        try:
            if not (request.client and ipaddress.ip_address(request.client.host).is_private):
                return ""
        except ValueError:
            return ""
        return "http://%s:%d/" % (host, cfg.admin_port)

    def ctx_for(user, view: str = "") -> web.Ctx:
        prefs = state.get_prefs(user.name)              # read once for the whole page (it was seven look-ups)
        icons = prefs.get("icons")
        return web.Ctx(urls, user.name, theme_for(user.name, prefs), readers=True, admin_link=current_admin_link.get(),
                       icons=icons if icons in ("gold", "aurora", "color") else "gold",
                       view=(view or ("grid" if prefs.get("view") == "grid" else "list")) if cfg.thumbnails else "list",
                       thumbs=cfg.thumbnails,
                       extras=prefs.get("player_extras", True) is not False,
                       tv_sound=prefs.get("tv_sound", True) is not False,
                       view_scope="folder" if prefs.get("view_scope") == "folder" else "all",
                       queue_subfolders=prefs.get("queue_subfolders", True) is not False,
                       tap_turn="leftright" if prefs.get("tap_turn") == "leftright" else "topbottom")

    def unauthorized(request: Request, mode: str, wait: int) -> Response:
        if wait:
            return PlainTextResponse("Too many failed attempts. Try again in %d seconds." % wait, 429,
                                     headers={"Retry-After": str(wait)})
        if mode in ("api", "media"):
            # 'media' is for files that reader apps fetch (page streaming, inline media): challenge-driven apps only
            # send credentials after a Basic challenge. 'api' (progress) is for our own scripts and never challenges,
            # and a browser that still holds a session cookie never gets a pop-up either.
            return JSONResponse({"error": "login required"}, 401,
                                headers=challenge if mode == "media" and not request.cookies.get(COOKIE) else None)
        if mode == "web" and "text/html" in request.headers.get("accept", ""):
            here = cfg.base_path + request.url.path + ("?" + request.url.query if request.url.query else "")
            return RedirectResponse(urls.login(here), 303)
        if request.url.path.startswith("/opds"):
            # Newer reader apps expect an OPDS Authentication Document with a 401 (OPDS Authentication for Distributed Environments 1.0): a
            # small description of how to log in. Without it some of them report an authorisation error and never send the login at all.
            # The Basic challenge stays in the header, so a browser still shows its login box.
            document = {"id": "urn:pluteus:authentication", "title": cfg.realm,
                        "description": "Sign in with your pluteus user name and password (or your app key as the password).",
                        "authentication": [{"type": "http://opds-spec.org/auth/basic",
                                            "labels": {"login": "User name", "password": "Password"}}]}
            return Response(json.dumps(document), 401, media_type="application/opds-authentication+json",
                            headers={**challenge, "Cache-Control": "no-store"})
        return PlainTextResponse("Authentication required", 401, headers=challenge)

    def guarded(mode: str, from_browser_navigation: bool = False):
        """mode: 'web' (browser pages), 'api' (JSON), 'basic' (reader apps and downloads).
        from_browser_navigation: the POST may come from the browser itself, not a page of ours (the Android share
        sheet), which sends no Origin; Sec-Fetch-Site then vouches that no other website started it."""
        def decorate(fn):
            @functools.wraps(fn)
            async def wrapper(request: Request):
                user, wait = await resolve(request)
                if user is None:
                    return unauthorized(request, mode, wait)
                if not csrf_ok(request) and not (
                        from_browser_navigation and request.headers.get("sec-fetch-site") in ("same-origin", "none")):
                    log.warning("refused %s %s as cross-site: origin=%r host=%r sec-fetch-site=%r", request.method,
                                request.url.path, request.headers.get("origin"), request.headers.get("host"),
                                request.headers.get("sec-fetch-site"))
                    return PlainTextResponse("Cross-site request refused", 403)
                if user.read_only and request.method not in SAFE_METHODS:
                    return PlainTextResponse("This login (an app key) can only read", 403)
                current_admin_link.set(admin_link_for(request, user))
                try:
                    return await fn(request, user)
                except PathError:
                    return PlainTextResponse("Bad path", 400)
                except NotFound:
                    return PlainTextResponse("Not found", 404)
                except FileNotFoundError:               # the file vanished between the check and the read
                    return PlainTextResponse("Not found", 404)
                except Unavailable as e:                # the share is offline: not the caller's fault, and worth trying again
                    log.warning("%s %s: the library storage is not available (%s)", request.method, request.url.path, e)
                    return PlainTextResponse("The library storage is not available right now.", 503,
                                             headers={"Retry-After": "30"})
                except OSError as e:                    # permission denied, disk full, a socket error inside the handler, ...
                    offline = isinstance(e, (TimeoutError, ConnectionError)) or e.errno in _OFFLINE_ERRNOS \
                        or getattr(e, "winerror", None) in _OFFLINE_WINERRORS
                    log.warning("%s %s failed: %r", request.method, request.url.path, e)
                    if offline:
                        return PlainTextResponse("The library storage is not available right now.", 503,
                                                 headers={"Retry-After": "30"})
                    return PlainTextResponse("The server could not do that (the reason is in its log).", 500)
            return wrapper
        return decorate

    # ---- public: health, assets, login -----------------------------------------
    async def healthz(request: Request):
        return PlainTextResponse("ok")

    def local_visit(request: Request) -> bool:
        """Opened on this machine itself (a browser on the phone that runs pluteus), not through a proxy. A reverse proxy on the
        same machine makes every visitor look local, so any proxy header, or trust_proxy being on, means "not local"."""
        if cfg.trust_proxy or any(h in request.headers for h in _PROXY_HEADERS):
            return False
        try:
            return bool(request.client) and ipaddress.ip_address(request.client.host).is_loopback
        except ValueError:
            return False

    async def status_page(request: Request):
        """Where to connect from (addresses, QR codes) and whether the server is well: no login on the machine itself,
        administrators only from anywhere else, and "not found" for everyone else (see status.py)."""
        if not local_visit(request):
            user, wait = await resolve(request)
            if user is None:
                return unauthorized(request, "web", wait)
            if not user.admin:
                return PlainTextResponse("Not found", 404)
        data = await run_in_threadpool(statuspage.collect, cfg, list(lib.cfg.roots.values()), request.app.state.started)
        ctx = web.Ctx(urls, "", cfg.theme if themes.exists(cfg.theme) else DEFAULT)
        return HTMLResponse(statuspage.render(ctx, data), headers={"Cache-Control": "no-store"})

    def _file(base: Path, rel: str):
        parts = rel.split("/")
        if any(p in ("", ".", "..") or "\\" in p or ":" in p for p in parts):
            return None
        if os.path.splitext(parts[-1])[1].lower() not in STATIC_ALLOWED:
            return None
        real = base.joinpath(*parts).resolve()
        return real if real.is_file() and base.resolve() in real.parents else None

    def revalidated(request: Request, path: Path) -> Response:
        """Serve a small asset with no-cache + ETag: always revalidated, and answered 304 when unchanged,
        so an edited theme file shows on the next reload yet unchanged ones cost no download."""
        st = path.stat()
        etag = '"%s"' % hashlib.md5(("%s-%s" % (st.st_mtime_ns, st.st_size)).encode(), usedforsecurity=False).hexdigest()
        if not_modified(request, etag):
            return Response(status_code=304, headers={"ETag": etag, **NO_CACHE})
        return FileResponse(path, media_type=STATIC_TYPES.get(path.suffix.lower()), headers={"ETag": etag, **NO_CACHE})

    async def static(request: Request):
        path = _file(STATIC_DIR, request.path_params["path"])
        if path is None or request.path_params["path"].startswith("themes/"):
            return PlainTextResponse("Not found", 404)
        return revalidated(request, path)

    async def favicon(request: Request):
        # Some clients ask for /favicon.ico whatever the page says.
        return revalidated(request, STATIC_DIR / "icon" / "favicon.ico")

    async def theme_file(request: Request):
        name = request.path_params["name"]
        if name == "_":
            # "_" means: the theme this browser's user has chosen (so icon rules need no theme name in them)
            who = sessions.user_for(request.cookies.get(COOKIE), auth.users)
            name = theme_for(who.name) if who else (cfg.theme if themes.exists(cfg.theme) else DEFAULT)
        path = themes.resolve(name, request.path_params["path"])
        if path is None:
            return PlainTextResponse("Not found", 404)
        response = revalidated(request, path)
        if request.path_params["name"] == "_":
            response.headers["Vary"] = "Cookie"
        return response

    def login_ctx() -> web.Ctx:
        return web.Ctx(urls, "", cfg.theme if themes.exists(cfg.theme) else DEFAULT)

    async def login_form(request: Request):
        # Only a real session counts here, so an anonymous_user setup can still reach the login form.
        user = sessions.user_for(request.cookies.get(COOKIE), auth.users)
        next_url = _safe_next(request.query_params.get("next", ""), cfg.base_path, urls.home())
        if user:
            return RedirectResponse(next_url, 303)
        return login_page_response(request, next_url)

    def login_page_response(request: Request, next_url: str, error: str = "", username: str = "",
                            status: int = 200, headers: dict | None = None) -> HTMLResponse:
        """The login page with a fresh form token, kept in a cookie as well. Some browsers (a Kobo e-reader's) send
        neither Origin nor Referer with the form; the token, which another website can neither read nor set, then
        shows that the form came from this page."""
        form_token = secrets.token_urlsafe(24)
        response = HTMLResponse(web.login_page(login_ctx(), next_url, error, username, form_token), status,
                                headers={"Cache-Control": "no-store", **(headers or {})})
        response.set_cookie(LOGIN_FORM_COOKIE, form_token, max_age=3600, path=cookie_path,
                            httponly=True, samesite="lax", secure=cookie_secure(request))
        return response

    def login_form_from_here(request: Request, form: dict) -> bool:
        if csrf_ok(request):
            return True
        sent = request.headers.get("origin") or request.headers.get("referer") or ""
        cookie, echoed = request.cookies.get(LOGIN_FORM_COOKIE, ""), form.get("form_token", "")
        if sent in ("", "null") and cookie and hmac.compare_digest(cookie, echoed):
            return True                         # no Origin or Referer at all: the token vouches for the form
        log.warning("refused POST /login as cross-site: origin=%r referer=%r host=%r sec-fetch-site=%r token=%s",
                    request.headers.get("origin"), request.headers.get("referer"), request.headers.get("host"),
                    request.headers.get("sec-fetch-site"),
                    "matched" if cookie and hmac.compare_digest(cookie, echoed) else ("no cookie" if not cookie else "wrong"))
        return False

    async def login_submit(request: Request):
        raw_form = await read_limited(request, 16384)
        if raw_form is None:
            return PlainTextResponse("Request too large", 413)
        form = _form(raw_form)
        if not login_form_from_here(request, form):
            return PlainTextResponse("Cross-site request refused", 403)
        username, password = form.get("username", ""), form.get("password", "")
        next_url = _safe_next(form.get("next", ""), cfg.base_path, urls.home())
        ip = limiter_ip(request)
        known, device_id, last_ip = device_state(request, username)
        async with login_gate.turn(username):           # one check at a time per name (see logingate.py)
            wait = limiter.wait_seconds(username, ip, device=device_id, known=known)
            if wait:
                return login_page_response(request, next_url,
                                           "Too many failed attempts. Try again in %d seconds." % wait,
                                           username, 429, {"Retry-After": str(wait)})
            user = await run_in_threadpool(auth.check, username, password)
            if user is None:
                note_failure(username, ip, device_id, known)
                return login_page_response(request, next_url, "Wrong user name or password.", username, 401)
            limiter.success(username, device_id)
        token = sessions.start(user)
        real_ip = client_ip(request)
        device_token, _ = sessions.remember_device(request.cookies.get(DEVICE_COOKIE), user, real_ip)
        if known and last_ip and real_ip != last_ip:
            log.info("a known device of %r signed in from a new address", user.name)
        response = RedirectResponse(next_url, 303)
        secure = cookie_secure(request)
        response.set_cookie(COOKIE, token, max_age=cfg.session_days * 86400, path=cookie_path,
                            httponly=True, samesite="lax", secure=secure)
        response.set_cookie(DEVICE_COOKIE, device_token, max_age=DEVICE_DAYS * 86400, path=cookie_path,
                            httponly=True, samesite="lax", secure=secure)
        return response

    async def logout(request: Request):
        if not csrf_ok(request):
            return PlainTextResponse("Cross-site request refused", 403)
        sessions.end(request.cookies.get(COOKIE))
        response = RedirectResponse(urls.login(), 303)
        response.delete_cookie(COOKIE, path=cookie_path)
        return response

    # ---- browser pages ------------------------------------------------------------
    def continue_reading(user) -> list:
        """The files this user left unfinished, newest first: link, title, fraction, kind (for the icon) and where it
        lives (the library and the folder it is in, e.g. 'comics / Ablaze')."""
        out = []
        for r in state.recent_progress(user.name, 40):
            kind = kinds.kind_of(r["path"])
            if lib.has_root(user, r["root"]) and r["percent"] < 0.98 \
                    and kind in kinds.KINDS_WITH_PROGRESS and not passing_by(r["path"], r["locator"]):
                parts = tuple(r["path"].split("/"))
                try:                                   # skip books that are now hidden, excluded or gone
                    info = lib.file_info(user, r["root"], parts, cfg.show_all_files)
                except (NotFound, PathError, OSError):
                    continue
                link = urls.read(r["root"], parts) if kind in ("epub", "comic") else urls.view(r["root"], parts)
                parent = lib.display_name(parts[-2]) if len(parts) > 1 else ""
                out.append({"href": link, "label": os.path.splitext(parts[-1])[0], "percent": r["percent"], "kind": kind,
                            "where": r["root"] + (" / " + parent if parent else ""),
                            "dismiss": urls.dismiss(r["root"], parts),
                            "download": urls.download(r["root"], parts), "name": parts[-1], "size": info.size})
        return out[:6]

    def shelf_entries(user, shelf: str, limit: int = 60) -> list:
        """[(row, parts, FileInfo or None)] of a shelf that this user can still open (moved, deleted or hidden ones are skipped,
        not removed). None for a folder. Stops after `limit` usable entries: a long shelf costs no more than a short one."""
        out = []
        for row in state.shelf_list(user.name, shelf):
            if len(out) >= limit:
                break
            parts = tuple(row["path"].split("/"))
            if not lib.has_root(user, row["root"]):
                continue
            try:
                if row["is_dir"]:
                    lib.folder_path(user, row["root"], parts)
                    out.append((row, parts, None))
                else:
                    out.append((row, parts, lib.file_info(user, row["root"], parts, cfg.show_all_files)))
            except (NotFound, PathError, OSError):
                continue
        return out

    def shelf_items(user, shelf: str) -> list:
        """The shelf as the home page shows it."""
        out = []
        for row, parts, _ in shelf_entries(user, shelf):
            kind = "folder" if row["is_dir"] else kinds.kind_of(parts[-1])
            if row["is_dir"]:
                href = urls.browse(row["root"], parts)
            else:
                href = urls.read(row["root"], parts) if kind in ("epub", "comic") else urls.view(row["root"], parts)
            parent = lib.display_name(parts[-2]) if len(parts) > 1 else ""
            out.append({"href": href, "label": lib.display_name(parts[-1]) if row["is_dir"] else os.path.splitext(parts[-1])[0],
                        "kind": kind, "where": row["root"] + (" / " + parent if parent else ""),
                        "api": urls.shelf(shelf, row["root"], parts)})
        return out[:60]

    def station_shortcuts(user) -> list:
        """[(label, address, kind, number of stations)] for the Radio and IPTV folders of the user's upload folder, once they exist (the pickers make them)."""
        found = []
        if lib.uploads_enabled(user):
            for folder, kind in (("Radio", "audio"), ("IPTV", "video")):
                try:
                    here = lib.upload_dir(user, (folder,))
                except (NotFound, PathError, OSError):
                    continue
                found.append((folder, urls.browse(UPLOADS_ROOT, (folder,)), kind, streams.count(here)))
        return found

    @guarded("web")
    async def home(request: Request, user):
        if "kobo" in request.headers.get("user-agent", "").lower():
            # a Kobo's built-in browser cannot run the normal pages (frames and scripts): it gets the plain e-reader pages.
            # Only the start page does this, so /shell still opens the full site on purpose.
            return RedirectResponse(urls.ereader(), 303)
        recent =await run_in_threadpool(continue_reading, user)
        read_next = await run_in_threadpool(shelf_items, user, "next")
        favourites = await run_in_threadpool(shelf_items, user, "favourite")
        stations = await run_in_threadpool(station_shortcuts, user)
        return HTMLResponse(web.roots_page(lib.roots_for(user), ctx_for(user), recent, read_next, favourites, stations))

    @guarded("api")
    async def shelf(request: Request, user):
        """Put a file or folder on a shelf (POST; ?move=up|down reorders the "next" list) or take it off (DELETE)."""
        if user.read_only:
            return JSONResponse({"error": "this login can only read"}, 403)
        name = request.path_params["shelf"]
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        if name not in state.SHELVES or not parts:
            raise NotFound("no such shelf")
        path = "/".join(parts)
        if request.method == "DELETE":
            await run_in_threadpool(state.shelf_remove, user.name, name, root, path)
            return JSONResponse({"ok": True})
        move = request.query_params.get("move", "")
        if move:
            if move not in ("up", "down") or name != "next":
                return JSONResponse({"error": "cannot move"}, 400)
            return JSONResponse({"ok": await run_in_threadpool(state.shelf_move, user.name, name, root, path, move == "up")})

        def check():
            try:
                lib.file_info(user, root, parts, cfg.show_all_files)
                return False
            except NotFound:
                lib.folder_path(user, root, parts)                  # not a file: it must be a folder this user may open
                return True
        is_dir = await run_in_threadpool(check)
        if not await run_in_threadpool(state.shelf_add, user.name, name, root, path, is_dir):
            return JSONResponse({"error": "this shelf is full"}, 400)
        return JSONResponse({"ok": True}, 201)

    @guarded("web")
    async def dismiss(request: Request, user):
        """Take a file off the home page list. No file is touched: only this user's list changes, and the saved position
        stays (the file is listed again when it is next opened)."""
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        if not parts or not lib.has_root(user, root):
            raise NotFound("no such entry")
        await run_in_threadpool(state.dismiss_progress, user.name, root, "/".join(parts))
        return RedirectResponse(urls.home(), 303)

    def may_edit_notes(user, root: str) -> bool:
        """Whether the editor is open to this user for this library: a personal copy needs an upload folder, a shared note needs the right."""
        if user.read_only:
            return False
        return lib.uploads_enabled(user) or (root != UPLOADS_ROOT and notes.may_share(cfg, user, root))

    NOTE_TOP = notes.NOTE_NAMES[:5]                           # a note about the folder itself: shown at the top (a band, an author, an album, a series)
    NOTE_BOTTOM = ("readme.md", "index.md")                   # documentation: shown at the bottom, like on GitHub

    def folder_notes(user, root: str, parts: tuple, entries) -> tuple:
        """(top, bottom, top name, bottom name): the rendered Markdown of this folder's note files ('' for each that is not there) and the
        name of the file shown. A note the user made themselves (the overlay in their upload folder) wins over the library's, the first name
        found of each group wins, and a folder with no top note shows what an artist.nfo or metadata.opf says. Rendered by the same safe
        renderer as any .md page; a file that is too big, binary or unreadable is skipped."""
        files = {e.name.lower(): e for e in entries if not e.is_dir}
        overlay = root != UPLOADS_ROOT and lib.uploads_enabled(user)
        have: dict = {}
        for e in entries:                                            # the album folders next to the note: which releases the library has
            if e.is_dir:
                have.setdefault(markdown.release_key(e.name), e.name)
        releases = have.get if have else None

        def one(names) -> tuple:
            for wanted in names if overlay else ():
                got = notes.read(lib, user, root, parts, wanted)
                if got:
                    try:
                        return markdown.render(got[0], urls, root, parts, releases=releases), wanted
                    except markdown.TooLarge:
                        continue
            for wanted in names:
                entry = files.get(wanted)
                if entry is None:
                    continue
                try:
                    info = lib.file_info(user, root, parts + (entry.name,), cfg.show_all_files)
                    raw, truncated = textview.read_head(info.path, markdown.MAX_RENDER_BYTES)
                    if truncated or textview.looks_binary(raw):
                        continue
                    return markdown.render(textview.decode(raw, name=entry.name)[0], urls, root, parts, releases=releases), wanted
                except (markdown.TooLarge, NotFound, PathError, OSError):
                    continue
            return "", ""
        top, top_name = one(NOTE_TOP)
        if not top:                                                  # no note of ours: what an .nfo or .opf says, as plain paragraphs
            for wanted in aboutfiles.FILES:
                entry = files.get(wanted)
                if entry is None:
                    continue
                try:
                    info = lib.file_info(user, root, parts + (entry.name,), cfg.show_all_files)
                    with open(info.path, "rb") as f:
                        text = aboutfiles.summary(wanted, f.read(aboutfiles.MAX_BYTES + 1))
                except (NotFound, PathError, OSError):
                    continue
                if text:
                    top = aboutfiles.as_html(text)
                    break
        if not top:                                                  # a folder that holds exactly one book: the description written inside it
            books = [e for e in entries if not e.is_dir and e.name.lower().endswith((".epub", ".cbz"))]
            if len(books) == 1:
                try:
                    info = lib.file_info(user, root, parts + (books[0].name,), cfg.show_all_files)
                    text = aboutfiles.from_book(info.path, books[0].name)
                except (NotFound, PathError, OSError):
                    text = ""
                if text:
                    top = aboutfiles.as_html(text)
        bottom, bottom_name = one(NOTE_BOTTOM)
        return top, bottom, top_name, bottom_name

    @guarded("web")
    async def note_edit(request: Request, user):
        """The editor for a folder's note: GET shows it, POST saves, previews or removes. A note goes to the user's own upload folder (see
        notes.py), or, for a user with the notes right on a library that allows it, into the library itself for everybody. Never for the shared
        anonymous login, and a read-only key cannot post."""
        root = request.path_params["root"]
        own_ok = lib.uploads_enabled(user)
        share_ok = root != UPLOADS_ROOT and notes.may_share(cfg, user, root)
        if not own_ok and not share_ok:
            raise NotFound("notes cannot be edited here")
        parts = _parts(request.path_params.get("path", ""))
        await run_in_threadpool(lib.folder_path, user, root, parts)                       # the folder must exist and be one this user may see
        here = urls.browse(root, parts)
        in_place = root == UPLOADS_ROOT
        choices = tuple(c for c in (("own", "my own note (only I see it)") if own_ok else None,
                                    ("library", "a note in the library (everybody sees it)") if share_ok else None) if c)
        if in_place:
            choices = (("own", "my upload folder"),)

        def library_text(name: str):
            """The library's own note of that name, to start an edit from; None when there is none."""
            for e in lib.list_dir(user, root, parts, cfg.show_all_files, False):
                if not e.is_dir and e.name.lower() == name.lower():
                    raw, truncated = textview.read_head(lib.file_info(user, root, parts + (e.name,), cfg.show_all_files).path, notes.MAX_NOTE_BYTES)
                    if not truncated and not textview.looks_binary(raw):
                        return textview.decode(raw, name=e.name)[0]
            return None

        def versions(name: str) -> dict:
            mine = notes.read(lib, user, root, parts, name) if own_ok else None
            shared = notes.read_shared(lib, user, root, parts, name) if share_ok else None
            return {"own": mine[1] if mine else "", "library": shared[1] if shared else ""}

        def page(name, text, vers, where, from_library=False, preview="", error="", status=200, too_large=False):
            return HTMLResponse(web.note_editor_page(ctx_for(user), root, parts, name=name, names=notes.NOTE_NAMES, text=text, versions=vers,
                                                     in_place=in_place, exists=bool(vers.get(where)), from_library=from_library,
                                                     preview_html=preview, error=error, back_url=here, where_kind=where, choices=choices,
                                                     too_large=too_large), status)

        default_where = choices[0][0] if choices else "own"
        if request.method == "GET":
            name = request.query_params.get("name", "")
            asked = request.query_params.get("where", "")
            where = asked if asked in dict(choices) else default_where
            if not name:
                return page("", "", {"own": "", "library": ""}, where)
            if notes.target(root, parts, name) is None:
                raise NotFound("not a note name")
            vers = await run_in_threadpool(versions, name)
            if await run_in_threadpool(notes.too_large, lib, user, root, parts, name, where):
                return page(name, "", vers, where, too_large=True)      # say so: an empty box for a note that has text would be a lie
            if where == "library":
                got = await run_in_threadpool(notes.read_shared, lib, user, root, parts, name)
                return page(name, got[0] if got else "", vers, where)
            mine = await run_in_threadpool(notes.read, lib, user, root, parts, name)
            if mine:
                return page(name, mine[0], vers, where)
            start = None if in_place else await run_in_threadpool(library_text, name)
            return page(name, start or "", vers, where, from_library=start is not None)
        raw = await read_limited(request, 200_000)
        if raw is None:
            return PlainTextResponse("Request too large", 413)
        form = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True).items()}
        name, text, action = form.get("name", ""), form.get("text", ""), form.get("action", "")
        vers = {"own": form.get("v_own", ""), "library": form.get("v_library", "")}
        where = form.get("where", default_where)
        if where not in dict(choices):
            return page(name if notes.target(root, parts, name) else "", text, vers, default_where, error=notes.MESSAGES["name"], status=403)
        if notes.target(root, parts, name) is None:
            return page("", text, vers, where, error=notes.MESSAGES["name"], status=400)
        if action == "preview":
            try:
                shown = await run_in_threadpool(markdown.render, text, urls, root, parts)
            except markdown.TooLarge:
                return page(name, text, vers, where, error="That note is too large to preview.", status=400)
            return page(name, text, vers, where, preview=shown)
        try:
            if action == "remove":
                if where == "library":
                    await run_in_threadpool(notes.remove_shared, lib, user, root, parts, name, vers["library"])
                else:
                    await run_in_threadpool(notes.remove, lib, user, root, parts, name, vers["own"])
                return RedirectResponse(here + "?ok=noteremoved", 303)
            if action != "save":
                raise NotFound("no such action")
            if where == "library":
                await run_in_threadpool(notes.save_shared, lib, user, root, parts, name, text, vers["library"])
            else:
                await run_in_threadpool(notes.save, lib, cfg.upload_quota_mb, user, root, parts, name, text, vers["own"])
            return RedirectResponse(here + "?ok=note", 303)
        except notes.NoteError as e:
            return page(name, text, vers, where, error=notes.MESSAGES.get(e.code, notes.MESSAGES["write"]),
                        status=409 if e.code == "changed" else 400)

    def note_candidate(user, root: str, parts: tuple, entries) -> bool:
        """Whether this folder can have a note to show, from names only (nothing is opened): a note file, an .nfo or .opf, exactly one book, or a note
        of the user's own."""
        names = {e.name.lower() for e in entries if not e.is_dir}
        if names & (set(NOTE_TOP) | set(NOTE_BOTTOM) | set(aboutfiles.FILES)):
            return True
        if sum(1 for n in names if n.endswith((".epub", ".cbz"))) == 1:
            return True
        return root != UPLOADS_ROOT and lib.uploads_enabled(user) and notes.has_overlay(lib, user, root, parts)

    @guarded("web")
    async def folder_note(request: Request, user):
        """The note of a folder as the HTML boxes the folder page shows under its list (fetched by notes-lazy.js after the page is up)."""
        root = request.path_params["root"]
        parts = _parts(request.path_params.get("path", ""))
        entries = await run_in_threadpool(lib.list_dir, user, root, parts, cfg.show_all_files, False)
        entries = radio.hide_logos(entries)
        top, bottom, top_name, bottom_name = await run_in_threadpool(folder_notes, user, root, parts, entries)
        can_note = may_edit_notes(user, root)
        html = (web._note_box(top, "top", urls.note(root, parts, top_name) if (can_note and top_name) else "")
                + web._note_box(bottom, "bottom", urls.note(root, parts, bottom_name) if (can_note and bottom_name) else ""))
        if not html and can_note:
            html = "<p class='pl-muted'><a href='%s'>Add a note</a></p>" % escape_attr(urls.note(root, parts))
        return JSONResponse({"html": html}, headers={"Cache-Control": "no-store"})

    @guarded("web")
    async def browse(request: Request, user):
        root = request.path_params["root"]
        parts = _parts(request.path_params.get("path", ""))
        sort = request.query_params.get("sort", "name")
        sort = sort if sort in SORTS else "name"
        desc = request.query_params.get("dir") == "desc"
        # Size and date of every file are only read when the sort needs them; otherwise only for the page that is shown
        # (one system call per file: about 0.7 ms each across a Docker bind mount, so 900 files would cost 0.6 s).
        entries = await run_in_threadpool(lib.list_dir, user, root, parts, cfg.show_all_files, sort in ("size", "date"))
        entries = opds.linkable(entries)                         # a name that cannot be written into an address is left out, not a failed page
        listed = entries if cfg.show_all_files else None         # the whole folder as it was just read (a filtered list would hide the .m3u files)
        entries = radio.hide_logos(entries)                      # a station's picture is its cover, not a second item in the list
        if request.query_params.get("plain") != "1":
            def stream_folder():
                try:
                    path = lib.folder_path(user, root, parts)
                except (NotFound, PathError, OSError):
                    return None
                return streams.collect(path) if streams.is_stream_folder(path, listed) else None      # no second look at the folder
            found = await run_in_threadpool(stream_folder)
            if found and found[0]:
                others = sum(1 for e in entries if not e.is_dir and not radio.is_radio_file(e.name))      # files the grid does not show
                return HTMLResponse(web.station_folder_page(root, parts, found[0], found[1], found[2], ctx_for(user), others=others,
                                                                   editable=root == UPLOADS_ROOT))
        if sort != "name" or desc:
            entries = sort_entries(entries, sort, desc)
        shown, page, pages = opds.paginate(entries, _page_number(request), cfg.page_size)
        shown = await run_in_threadpool(lib.with_stats, shown)
        metas = await run_in_threadpool(meta.lookup_many, shown)
        book_paths = ["/".join(e.parts) for e in shown if not e.is_dir]
        progress = await run_in_threadpool(state.progress_for, user.name, root, book_paths)
        flags = await run_in_threadpool(state.shelf_flags, user.name, root, ["/".join(e.parts) for e in shown])
        def folder_picture():
            try:
                return mediainfo.folder_cover(lib.folder_path(user, root, parts))
            except (NotFound, PathError, OSError):
                return ""
        has_cover = await run_in_threadpool(folder_picture)
        # The note is NOT read here: the folder list must never wait for it (or for a slow drive). The page gets an empty place under the list and
        # notes-lazy.js fetches the note afterwards. Only a cheap look at the names says whether there can be a note at all.
        can_note = may_edit_notes(user, root)
        maybe_note = page == 1 and await run_in_threadpool(note_candidate, user, root, parts, entries)
        note_links = {"top": "", "bottom": "", "add": urls.note(root, parts) if (can_note and not maybe_note and page == 1) else ""}
        note_lazy = urls.api("folder-note", root, parts) if maybe_note else ""
        asked = request.query_params.get("view", "")
        asked = asked if asked in ("list", "grid") else ""
        shown_view = asked
        if cfg.thumbnails and user.name != cfg.anonymous_user:
            # the List / Covers switch on a folder page is remembered (the shared anonymous user keeps none): for every folder, or for
            # this folder only, as the user chose in Settings; a folder with no choice of its own follows the general one
            def remember_and_find() -> str:
                prefs = state.get_prefs(user.name)
                per_folder = prefs.get("view_scope") == "folder"
                key = "/".join((root,) + parts)
                folders = prefs.get("view_folders") or {}
                if asked and (folders.get(key) != asked if per_folder else prefs.get("view") != asked):
                    def remember(stored: dict) -> None:           # read, change and write in one step: a second tab's change is not lost
                        if stored.get("view_scope") == "folder":
                            kept = dict(stored.get("view_folders") or {})
                            kept[key] = asked
                            stored["view_folders"] = dict(list(kept.items())[-500:])              # a long list is trimmed from the oldest end
                        else:
                            stored["view"] = asked
                    state.update_prefs(user.name, remember)
                return asked or (folders.get(key, "") if per_folder else "")
            shown_view = await run_in_threadpool(remember_and_find)
        folder_covers = await run_in_threadpool(lib.folders_with_cover, shown) if cfg.thumbnails else frozenset()
        return HTMLResponse(web.listing_page(
            root, parts, shown, page, pages, len(entries), ctx_for(user, shown_view), metas, progress, sort=sort, desc=desc,
            writable=root == UPLOADS_ROOT, flash=web.flash_text(request.query_params),
            cover_url=urls.cover(root, parts) if (has_cover and parts) else "", view_asked=asked, shelves=flags,
            note_lazy=note_lazy, note_links=note_links, folder_covers=folder_covers))

    @guarded("web")
    async def settings(request: Request, user):
        if request.method == "POST":
            if cfg.anonymous_user and user.name == cfg.anonymous_user:
                # everyone without a login IS this user: one visitor's theme or view would become every visitor's
                return PlainTextResponse("Settings are kept per user: sign in to change them.", 403)
            raw_form = await read_limited(request, 16384)
            if raw_form is None:
                return PlainTextResponse("Request too large", 413)
            form = _form(raw_form)
            choice, icons = form.get("theme", ""), form.get("icons", "")
            theme_ok = themes.exists(choice)

            def change(prefs: dict) -> None:                        # applied to what is stored NOW, in one step (state.update_prefs)
                if theme_ok:
                    prefs["theme"] = choice
                if icons in ("gold", "aurora", "color"):
                    prefs["icons"] = icons
                if form.get("view") in ("list", "grid"):
                    prefs["view"] = form["view"]
                if form.get("view_scope") in ("all", "folder"):
                    prefs["view_scope"] = form["view_scope"]
                if form.get("reset_views") == "1":                  # every folder follows the general choice again
                    prefs.pop("view_folders", None)
                if form.get("extras") in ("show", "hide"):
                    prefs["player_extras"] = form["extras"] == "show"
                if form.get("tv_sound") in ("keep", "stop"):
                    prefs["tv_sound"] = form["tv_sound"] == "keep"
                if form.get("queue_subfolders") in ("yes", "no"):
                    prefs["queue_subfolders"] = form["queue_subfolders"] == "yes"
                if form.get("tap_turn") in ("topbottom", "leftright"):
                    prefs["tap_turn"] = form["tap_turn"]
            await run_in_threadpool(state.update_prefs, user.name, change)
            return RedirectResponse(urls.settings() + "?saved=1", 303)
        return HTMLResponse(web.settings_page(ctx_for(user), themes.names(), "saved" in request.query_params,
                                              stations=lib.uploads_enabled(user),
                                              streams=bool(cfg.relay and lib.uploads_enabled(user) and vault_state["vault"] is not None)))

    # ---- personal upload folder: upload, new folder, rename, delete -----------------------------------------------
    def flash_url(parts: tuple, **query) -> str:
        return urls.browse(UPLOADS_ROOT, parts) + "?" + urlencode({k: v for k, v in query.items() if v not in ("", None)})

    def upload_turn(username: str) -> asyncio.Lock:
        """`async with upload_turn(name):` around everything that measures a user's upload folder and then writes into it. The quota is
        "what is there now, plus this": two uploads measuring at the same moment would each be given the whole remainder. With a quota
        set, a user's uploads therefore go one after the other (other users are not held up); without one there is nothing to guard."""
        lock = upload_locks.get(username)
        if lock is None:
            lock = upload_locks[username] = asyncio.Lock()
        return lock

    async def accept_upload(request: Request, user, parts: tuple) -> Response:
        """Stream the files of a multipart POST into the folder `parts` of the user's own upload area."""
        folder = await run_in_threadpool(lib.upload_dir, user, parts)
        max_bytes = cfg.upload_max_mb * 1024 * 1024
        if too_big(request, max_bytes * uploads.MAX_FILES):
            return PlainTextResponse("Upload too large", 413)
        wants_json = "application/json" in request.headers.get("accept", "")

        async def receive(quota_left):
            return await uploads.receive(request.stream(), request.headers.get("content-type", ""), folder,
                                         max_bytes=max_bytes, quota_left=quota_left, is_hidden=lib.is_hidden_name)
        try:
            if cfg.upload_quota_mb:
                async with upload_turn(user.name):
                    used = await run_in_threadpool(uploads.tree_size, lib.upload_base(user))
                    intake = await receive(max(0, cfg.upload_quota_mb * 1024 * 1024 - used))
            else:
                intake = await receive(None)
        except uploads.UploadError:
            return PlainTextResponse("Send the files as multipart/form-data", 415)
        except (MultipartParseError, ValueError):
            return PlainTextResponse("The upload could not be read", 400)
        first_bad = intake.failed[0][1] if intake.failed else ""
        if wants_json:
            return JSONResponse({
                "saved": [{"name": n, "size": s} for n, s in intake.saved],
                "failed": [{"name": n, "code": c, "message": web.UPLOAD_MESSAGES.get(c, "")} for n, c in intake.failed]})
        return RedirectResponse(flash_url(parts, saved=len(intake.saved) or "", bad=first_bad), 303)

    @guarded("web")
    async def upload(request: Request, user):
        if request.path_params["root"] != UPLOADS_ROOT:
            raise NotFound("uploads go to the upload folder only")
        return await accept_upload(request, user, _parts(request.path_params.get("path", "")))

    @guarded("web", from_browser_navigation=True)
    async def share(request: Request, user):
        """Android 'Share to pluteus' (the PWA share target): files land in the top of the user's upload folder."""
        return await accept_upload(request, user, ())

    @guarded("web")
    async def file_op(request: Request, user):
        op = request.path_params["op"]
        if request.path_params["root"] != UPLOADS_ROOT or op not in ("mkdir", "rename", "delete"):
            raise NotFound("no such operation")
        parts = _parts(request.path_params.get("path", ""))
        raw_form = await read_limited(request, 16384)
        if raw_form is None:
            return PlainTextResponse("Request too large", 413)
        form = _form(raw_form)
        try:
            if op == "mkdir":
                folder = await run_in_threadpool(lib.upload_dir, user, parts)
                await run_in_threadpool(uploads.make_folder, folder, form.get("name", ""), lib.is_hidden_name)
                return RedirectResponse(flash_url(parts, ok="folder"), 303)
            folder, name = await run_in_threadpool(lib.upload_entry, user, parts)

            def sidecar() -> str:                                # the picture that goes with a station file (hidden in the listing)
                return radio.find_logo(os.path.join(folder, name)) if radio.is_radio_file(name) else ""

            def rename_both() -> None:
                picture = sidecar()
                new = uploads.rename_entry(folder, name, form.get("name", ""), lib.is_hidden_name)
                if picture:
                    try:
                        os.replace(picture, os.path.join(folder, os.path.splitext(new)[0] + os.path.splitext(picture)[1]))
                    except OSError:
                        pass

            def delete_both() -> None:
                picture = sidecar()
                uploads.delete_entry(folder, name)
                if picture:
                    try:
                        os.remove(picture)
                    except OSError:
                        pass
            if op == "rename":
                await run_in_threadpool(rename_both)
                return RedirectResponse(flash_url(parts[:-1], ok="renamed"), 303)
            await run_in_threadpool(delete_both)
            return RedirectResponse(flash_url(parts[:-1], ok="deleted"), 303)
        except uploads.UploadError as e:
            return RedirectResponse(flash_url(parts if op == "mkdir" else parts[:-1], bad=e.code), 303)

    async def manifest(request: Request):
        data = {"id": urls.home(), "name": "pluteus", "short_name": "pluteus", "description": "Filesystem-first book and comic server",
                "start_url": urls.home(), "scope": urls.home(), "display": "standalone",
                "background_color": "#14171f", "theme_color": "#14171f",
                "icons": [{"src": urls.static("icon/icon-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
                          {"src": urls.static("icon/icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
                          {"src": urls.static("icon/icon-192-maskable.png"), "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
                          {"src": urls.static("icon/icon-512-maskable.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]}
        if cfg.uploads_dir and cfg.share_target:           # installed on Android, pluteus then appears in the Share menu
            data["share_target"] = {"action": urls.share(), "method": "POST", "enctype": "multipart/form-data",
                                    "params": {"files": [{"name": "files", "accept": SHARE_ACCEPT}]}}
        return JSONResponse(data, media_type="application/manifest+json", headers=NO_CACHE)

    async def join(request: Request):
        """`pluteus share --private`: the QR code carries /join/<token>. The right token signs the visitor in as the share's guest
        user and moves on to the home page (so the token does not stay in the address bar). Anything else looks like a missing page."""
        user = auth.users.get(cfg.join_user) if cfg.join_token else None
        if user is None or not hmac.compare_digest(request.path_params["token"].encode(), cfg.join_token.encode()):
            return PlainTextResponse("Not found", 404)
        response = RedirectResponse(urls.home(), 303)
        response.set_cookie(COOKIE, sessions.start(user), max_age=cfg.session_days * 86400, path=cookie_path,
                            httponly=True, samesite="lax", secure=cookie_secure(request))
        return response

    async def service_worker(request: Request):
        """A service worker that does nothing: it caches nothing and answers no request itself. It exists only so that Chrome
        on Android offers 'Install app' (and then the Share target). Served from the site's own prefix so its scope is the site."""
        return Response(SERVICE_WORKER, media_type="text/javascript", headers=NO_CACHE)

    def about_url(user, root: str, here: tuple, cache: dict | None = None) -> str:
        """The folder page that tells about what is here: the nearest folder (this one, then up to three above it) that shows a note about
        itself (a note of the user's own, or one in the library); '' when there is none. `cache` remembers folders already looked at."""
        cache = {} if cache is None else cache

        def note_here(level: tuple) -> bool:
            if level not in cache:
                got = False
                if root != UPLOADS_ROOT and lib.uploads_enabled(user):
                    got = any(notes.read(lib, user, root, level, n) for n in NOTE_TOP)
                if not got:
                    try:
                        got = any(not e.is_dir and e.name.lower() in NOTE_TOP for e in lib.list_dir(user, root, level, True, False))
                    except (NotFound, PathError, OSError):
                        got = False
                cache[level] = got
            return cache[level]
        for depth in range(len(here), max(len(here) - 4, -1), -1):
            if note_here(here[:depth]):
                return urls.browse(root, here[:depth])
        return ""

    @guarded("web")
    async def read(request: Request, user):
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)   # exists, allowed, not hidden
        key = hashlib.sha1(("%s-%s" % (info.size, info.mtime)).encode()).hexdigest()[:12]
        if kinds.kind_of(info.name) == "comic":
            try:
                pages = await run_in_threadpool(meta.pages_for, info, root != UPLOADS_ROOT)
            except CbzError as e:
                return PlainTextResponse("This comic cannot be opened (%s). You can still download it." % e, 422)
            return HTMLResponse(web.comic_reader_page(
                ctx_for(user), os.path.splitext(info.name)[0], pages_url=urls.cbz(root, parts), count=len(pages),
                progress_url=urls.api("progress", root, parts), back_url=urls.browse(root, parts[:-1]), key=key,
                about_url=await run_in_threadpool(about_url, user, root, parts[:-1])))
        if not info.name.lower().endswith(".epub"):
            return PlainTextResponse("There is no in-browser reader for this file type.", 404)
        book = await run_in_threadpool(meta.for_file, info)
        title = book.get("title") or os.path.splitext(info.name)[0]
        return HTMLResponse(web.epub_reader_page(
            ctx_for(user), title, ", ".join(book.get("authors", ())),
            book_url=urls.download(root, parts), progress_url=urls.api("progress", root, parts),
            back_url=urls.browse(root, parts[:-1]), content_css_url=urls.theme("_", "reader-content.css"), key=key,
            about_url=await run_in_threadpool(about_url, user, root, parts[:-1])))

    # ---- the universal viewer: /view picks the viewer, /raw serves the few types that are safe inline ----------------
    def neighbours(user, root: str, parts: tuple, kind: str):
        """(previous entry, next entry, 1-based position, total) among the same kind of file in this folder."""
        entries = lib.list_dir(user, root, parts[:-1], True, False)                         # names and kinds only
        same = [e for e in entries if not e.is_dir and kinds.kind_of(e.name) == kind]
        names = [e.name for e in same]
        i = names.index(parts[-1]) if parts[-1] in names else 0
        return (same[i - 1] if i > 0 else None, same[i + 1] if i + 1 < len(same) else None, i + 1, len(same))

    def text_page(user, root: str, parts: tuple, info, forced: bool):
        raw, truncated = textview.read_head(info.path, cfg.text_view_kb * 1024)
        binary = textview.looks_binary(raw)
        if binary and not forced:
            return None
        text, encoding = textview.decode(raw, truncated, force=binary or forced, name=info.name)
        return web.text_viewer_page(ctx_for(user), info.name, text=text, encoding=encoding, size=info.size,
                                    shown=len(raw), truncated=truncated, download_url=urls.download(root, parts),
                                    back_url=urls.browse(root, parts[:-1]), forced=binary or forced)

    def decoded_head(info):
        """(text, size shown, truncated) for a text-like file, or None when it looks binary."""
        raw, truncated = textview.read_head(info.path, cfg.text_view_kb * 1024)
        if textview.looks_binary(raw):
            return None
        return textview.decode(raw, truncated)[0], len(raw), truncated

    def markdown_view(user, root: str, parts: tuple, info):
        head = decoded_head(info)
        if head is None:
            return None
        text, shown, truncated = head
        try:
            done = markdown.render_full(text, urls, root, parts[:-1])
        except markdown.TooLarge:
            return None                                       # too big to render: the plain text viewer takes over
        html = done.html
        return web.markdown_page(ctx_for(user), str(done.meta.get("title") or "") or info.name, html=html, size=info.size, shown=shown, truncated=truncated,
                                 download_url=urls.download(root, parts), back_url=urls.browse(root, parts[:-1]),
                                 source_url=urls.view(root, parts) + "?as=text", edit_url=note_link(user, root, parts))

    def note_link(user, root: str, parts: tuple) -> str:
        """The editor's address for this Markdown file when the user may edit it: a file in their own upload folder, or a note of a library
        folder (kept as their own copy). Otherwise ''."""
        if not may_edit_notes(user, root):
            return ""
        name = parts[-1]
        if notes.target(root, parts[:-1], name if root == UPLOADS_ROOT else name.lower()) is None:
            return ""
        return urls.note(root, parts[:-1], name if root == UPLOADS_ROOT else name.lower())

    def table_view(user, root: str, parts: tuple, info):
        head = decoded_head(info)
        if head is None:
            return None
        text, shown, truncated = head
        try:
            table = tabular.parse(text, kinds.extension(info.name))
        except tabular.TableError:
            return None                                       # not a table after all: shown as text
        return web.table_page(ctx_for(user), info.name, table=table, size=info.size, shown=shown, truncated=truncated,
                              download_url=urls.download(root, parts), back_url=urls.browse(root, parts[:-1]),
                              source_url=urls.view(root, parts) + "?as=text")

    def office_unreadable(user, root: str, parts: tuple, info, why: str):
        rows = [("Name", info.name), ("Size", web._size(info.size))]
        return web.info_page(ctx_for(user), info.name, rows=rows, download_url=urls.download(root, parts), back_url=urls.browse(root, parts[:-1]),
                             note=why, text_url=urls.view(root, parts) + "?as=text")

    def office_read(user, root: str, parts: tuple, info, reader):
        """(what the reader gave, None) or (None, an info page saying why the file cannot be shown)."""
        if info.size > MAX_OFFICE_BYTES:
            return None, office_unreadable(user, root, parts, info, "This file is too large to show here (over %s). Download it to open it."
                                           % web._size(MAX_OFFICE_BYTES))
        try:
            return reader(info.path), None
        except officedoc.DocumentError as e:
            return None, office_unreadable(user, root, parts, info, "This file cannot be shown: %s." % str(e).rstrip("."))
        except Exception:                                     # a reader bug or a file no one foresaw: a page, never a 500
            log.warning("office file unreadable: %s/%s", root, "/".join(parts), exc_info=True)
            return None, office_unreadable(user, root, parts, info, "This file cannot be shown here. Download it to open it.")

    def document_view(user, root: str, parts: tuple, info):
        """A Word, OpenDocument, RTF or PowerPoint file: its words, with headings, emphasis, lists and tables, as a page."""
        doc, unreadable = office_read(user, root, parts, info, officedoc.read_document)
        if doc is None:
            return unreadable
        limit = cfg.text_view_kb * 1024
        html, note = "", ""
        if doc.markdown is not None and len(doc.markdown) <= limit:
            try:
                html = markdown.render_full(doc.markdown, urls, root, parts[:-1]).html
            except markdown.TooLarge:
                html = ""                                     # too slow to render: shown as plain paragraphs below
        if not html:
            plain = doc.plain
            if len(plain) > limit:
                plain, note = plain[:limit], "only the first %s characters are shown" % format(limit, ",")
            html = "".join("<p>%s</p>" % escape_attr(p.strip("\n")).replace("\n", "<br>") for p in plain.split("\n\n") if p.strip())
        if not html:
            html = "<p class='pl-muted'>This document has no text.</p>"
        return web.markdown_page(ctx_for(user), info.name, html=html, size=info.size, shown=info.size, truncated=False,
                                 download_url=urls.download(root, parts), back_url=urls.browse(root, parts[:-1]), source_url="",
                                 kind_label=doc.kind, note=note)

    def sheet_view(user, root: str, parts: tuple, info, wanted: int):
        """An Excel or OpenDocument workbook: one sheet at a time as a table, with a tab for each sheet at the foot."""
        book, unreadable = office_read(user, root, parts, info, officesheet.read_workbook)
        if book is None:
            return unreadable
        if not book.sheets:
            return office_unreadable(user, root, parts, info, "This workbook has no sheets.")
        if not 0 <= wanted < len(book.sheets):
            wanted = next((i for i, s in enumerate(book.sheets) if not s.hidden), 0)   # the first sheet Excel would show
        sheet = book.sheets[wanted]
        try:
            table = tabular.from_rows(sheet.rows)
        except tabular.TableError:
            table = tabular.Table(rows=[["This sheet is empty"]], delimiter="", numeric=[False])
        if sheet.cut:
            table.rows_cut = True
        base = urls.view(root, parts)
        tabs = tuple((s.name or "Sheet %d" % (i + 1), "%s?sheet=%d" % (base, i), i == wanted, s.hidden) for i, s in enumerate(book.sheets))
        return web.table_page(ctx_for(user), info.name, table=table, size=info.size, shown=info.size, truncated=False,
                              download_url=urls.download(root, parts), back_url=urls.browse(root, parts[:-1]), source_url="",
                              kind_label=book.kind, sheets=tabs)

    def zip_view(user, root: str, parts: tuple, info):
        ctx, back, download = ctx_for(user), urls.browse(root, parts[:-1]), urls.download(root, parts)
        try:
            entries, total, comment = ziputil.list_entries(info.path)
        except ziputil.ZipError as e:
            rows = [("Name", info.name), ("Size", web._size(info.size))]
            return web.info_page(ctx, info.name, rows=rows, download_url=download, back_url=back,
                                 note="This zip file cannot be opened: %s." % e, text_url=urls.view(root, parts) + "?as=text")
        return web.zip_page(ctx, info.name, root=root, parts=parts, entries=entries, total=total, comment=comment,
                            size=info.size, download_url=download, back_url=back)

    def radio_view(user, root: str, parts: tuple, info):
        """The radio player for a .m3u / .pls / .url file that holds at least one http(s) stream; None for any other file."""
        head = decoded_head(info)
        stations = radio.parse(head[0]) if head else []
        if not stations:
            return None
        page = web.iptv_page if radio.looks_like_tv(head[0], stations) else web.radio_page
        extra = {"page_url": urls.view(root, parts)} if page is web.iptv_page else {}
        extra["logo_url"] = urls.cover(root, parts) if radio.find_logo(info.path) else ""
        extra["always"] = [bool(name) for name in radio.parse_streams(head[0])]      # a station that names a stored stream only plays through the server
        if cfg.relay and lib.uploads_enabled(user):          # the player may fall back to the server for a stream it cannot play
            extra["relay_urls"] = [urls.relay(root, parts, i) + (("&hls=1" if urlsplit(stations[i][1]).path.lower().endswith(".m3u8") else "&ts=1")
                                                                 if page is web.iptv_page else "") for i in range(len(stations))]
        html = page(ctx_for(user), info.name, stations=stations, download_url=urls.download(root, parts),
                    text_url=urls.view(root, parts) + "?as=text", back_url=urls.browse(root, parts[:-1]), **extra)
        return html, (IPTV_CSP if page is web.iptv_page else RADIO_CSP)

    def view_page(user, root: str, parts: tuple, info, kind: str, as_text: bool, sheet: int = -1):
        ctx, back, download = ctx_for(user), urls.browse(root, parts[:-1]), urls.download(root, parts)
        if not as_text and kind == "document":
            return document_view(user, root, parts, info)
        if not as_text and kind == "sheet":
            return sheet_view(user, root, parts, info, sheet)
        if not as_text and kind == "markdown":
            page = markdown_view(user, root, parts, info)
            if page is not None:
                return page
        if not as_text and kind == "table":
            page = table_view(user, root, parts, info)
            if page is not None:
                return page
        if not as_text and kind == "archive":
            return zip_view(user, root, parts, info)
        if not as_text and kind in ("image", "audio", "video"):
            prev, nxt, position, total = neighbours(user, root, parts, kind)
            prev_url = urls.view(root, prev.parts) if prev else None
            next_url = urls.view(root, nxt.parts) if nxt else None
            if kind == "image":
                return web.image_viewer_page(
                    ctx, info.name, raw_url=urls.raw(root, parts), download_url=download, back_url=back,
                    prev_url=prev_url, next_url=next_url, next_raw=urls.raw(root, nxt.parts) if nxt else None,
                    position=position, total=total)
            tags = mediainfo.read_info(info.path, with_cover=True)
            lyrics = mediainfo.find_lrc(info.path)
            if not lyrics and len(mediainfo.parse_lrc(tags.get("lyrics", ""))) >= 3:      # timed lyrics stored inside the tag
                lyrics = mediainfo.parse_lrc(tags["lyrics"])
            has_cover = bool(tags.get("has_cover")) or (kind == "audio" and bool(mediainfo.folder_cover(os.path.dirname(info.path))))
            chapters = mediainfo.read_chapters(info.path)
            tracks = [(urls.subs(root, parts, i), label) for i, (_, label) in enumerate(subtitles.find(info.path))] if kind == "video" else []
            return web.media_viewer_page(
                ctx, info.name, kind=kind, raw_url=urls.raw(root, parts), mime=kinds.INLINE_MIME[kinds.extension(info.name)],
                download_url=download, back_url=back, progress_url=urls.api("progress", root, parts),
                prev_url=prev_url, next_url=next_url, position=position, total=total,
                album=lib.display_name(parts[-2]) if len(parts) > 1 else root,
                tags=tags, cover_url=urls.cover(root, parts) if has_cover else "", synced=lyrics, chapters=chapters,
                bookmarks_url=urls.api("bookmarks", root, parts), extras=ctx.extras, subtitles=tracks,
                queue_url=urls.api("queue", root, parts[:-1]) if kind == "audio" else "")
        if not as_text and kind == "pdf":
            return web.pdf_viewer_page(ctx, info.name, raw_url=urls.raw(root, parts), download_url=download, back_url=back,
                                       progress_url=urls.api("progress", root, parts))
        # text: known text types, anything that looks like text, or whatever the user asked to see as text
        page = text_page(user, root, parts, info, as_text) if (
            as_text or kind in ("text", "other", "markdown", "table")) else None
        if page is not None:
            return page
        rows = [("Name", info.name), ("Type", info.mime), ("Size", web._size(info.size)),
                ("Modified", time.strftime("%Y-%m-%d %H:%M", time.localtime(clamp_time(info.mtime))))]
        note = "This looks like a binary file." if kind in ("text", "other", "markdown", "table") else ""
        return web.info_page(ctx, info.name, rows=rows, download_url=download, back_url=back, note=note,
                             text_url=urls.view(root, parts) + "?as=text")

    @guarded("web")
    async def view(request: Request, user):
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)
        kind = kinds.kind_of(info.name)
        if kind in ("epub", "comic"):
            return RedirectResponse(urls.read(root, parts), 303)
        as_text = request.query_params.get("as") == "text"
        if not as_text and kind == "text" and radio.is_radio_file(info.name):         # a station file opens in the radio player
            found = await run_in_threadpool(radio_view, user, root, parts, info)
            if found is not None:
                return HTMLResponse(found[0], headers={"Content-Security-Policy": found[1]})
        sheet = request.query_params.get("sheet", "")
        sheet = int(sheet) if sheet.isdigit() and len(sheet) < 6 else -1
        page = await run_in_threadpool(view_page, user, root, parts, info, kind, as_text, sheet)
        return HTMLResponse(page)

    @guarded("media")
    async def raw(request: Request, user):
        """Inline display for the types we chose to allow, each with the type WE state; never anything else."""
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)
        ext = kinds.extension(info.name)
        mime = kinds.INLINE_MIME.get(ext)
        if mime is None:
            raise NotFound("not shown inline")
        etag = file_etag(info)
        headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300", "ETag": etag}
        if ext in kinds.SANDBOXED:
            headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
        if not_modified(request, etag) and "range" not in request.headers:      # the five minutes are up and the file is the same: no second download
            return Response(status_code=304, headers=headers)
        return FileResponse(info.path, media_type=mime, headers=headers)       # no filename: displayed, not downloaded

    @guarded("web")
    async def stations_page(request: Request, user):
        """The radio picker or the TV picker (static/pickers): finds stations in a public catalogue and saves them into the user's
        upload folder. Served here (not as a static file) so its addresses can be filled in and its own content policy set."""
        kind = request.path_params["kind"]
        if kind not in stationsave.KINDS or not lib.uploads_enabled(user):
            raise NotFound("no such page")
        text = (STATIC_DIR / "pickers" / (kind + "-picker.html")).read_text(encoding="utf-8")
        for key, value in (("__STATIC__", urls.static("pickers/")), ("__VENDOR__", urls.static("vendor/")), ("__SAVE__", urls.stations_save()),
                           ("__BROWSE__", urls.browse(UPLOADS_ROOT, (stationsave.KINDS[kind],))), ("__BACK__", urls.settings()),
                           ("__RELAY__", "1" if cfg.relay else "0")):
            text = text.replace(key, escape_attr(value))
        csp = IPTV_CSP if kind == "tv" else RADIO_CSP.replace("connect-src 'self';", "connect-src 'self' https://*.api.radio-browser.info;", 1)
        return HTMLResponse(text, headers={"Content-Security-Policy": csp})

    relay_limits = relay.Limiter(cfg.relay_streams_user, cfg.relay_streams_total)
    vault_state = {"vault": None, "source": "", "problem": ""}
    if cfg.relay:                                            # stored logins and headers for protected streams (vault.py), encrypted at rest
        try:
            master, vault_source = vault.load_master(cfg.relay_key, cfg.data_dir)
            vault_state.update(vault=vault.Vault(master), source=vault_source)
        except vault.VaultError as e:
            vault_state["problem"] = str(e)
            log.warning("the relay's stored streams are off: %s", e)

    def stored_stream(user_name: str, name: str) -> tuple:
        """(entry, '') for the user's own stored stream `name`, or (None, a sentence saying why not). '' for a station that needs none."""
        if not name:
            return None, ""
        vlt = vault_state["vault"]
        if vlt is None:
            return None, "Stored streams are not available (%s)." % (vault_state["problem"] or "the relay is off")
        row = state.stream_get(user_name, name)
        if row is None:
            return None, 'This station needs the stored stream "%s", which is not set up. Add it under Settings, My streams.' % name
        blob, key_id = row
        if key_id != vlt.key_id:
            return None, 'The stored stream "%s" was stored with another key and cannot be opened. Add it again under Settings, My streams.' % name
        try:
            return vault.open_stored(vlt, state, user_name, name), ""        # bound to this user and name (an older entry is re-sealed so)
        except vault.VaultError:
            return None, 'The stored stream "%s" cannot be opened. Add it again under Settings, My streams.' % name

    def fetch_turn(username: str) -> asyncio.Semaphore:
        """`async with fetch_turn(name):` around a fetch the server makes for a user (a playlist, a pasted address): two at a time per user.
        The fetch has its own time limit (relay.fetch_body); this stops one user's pile of slow ones from taking every worker thread.
        Those who wait do it here on the event loop and hold no thread."""
        slot = fetch_slots.get(username)
        if slot is None:
            slot = fetch_slots[username] = asyncio.Semaphore(2)
        return slot

    async def hls_playlist(user, lease: str, address: str, stream: str = "", entry=None) -> Response:
        """The HLS playlist at `address` with every address in it replaced by a signed token that only this user can use (see relay.sign).
        Each fetch of a playlist renews the stream's lease, which counts against the stream limits."""
        if relay_limits.stopped(user.name, lease):
            return PlainTextResponse("This channel was stopped by the administrator.", 410)
        if not relay_limits.lease(user.name, lease):
            return PlainTextResponse("Too many streams are open through the server right now. Close one and try again.", 429,
                                     headers={"Retry-After": "10"})
        try:
            async with fetch_turn(user.name):
                data, _, final = await run_in_threadpool(relay.fetch_body, address, relay.MAX_PLAYLIST, entry)
        except relay.Refused as e:
            relay_limits.drop_lease(user.name, lease)
            return PlainTextResponse(e.message, e.status)
        if not relay.is_playlist(data):
            relay_limits.drop_lease(user.name, lease)
            return PlainTextResponse("That is not an HLS playlist.", 415)
        text = relay.rewrite_playlist(data.decode("utf-8", "replace"), final, lambda target: urls.relay_piece(relay.sign(target, user.name, lease, stream=stream)))
        return Response(text, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    KEY_NOTES = {"config": "The key that encrypts these comes from relay_key in the config.",
                 "file": "The key that encrypts these was made by pluteus and is kept in relay.key in the data folder. Keep it with your backups: "
                         "without it stored streams cannot be recovered.",
                 "memory": "There is no data folder, so the key, and everything stored here, lasts only until the server restarts."}

    @guarded("web")
    async def my_streams(request: Request, user):
        """Settings > My streams: the user's own stored logins and headers for protected streams. Nothing stored is ever shown back."""
        vlt = vault_state["vault"]
        if not cfg.relay or vlt is None or not lib.uploads_enabled(user):
            raise NotFound("stored streams are off")
        message = error = ""
        if request.method == "POST":
            raw = await read_limited(request, 16384)
            if raw is None:
                return PlainTextResponse("Request too large", 413)
            form = _form(raw)
            try:
                if form.get("action") == "delete":
                    await run_in_threadpool(state.stream_delete, user.name, form.get("name", ""))
                    message = "Deleted."
                elif form.get("action") == "save":
                    name = vault.clean_name(form.get("name", ""))
                    entry = vault.clean_entry(form.get("login", ""), form.get("user", ""), form.get("password", ""), form.get("token", ""),
                                              form.get("headers", ""), form.get("hosts", ""))
                    have = [n for n, _, _ in await run_in_threadpool(state.stream_list, user.name)]
                    if len(have) >= 30 and name not in have:
                        raise ValueError("At most 30 stored streams.")
                    await run_in_threadpool(state.stream_put, user.name, name, vlt.seal(entry, user.name, name), vlt.key_id)
                    message = 'Saved "%s".' % name
            except ValueError as e:
                error = str(e)
        entries = []
        for name, blob, key_id in await run_in_threadpool(state.stream_list, user.name):
            status, shown = "ok", None
            if key_id != vlt.key_id:
                status = "other-key"
            else:
                try:
                    shown = vault.describe(vlt.open(blob, user.name, name))
                except vault.VaultError:
                    status = "damaged"
            entries.append({"name": name, "status": status, "shown": shown})
        return HTMLResponse(web.streams_page(ctx_for(user), entries, KEY_NOTES[vault_state["source"]], message, error))

    @guarded("media")
    async def relay_piece(request: Request, user):
        """One address from a playlist the server rewrote: a variant playlist, a segment, a key. Only a token made by the server for this
        user (and still valid) names it; a request cannot name an address of its own."""
        if not cfg.relay or not lib.uploads_enabled(user):
            raise NotFound("the relay is off")
        found = relay.verify(request.path_params["token"], user.name)
        if found is None:
            raise NotFound("that piece is no longer offered")
        address, lease, stream = found
        if lease and relay_limits.stopped(user.name, lease):
            return PlainTextResponse("This channel was stopped by the administrator.", 410)
        entry, problem = stored_stream(user.name, stream)
        if stream and entry is None:
            return PlainTextResponse(problem, 409)
        if not relay_limits.acquire_piece(user.name):
            return PlainTextResponse("Too many pieces at once.", 429, headers={"Retry-After": "2"})
        try:
            data, _, final = await run_in_threadpool(relay.fetch_body, address, relay.MAX_PIECE, entry)
            if relay.is_playlist(data):                         # a variant (media) playlist: rewritten again, and it renews the lease
                if lease and not relay_limits.lease(user.name, lease):
                    return PlainTextResponse("Too many streams are open through the server right now.", 429, headers={"Retry-After": "10"})
                text = relay.rewrite_playlist(data.decode("utf-8", "replace"), final,
                                              lambda target: urls.relay_piece(relay.sign(target, user.name, lease, stream=stream)))
                return Response(text, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
            return Response(data, media_type=relay.piece_type(data, final), headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
        except relay.Refused as e:
            return PlainTextResponse(e.message, e.status)
        finally:
            relay_limits.release_piece(user.name)

    @guarded("media")
    async def relay_stream(request: Request, user):
        """A radio station of a station file, played through the server: the page names the file and the number of the station (never an
        address), the server fetches that station's address with the guard in pluteus/relay.py and passes the audio on."""
        if not cfg.relay or not lib.uploads_enabled(user):
            raise NotFound("the relay is off")
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)
        if not radio.is_radio_file(info.name):
            raise NotFound("not a station file")
        try:
            number = int(request.query_params.get("i", "0"))
        except ValueError:
            raise NotFound("no such station")
        stations = await run_in_threadpool(radio.read_file_streams, info.path)
        if not 0 <= number < len(stations):
            raise NotFound("no such station")
        entry, problem = stored_stream(user.name, stations[number][2])      # a station that names a stored stream needs it (login, headers)
        if stations[number][2] and entry is None:
            return PlainTextResponse(problem, 409)
        if request.query_params.get("now") == "1":           # what the station is playing now (its ICY title); the audio is not carried
            playing = await run_in_threadpool(relay.now_playing, stations[number][1], stations[number][0], entry, user.name)
            return JSONResponse(playing, headers={"Cache-Control": "no-store"})
        if request.query_params.get("hls") == "1":           # a TV channel: its playlist, rewritten so every piece comes through the server
            return await hls_playlist(user, "%s/%s#%d" % (root, "/".join(parts), number), stations[number][1],
                                       stations[number][2], entry)
        return await relay_audio(user, "%s/%s#%d" % (root, "/".join(parts), number), stations[number][1], entry,
                                 ts=request.query_params.get("ts") == "1")

    async def relay_audio(user, label: str, url: str, entry, ts: bool = False):
        """Pass a station's audio on (the relay's one audio path: the web player and the Subsonic stream both come here). `ts`: the stream is an
        MPEG transport stream (a TV channel from an IPTV panel), carried the same way under the same limits; the channel page plays it."""
        if not relay_limits.acquire(user.name):
            return PlainTextResponse("Too many streams are open through the server right now. Close one and try again.", 429,
                                     headers={"Retry-After": "10"})
        opening = time.monotonic()
        try:
            connection, response, kind = await (run_in_threadpool(relay.open_stream, url, None, relay.TS, entry, relay.TS_TYPE) if ts else
                                                run_in_threadpool(relay.open_stream, url, None, relay.AUDIO, entry))
        except relay.Refused as e:
            relay_limits.release(user.name)
            return PlainTextResponse(e.message, e.status)
        except BaseException:
            relay_limits.release(user.name)
            raise

        handle = relay_limits.register(user.name, label, "tv" if ts else "radio")
        handle["opened"] = time.monotonic() - opening                 # how long the source took to answer

        async def pump():
            try:
                while not handle["stop"]:                    # the admin's Stop sets the flag
                    began = time.monotonic()
                    chunk = await run_in_threadpool(relay.read_chunk, response)
                    waited = time.monotonic() - began       # the SOURCE was silent this long (a live stream never pauses for a second)
                    if waited > relay.STALL_SECONDS and chunk:
                        handle["stalls"] += 1
                        handle["longest"] = max(handle["longest"], waited)
                    if not chunk:
                        break
                    handle["bytes"] += len(chunk)
                    sent = time.monotonic()
                    yield chunk
                    if time.monotonic() - sent > relay.STALL_SECONDS:        # the BROWSER'S connection (or the proxy) took this long to take it
                        handle["slow_client"] += 1
            finally:                                         # the listener left, the stream ended or stalled: nothing stays open
                try:
                    connection.close()
                except Exception:                            # noqa: BLE001
                    pass
                seconds = max(0.001, time.time() - handle["since"])
                debug.record({"method": "RELAY", "target": label, "status": "ended", "client": "-",
                              "note": "%.0f s, %d kB, average %.0f kB/s, opened in %.2f s, source stalls %d (longest %.1f s), slow browser connection %d times"
                                      % (seconds, handle["bytes"] // 1024, handle["bytes"] / 1024 / seconds, handle["opened"], handle["stalls"],
                                         handle["longest"], handle["slow_client"])})
                relay_limits.unregister(handle)
                relay_limits.release(user.name)
        return StreamingResponse(pump(), media_type=kind, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @guarded("web")
    async def stations_missing(request: Request, user):
        """The station files of Radio/ or IPTV/ (the user's upload folder) that have no logo beside them, for the picker's
        "Fetch missing logos"."""
        if not lib.uploads_enabled(user):
            raise NotFound("no upload folder")
        try:
            found = await run_in_threadpool(stationsave.missing, lib, user, request.query_params.get("kind", ""))
        except ValueError:
            return JSONResponse({"error": "The request was not understood."}, 400)
        return JSONResponse({"items": found})

    @guarded("web")
    async def stations_logos(request: Request, user):
        """Fetch the logos the picker found for existing station files and save them beside those files."""
        if not lib.uploads_enabled(user):
            raise NotFound("no upload folder")
        raw = await read_limited(request, 100_000)
        if raw is None:
            return JSONResponse({"error": "That is too many at once."}, 413)
        try:
            data = json.loads(raw.decode("utf-8"))
            async with upload_turn(user.name):
                result = await run_in_threadpool(stationsave.apply_logos, lib, cfg.upload_quota_mb, user, data.get("kind", ""), data.get("items"))
        except (ValueError, UnicodeDecodeError, AttributeError):
            return JSONResponse({"error": "The request was not understood."}, 400)
        except uploads.UploadError as e:
            return JSONResponse({"error": "Not saved: %s." % web.UPLOAD_MESSAGES.get(e.code, "something went wrong")}, 400)
        return JSONResponse(result)

    @guarded("web")
    async def station_logo(request: Request, user):
        """Set (or replace) the picture of one station file in the user's own upload folder: the raw picture is the body. It is checked and
        re-made as a small PNG or JPEG (fetchimage.small_picture), and saved beside the station file, which is where a logo lives."""
        root = request.path_params["root"]
        parts = _parts(request.path_params.get("path", ""))
        if root != UPLOADS_ROOT or not parts or not radio.is_radio_file(parts[-1]) or not lib.uploads_enabled(user):
            raise NotFound("no such station file")
        raw = await read_limited(request, LOGO_UPLOAD_MAX)
        if raw is None:
            return JSONResponse({"error": "That picture is too large."}, 413)

        def save() -> str:
            folder, name = lib.upload_entry(user, parts)          # every part checked, the last one too (no separator, no excluded name)
            path = os.path.join(folder, name)
            if not os.path.isfile(longpath(path)) or os.path.islink(longpath(path)):
                raise NotFound("no such station file")
            try:
                data, ext = fetchimage.small_picture(raw, LOGO_UPLOAD_SIDE)
            except fetchimage.Refused:
                raise ValueError("picture")
            old = radio.find_logo(path)
            if cfg.upload_quota_mb:
                freed = os.path.getsize(longpath(old)) if old else 0
                left = cfg.upload_quota_mb * 1024 * 1024 - uploads.tree_size(lib.upload_base(user)) + freed
                if len(data) > max(0, left):
                    raise uploads.UploadError("quota")
            stem = os.path.splitext(parts[-1])[0]
            uploads.write_atomic(folder, stem + "." + ext, data)
            if old and os.path.basename(old) != stem + "." + ext:          # a picture of another type that was there is replaced, not kept beside it
                try:
                    os.remove(longpath(old))
                except OSError:
                    pass
            return urls.cover(root, parts) + "?t=%d" % time.time()
        try:
            async with upload_turn(user.name):
                return JSONResponse({"url": await run_in_threadpool(save)})
        except ValueError:
            return JSONResponse({"error": "That is not a picture pluteus can use (PNG, JPEG or WebP)."}, 400)
        except uploads.UploadError as e:
            return JSONResponse({"error": "Not saved: %s." % web.UPLOAD_MESSAGES.get(e.code, "something went wrong")}, 400)

    @guarded("web")
    async def stations_parse(request: Request, user):
        """The channels of an IPTV playlist (an M3U): pasted or read from a file by the browser ({"text": ...}), or fetched by the server from an
        address ({"url": ...}, only with the relay on, and only from a public address or a host listed in relay_allow). Returns them for the picker
        to show; nothing is saved here."""
        if not lib.uploads_enabled(user):
            raise NotFound("no upload folder")
        raw = await read_limited(request, 5_000_000)
        if raw is None:
            return JSONResponse({"error": "That playlist is too large."}, 413)
        try:
            data = json.loads(raw.decode("utf-8"))
            text, url = data.get("text"), data.get("url")
        except (ValueError, UnicodeDecodeError, AttributeError):
            return JSONResponse({"error": "The request was not understood."}, 400)
        if url:
            if not cfg.relay:
                return JSONResponse({"error": "The server fetches a playlist only when the relay is on (relay = true). Download the file and choose it instead."}, 400)
            try:
                async with fetch_turn(user.name):
                    body, _, _ = await run_in_threadpool(relay.fetch_body, str(url).strip(), m3uimport.MAX_TEXT)
            except relay.Refused as e:
                return JSONResponse({"error": e.message}, 400 if e.status < 500 else 502)
            text = body.decode("utf-8-sig", "replace")
        if not isinstance(text, str) or "#EXTINF" not in text.upper():
            return JSONResponse({"error": "That does not look like an IPTV playlist (no #EXTINF lines)."}, 400)
        return JSONResponse(await run_in_threadpool(m3uimport.parse, text))

    @guarded("web")
    async def stations_save(request: Request, user):
        """Write the ticked stations as .m3u files into the user's upload folder (Radio/ or IPTV/)."""
        if not lib.uploads_enabled(user):
            raise NotFound("no upload folder")
        raw = await read_limited(request, 400_000)
        if raw is None:
            return JSONResponse({"error": "That is too many at once."}, 413)
        try:
            data = json.loads(raw.decode("utf-8"))
            result = await run_in_threadpool(stationsave.save, lib, cfg.upload_quota_mb, user, data)
        except (ValueError, UnicodeDecodeError):
            return JSONResponse({"error": "The request was not understood."}, 400)
        except uploads.UploadError as e:
            return JSONResponse({"error": "Not saved: %s." % web.UPLOAD_MESSAGES.get(e.code, "something went wrong")}, 400)
        return JSONResponse(result)

    @guarded("web")
    async def shell(request: Request, user):
        """The outer page with the player and the site in a frame. ?go= is where the frame starts: a path on this site only."""
        go = request.query_params.get("go", "")
        ok = (go.startswith(urls.base + "/") and not go.startswith(urls.base + "//") and not go.startswith(urls.shell())
              and chr(92) not in go and all(c >= " " for c in go))
        # the player in the shell plays radio streams, and the sound of a TV channel (hls.js, loaded when needed), from other servers:
        # this page may load media and reach stream servers (nothing else)
        return HTMLResponse(web.shell_page(ctx_for(user), go if ok else urls.home()), headers={"Content-Security-Policy": IPTV_CSP})

    @guarded("web")
    async def queue(request: Request, user):
        """Every audio file of a folder and (unless the user switched it off in Settings) the folders below it, in play order, for the player
        in the shell. With ?mix=1 (the Shuffle button) the list is for a random order and leaves out what a mix never includes: a folder below
        the one you pressed Shuffle in that holds a no-shuffle marker file (it and everything below it), and .m4b audiobooks."""
        root = request.path_params["root"]
        parts = _parts(request.path_params.get("path", ""))
        mix = request.query_params.get("mix") == "1"
        max_depth = 6 if state.get_prefs(user.name).get("queue_subfolders", True) is not False else 0

        def marked(here: tuple) -> bool:
            try:
                folder = lib.folder_path(user, root, here)
            except (NotFound, PathError, OSError):
                return False
            return any(os.path.isfile(os.path.join(folder, name)) for name in NO_SHUFFLE_MARKERS)

        has_note: dict = {}

        def about_for(here: tuple) -> str:
            return about_url(user, root, here, has_note)

        def build():
            found, visited = [], [0]

            def walk(here: tuple, depth: int):
                if depth > max_depth or visited[0] >= 600 or len(found) >= 2000:
                    return
                if mix and depth > 0 and marked(here):
                    return
                visited[0] += 1
                entries = lib.list_dir(user, root, here, True, False)
                # this folder's listing already says whether it has a note: the "About" link needs no second listing of it (on a slow drive that
                # second listing of every album folder doubled the time "Play all" took)
                has_note[here] = (any(not e.is_dir and e.name.lower() in NOTE_TOP for e in entries)
                                  or (root != UPLOADS_ROOT and lib.uploads_enabled(user) and notes.has_overlay(lib, user, root, here)))
                for e in entries:
                    if mix and e.name.lower().endswith(".m4b"):
                        continue
                    if not e.is_dir and kinds.kind_of(e.name) == "audio" and len(found) < 2000:
                        item = {"title": os.path.splitext(e.name)[0], "url": urls.raw(root, e.parts),
                                "view": urls.view(root, e.parts), "folder": lib.display_name(here[-1]) if here else root}
                        about = about_for(here)
                        if about:                                  # the player bar's link: the note about the artist, album or author
                            item["page"], item["linkText"] = about, "About"
                        found.append(item)
                for e in entries:
                    if e.is_dir:
                        walk(e.parts, depth + 1)
            walk(parts, 0)
            return found, len(found) >= 2000 or visited[0] >= 600
        found, truncated = await run_in_threadpool(build)
        return JSONResponse({"items": found, "truncated": truncated})

    @guarded("media")
    async def subs(request: Request, user):
        """Subtitle number i of a video (a .srt or .vtt next to it), as WebVTT. Chosen by number, never by a name."""
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)
        if kinds.kind_of(info.name) != "video":
            raise NotFound("not a video")
        try:
            index = int(request.query_params.get("i", "0"))
        except ValueError:
            raise NotFound("no such subtitle")
        found = await run_in_threadpool(subtitles.find, info.path)
        if not 0 <= index < len(found):
            raise NotFound("no such subtitle")
        text = await run_in_threadpool(subtitles.to_vtt, found[index][0])
        headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300",
                   "Content-Security-Policy": "sandbox; default-src 'none'"}
        return Response(text, media_type="text/vtt; charset=utf-8", headers=headers)

    @guarded("media")
    async def cover(request: Request, user):
        """The picture of an audio or video file: the one inside it, else cover.jpg / folder.jpg of its folder."""
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        def find():
            try:                                                # a file: its own picture, else its folder's
                info = lib.file_info(user, root, parts, cfg.show_all_files)
                if radio.is_radio_file(info.name):                  # a station file: the picture beside it (its logo)
                    return radio.read_logo(info.path)
                return mediainfo.read_cover(info.path) if kinds.kind_of(info.name) in ("audio", "video") else None
            except NotFound:                                    # a folder: folder.jpg, cover.jpg ...
                return mediainfo.read_folder_cover(lib.folder_path(user, root, parts))
        found = await run_in_threadpool(find)
        if found is None:
            raise NotFound("no cover")
        data, mime = found
        etag = '"%s"' % hashlib.sha1(data).hexdigest()[:20]
        headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400", "ETag": etag}
        if not_modified(request, etag):
            return Response(status_code=304, headers=headers)
        return Response(data, media_type=mime, headers=headers)

    def attachment(name: str) -> str:
        """Content-Disposition for a download of something named by an archive: a safe local name, never the entry's own."""
        safe = uploads.sanitize_name(name) or "file"
        ascii_name = safe.encode("ascii", "replace").decode("ascii").replace("?", "_").replace('"', "_")
        return 'attachment; filename="%s"; filename*=UTF-8\'\'%s' % (ascii_name, quote(safe))

    @guarded("web")
    async def zip_entry(request: Request, user):
        """One entry of a zip file: as=dl downloads it, as=raw shows an image, as=text opens the text viewer.
        The entry is chosen by its number (i), never by a name, and everything is size-checked while it is read."""
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)
        if kinds.kind_of(info.name) != "archive":
            raise NotFound("not a zip file")
        try:
            index = int(request.query_params.get("i", ""))
        except ValueError:
            raise PathError("i must be a number")
        mode = request.query_params.get("as", "dl")
        try:
            facts = await run_in_threadpool(ziputil.entry_facts, info.path, index)
            base = facts["name"].replace(chr(92), "/").rsplit("/", 1)[-1]
            if mode == "dl":
                if facts["size"] > ziputil.MAX_DOWNLOAD_BYTES:
                    return PlainTextResponse("That entry is too large to download through the page.", 413)
                return StreamingResponse(ziputil.stream_entry(info.path, index), media_type="application/octet-stream",
                                         headers={"Content-Disposition": attachment(base),
                                                  "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
            if mode == "raw":
                ext = kinds.extension(base)
                if ext not in kinds.IMAGE:
                    raise NotFound("not an image")
                data = await run_in_threadpool(ziputil.read_entry, info.path, index, ziputil.MAX_IMAGE_BYTES)
                headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"}
                if ext in kinds.SANDBOXED:
                    headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
                return Response(data, media_type=kinds.IMAGE[ext], headers=headers)
            if mode == "text":
                data, cut = await run_in_threadpool(ziputil.read_head, info.path, index, cfg.text_view_kb * 1024)
                if textview.looks_binary(data):
                    return PlainTextResponse("That entry looks like a binary file: download it instead.", 415)
                text, encoding = textview.decode(data, cut)
                return HTMLResponse(web.text_viewer_page(
                    ctx_for(user), base, text=text, encoding=encoding, size=facts["size"], shown=len(data), truncated=cut,
                    download_url=urls.zip_entry(root, parts, index, "dl"), back_url=urls.view(root, parts), forced=False))
            raise PathError("unknown mode")
        except ziputil.ZipError as e:
            return PlainTextResponse(str(e).capitalize() + ".", 422)

    @guarded("media")
    async def cbz_page(request: Request, user):
        """One page of a comic, read straight out of the archive. 0-based: ?page=0 is the first page."""
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        try:
            number = int(request.query_params.get("page", "0"))
        except ValueError:
            raise PathError("page must be a number")
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)
        if kinds.kind_of(info.name) != "comic":
            raise NotFound("not a comic archive")
        external = root != UPLOADS_ROOT
        try:
            pages = await run_in_threadpool(meta.pages_for, info, external)
            if not 0 <= number < len(pages):
                raise NotFound("no such page")
            etag = '"%s"' % hashlib.md5(("%s-%s-%d" % (info.size, info.mtime, number)).encode(),
                                        usedforsecurity=False).hexdigest()
            headers = {"ETag": etag, "Cache-Control": "private, max-age=86400"}     # a page never changes
            if not_modified(request, etag):
                return Response(status_code=304, headers=headers)
            data = await run_in_threadpool(cbz.read_page, info.path, pages[number], cbz.MAX_PAGE_BYTES, external)
        except CbzError as e:
            return PlainTextResponse("Cannot read this page (%s)" % e, 422)
        return Response(data, media_type=cbz.mime_for(pages[number]), headers=headers)

    def cover_source(info, root: str):
        """(bytes, mime) of the picture that stands for a book: the cover of an EPUB, the first page of a comic, the picture of a song."""
        kind = kinds.kind_of(info.name)
        if kind == "image":
            return thumbs.image_file(info.path)
        if kind == "epub":
            return thumbs.epub_cover(info.path)
        if kind == "comic":
            external = root != UPLOADS_ROOT
            pages = meta.pages_for(info, external)
            if not pages:
                return None
            data = cbz.read_page(info.path, pages[0], cbz.MAX_PAGE_BYTES, external)
            mime = mediainfo.sniff_image(data)
            return (data, mime) if mime else None
        if kind in ("audio", "video"):
            return mediainfo.read_cover(info.path)
        return None

    def make_thumb(info, root: str, width: int):
        key = "%s|%s|%s|%d" % (info.path, info.size, info.mtime, width)
        hit = thumb_cache.get(key)
        if hit is not None:
            return hit, "image/jpeg"
        with thumb_gate:                                        # a few at a time: each one decodes a whole picture in memory
            hit = thumb_cache.get(key)                          # another request may have made it while this one waited
            if hit is not None:
                return hit, "image/jpeg"
            try:
                found = cover_source(info, root)
            except (CbzError, OSError):
                found = None
            if found is None:
                return None
            small = thumbs.scaled(found[0], width)
        if small is None:                                       # no Pillow: the original picture, as it is
            return found if len(found[0]) <= mediainfo.MAX_COVER else None
        if small is False:                                      # unreadable or too big to decode safely: no cover
            return None
        thumb_cache.put(key, small[0])
        return small

    async def make_thumb_in_turn(info, root: str, width: int):
        """make_thumb with the waiting done HERE, on the event loop. A page of covers asks for fifty at once; if each waited for its turn
        inside a worker thread (as they once did), the waiting ones would hold every thread and the rest of the site would stand still."""
        key = "%s|%s|%s|%d" % (info.path, info.size, info.mtime, width)
        hit = await run_in_threadpool(thumb_cache.get, key)
        if hit is not None:
            return hit, "image/jpeg"
        async with thumb_turns:
            return await run_in_threadpool(make_thumb, info, root, width)

    @guarded("media")
    async def thumb(request: Request, user):
        """A small JPEG of a book's cover (?w= the width in pixels), for the OPDS feeds."""
        if not cfg.thumbnails:
            raise NotFound("thumbnails are switched off")
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)
        width = thumbs.clamp_width(request.query_params.get("w", ""))
        etag = '"%s"' % hashlib.sha1(("%s|%s|%d" % (info.size, info.mtime, width)).encode()).hexdigest()[:20]
        headers = {"ETag": etag, "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"}
        if not_modified(request, etag):                         # before any picture is read: the client already has this one
            return Response(status_code=304, headers=headers)
        found = await make_thumb_in_turn(info, root, width)
        if found is None:
            raise NotFound("no cover")
        data, mime = found
        return Response(data, media_type=mime, headers=headers)

    def covers_for(root: str, entry):
        """The two cover links (small, larger) of a book entry in a feed, for the kinds that have a picture."""
        if not cfg.thumbnails or kinds.kind_of(entry.name) not in ("epub", "comic", "audio"):
            return None
        base = urls.thumb(root, entry.parts)
        return base + "?w=160", base + "?w=600"

    @guarded("api")
    async def bookmarks(request: Request, user):
        """Bookmarks in one audio or video file, per user: GET lists, POST {position, note} adds, DELETE ?id= removes."""
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)
        if kinds.kind_of(info.name) not in ("audio", "video"):
            raise NotFound("not audio or video")
        path = "/".join(parts)
        if request.method == "POST":
            raw_body = await read_limited(request, 2048)
            try:
                body = json.loads(raw_body if raw_body is not None else b"")
                position, note = float(body["position"]), str(body.get("note", ""))[:200]
            except (ValueError, KeyError, TypeError):
                return JSONResponse({"error": "invalid bookmark"}, 400)
            if not 0 <= position < 10_000_000:
                return JSONResponse({"error": "invalid position"}, 400)
            made = await run_in_threadpool(state.add_bookmark, user.name, root, path, position, note)
            if made is None:
                return JSONResponse({"error": "too many bookmarks in this file"}, 400)
            return JSONResponse({"id": made}, 201)
        if request.method == "DELETE":
            try:
                wanted = int(request.query_params.get("id", ""))
            except ValueError:
                return JSONResponse({"error": "id must be a number"}, 400)
            await run_in_threadpool(state.delete_bookmark, user.name, wanted)
            return JSONResponse({"ok": True})
        return JSONResponse({"bookmarks": await run_in_threadpool(state.list_bookmarks, user.name, root, path)})

    @guarded("api")
    async def progress(request: Request, user):
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)   # none for files you cannot see
        path = "/".join(await run_in_threadpool(lib.canonical_parts, user, root, info, parts))
        if request.method == "PUT":
            if "application/json" not in request.headers.get("content-type", ""):
                return JSONResponse({"error": "a JSON body is required"}, 415)
            raw = await read_limited(request, 8192)
            if raw is None:
                return JSONResponse({"error": "body too large"}, 413)
            try:
                data = json.loads(raw)
                locator, percent = data["locator"], float(data["percent"])
            except (ValueError, KeyError, TypeError):
                return JSONResponse({"error": "expected {locator, percent}"}, 400)
            if not isinstance(locator, str) or not locator or len(locator) > 2048 or percent != percent:
                return JSONResponse({"error": "invalid locator or percent"}, 400)
            def store() -> None:                                  # on a worker thread: a write waits for the disk, the event loop must not
                state.put_progress(user.name, root, path, locator, percent)
                if percent >= 0.98:                               # finished: it leaves the "Read next" list by itself
                    state.shelf_remove(user.name, "next", root, path)
            await run_in_threadpool(store)
            return JSONResponse({"ok": True})
        return JSONResponse(await run_in_threadpool(state.get_progress, user.name, root, path) or {})

    # ---- OPDS and downloads (reader apps) ---------------------------------------------
    SHELF_TITLES = {"favourite": "Favourites", "next": "Read next"}

    @guarded("basic")
    async def opds_root(request: Request, user):
        now = time.time()
        shelves_with_items = [s for s in ("next", "favourite") if await run_in_threadpool(state.shelf_list, user.name, s)]
        if opds2.wants(request):
            nav = [opds2.nav_link(SHELF_TITLES[s], urls.opds_shelf(s)) for s in shelves_with_items]
            nav += [opds2.nav_link(r.name, urls.opds(r.name)) for r in lib.roots_for(user)]
            body = opds2.feed(title="Library", self_href=urls.opds(), start_href=urls.opds(), navigation=nav, publications=[])
            return Response(body, media_type=opds2.TYPE, headers={"Vary": "Accept"})
        entries = [opds.nav_entry(SHELF_TITLES[s], "urn:pluteus:shelf:" + s, urls.opds_shelf(s), now) for s in shelves_with_items]
        entries += [opds.nav_entry(r.name, "urn:pluteus:" + r.name, urls.opds(r.name), now)
                    for r in lib.roots_for(user)]
        body = opds.build_feed(title="Library", feed_id="urn:pluteus:root", self_href=urls.opds(),
                               start_href=urls.opds(), updated=now, entries=entries)
        return Response(body, media_type=opds.NAV_TYPE)

    def page_streams(user, root: str, shown: list) -> dict:
        """OPDS-PSE data for the comics on this feed page: {path: link details}. Comics whose page list cannot be
        read simply get no stream link (they stay downloadable)."""
        pages_by_path = meta.lookup_pages(shown, root != UPLOADS_ROOT)
        if not pages_by_path:
            return {}
        comics = [e for e in shown if e.path in pages_by_path]
        rows = state.progress_rows(user.name, root, ["/".join(e.parts) for e in comics])
        out = {}
        for e in comics:
            pages = pages_by_path[e.path]
            info = {"href": urls.cbz(root, e.parts) + "?page={pageNumber}", "count": len(pages),
                    "mime": cbz.mime_for(pages[0])}
            row = rows.get("/".join(e.parts))
            found = re.fullmatch(r"page:(\d+)", row["locator"]) if row else None
            if found:                                              # our 0-based page index -> the spec's 1-based lastRead
                info["last_read"] = min(len(pages), int(found.group(1)) + 1)
                info["last_read_date"] = row["updated"]
            out[e.path] = info
        return out

    def shelf_feed(user, name: str, as_json: bool) -> Response:
        """One shelf as an OPDS feed: books to download (or page-stream), folders to open."""
        found = shelf_entries(user, name)
        files = [SimpleNamespace(name=i.name, path=i.path, size=i.size, mtime=i.mtime, parts=parts, is_dir=False, root=row["root"])
                 for row, parts, i in found if i is not None]
        metas = meta.lookup_many(files)
        streams: dict = {}
        if cfg.opds_pse:
            for root in {f.root for f in files}:
                streams.update(page_streams(user, root, [f for f in files if f.root == root]))
        by_path = {f.path: f for f in files}
        title, here = SHELF_TITLES[name], urls.opds_shelf(name)
        nav, books, atom = [], [], []
        for row, parts, i in found[:60]:
            root = row["root"]
            eid = "urn:pluteus:" + root + ":" + "/".join(parts)
            if i is None:
                label = lib.display_name(parts[-1])
                nav.append(opds2.nav_link(label, urls.opds(root, parts)))
                atom.append(opds.nav_entry(label, eid, urls.opds(root, parts), time.time()))
                continue
            f = by_path[i.path]
            mime = MIME_TYPES.get(os.path.splitext(f.name)[1].lower(), "application/octet-stream")
            label, cover = f.name.rsplit(".", 1)[0], covers_for(root, f)
            books.append(opds2.publication(label, eid, urls.download(root, parts), mime, clamp_time(f.mtime), metas.get(f.path),
                                           streams.get(f.path), cover))
            atom.append(opds.book_entry(label, eid, urls.download(root, parts), mime, f.mtime, f.size, metas.get(f.path),
                                        streams.get(f.path), cover))
        if as_json:
            body = opds2.feed(title=title, self_href=here, start_href=urls.opds(), up_href=urls.opds(), navigation=nav,
                              publications=books)
            return Response(body, media_type=opds2.TYPE, headers={"Vary": "Accept"})
        body = opds.build_feed(title=title, feed_id="urn:pluteus:shelf:" + name, self_href=here, start_href=urls.opds(),
                               updated=time.time(), entries=atom, up_href=urls.opds())
        kind = opds.ACQ_TYPE if books else opds.NAV_TYPE
        return Response(body, media_type=kind, headers={"Vary": "Accept"})

    @guarded("basic")
    async def opds_shelf(request: Request, user):
        name = request.path_params["shelf"]
        if name not in SHELF_TITLES:
            raise NotFound("no such shelf")
        return await run_in_threadpool(shelf_feed, user, name, opds2.wants(request))

    @guarded("basic")
    async def opds_folder(request: Request, user):
        root = request.path_params["root"]
        parts = _parts(request.path_params.get("path", ""))
        listing = await run_in_threadpool(lib.list_dir, user, root, parts, False, False)    # names only: see with_stats
        listing = opds.linkable(listing)                # one name that is not valid Unicode must not fail the whole feed
        shown, page, pages = opds.paginate(listing, _page_number(request), cfg.page_size)
        shown = await run_in_threadpool(lib.with_stats, shown)                              # size and date of this page only
        here = urls.opds(root, parts)
        metas = await run_in_threadpool(meta.lookup_many, shown)
        streams = await run_in_threadpool(page_streams, user, root, shown) if cfg.opds_pse else {}
        if opds2.wants(request):
            nav, books = [], []
            for e in shown:
                if e.is_dir:
                    nav.append(opds2.nav_link(e.display, urls.opds(root, e.parts)))
                else:
                    mime = MIME_TYPES.get(os.path.splitext(e.name)[1].lower(), "application/octet-stream")
                    books.append(opds2.publication(e.name.rsplit(".", 1)[0], "urn:pluteus:" + root + ":" + "/".join(e.parts),
                                                   urls.download(root, e.parts), mime, clamp_time(e.mtime), metas.get(e.path),
                                                   streams.get(e.path), covers_for(root, e)))
            body = opds2.feed(title=lib.display_name(parts[-1]) if parts else root, self_href=with_page(here, page),
                              start_href=urls.opds(), navigation=nav, publications=books,
                              up_href=urls.opds(root, parts[:-1]) if parts else urls.opds(),
                              next_href=with_page(here, page + 1) if page < pages else None,
                              prev_href=with_page(here, page - 1) if page > 1 else None,
                              page=page, per_page=cfg.page_size, total=len(listing))
            return Response(body, media_type=opds2.TYPE, headers={"Vary": "Accept"})
        entries = []
        for e in shown:
            eid = "urn:pluteus:" + root + ":" + "/".join(e.parts)
            if e.is_dir:
                entries.append(opds.nav_entry(e.display, eid, urls.opds(root, e.parts), e.mtime))
            else:
                mime = MIME_TYPES.get(os.path.splitext(e.name)[1].lower(), "application/octet-stream")
                entries.append(opds.book_entry(e.name.rsplit(".", 1)[0], eid,
                                               urls.download(root, e.parts), mime, e.mtime, e.size,
                                               metas.get(e.path), streams.get(e.path), covers_for(root, e)))
        up = urls.opds(root, parts[:-1]) if parts else urls.opds()
        updated = max((clamp_time(e.mtime) for e in shown), default=time.time())            # the newest entry on this page
        body = opds.build_feed(
            title=lib.display_name(parts[-1]) if parts else root,
            feed_id="urn:pluteus:" + root + ":" + "/".join(parts),
            self_href=with_page(here, page), start_href=urls.opds(), updated=updated,
            entries=entries, up_href=up,
            next_href=with_page(here, page + 1) if page < pages else None,
            prev_href=with_page(here, page - 1) if page > 1 else None)
        kind = opds.ACQ_TYPE if any(not e.is_dir for e in shown) else opds.NAV_TYPE
        return Response(body, media_type=kind)

    @guarded("basic")
    async def download(request: Request, user):
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)
        # Always a download, never displayed in our origin: unknown and active types (html, svg, ...) cannot run here.
        # A script or a stylesheet is sent as plain bytes: "attachment" does not stop a page from naming this address in a <script src>,
        # and the page policy allows scripts from our own origin, so an uploaded .js must never be served AS a script.
        mime = "application/octet-stream" if (info.mime or "").split(";")[0].strip().lower() in _ACTIVE_TYPES else info.mime
        etag = file_etag(info)
        if not_modified(request, etag) and "range" not in request.headers:
            return Response(status_code=304, headers={"ETag": etag})
        return FileResponse(info.path, media_type=mime, filename=info.name, headers={"ETag": etag})

    routes = [
        Route("/healthz", healthz),
        Route("/status", status_page),
        Route("/static/{path:path}", static),
        Route("/favicon.ico", favicon),
        Route("/theme/{name}/{path:path}", theme_file),
        Route("/login", login_form, methods=["GET"]),
        Route("/login", login_submit, methods=["POST"]),
        Route("/logout", logout, methods=["POST"]),
        Route("/", home),
        Route("/dismiss/{root}/{path:path}", dismiss, methods=["POST"]),
        Route("/settings", settings, methods=["GET", "POST"]),
        Route("/browse/{root}", browse),
        Route("/browse/{root}/{path:path}", browse),
        Route("/read/{root}/{path:path}", read),
        Route("/view/{root}/{path:path}", view),
        Route("/raw/{root}/{path:path}", raw),
        Route("/cover/{root}/{path:path}", cover),
        Route("/subs/{root}/{path:path}", subs),
        Route("/shell", shell),
        Route("/relay/{root}/{path:path}", relay_stream),
        Route("/relay-piece/{token}", relay_piece),
        Route("/settings/streams", my_streams, methods=["GET", "POST"]),
        Route("/stations/{kind}", stations_page),
        Route("/api/stations", stations_save, methods=["POST"]),
        Route("/api/stations/parse", stations_parse, methods=["POST"]),
        Route("/api/folder-note/{root}", folder_note),
        Route("/api/folder-note/{root}/{path:path}", folder_note),
        Route("/api/stations/missing", stations_missing),
        Route("/api/stations/logos", stations_logos, methods=["POST"]),
        Route("/api/station-logo/{root}/{path:path}", station_logo, methods=["POST"]),
        Route("/api/queue/{root}/{path:path}", queue),
        Route("/api/queue/{root}", queue),
        Route("/zip/{root}/{path:path}", zip_entry),
        Route("/cbz/{root}/{path:path}", cbz_page),
        Route("/thumb/{root}/{path:path}", thumb),
        Route("/manifest.webmanifest", manifest),
        Route("/sw.js", service_worker),
        Route("/join/{token}", join),
        Route("/share", share, methods=["POST"]),
        Route("/note/{root}", note_edit, methods=["GET", "POST"]),
        Route("/note/{root}/{path:path}", note_edit, methods=["GET", "POST"]),
        Route("/upload/{root}", upload, methods=["POST"]),
        Route("/upload/{root}/{path:path}", upload, methods=["POST"]),
        Route("/files/{op}/{root}", file_op, methods=["POST"]),
        Route("/files/{op}/{root}/{path:path}", file_op, methods=["POST"]),
        Route("/api/progress/{root}/{path:path}", progress, methods=["GET", "PUT"]),
        Route("/api/shelf/{shelf}/{root}/{path:path}", shelf, methods=["POST", "DELETE"]),
        Route("/api/bookmarks/{root}/{path:path}", bookmarks, methods=["GET", "POST", "DELETE"]),
        Route("/opds-shelves/{shelf}", opds_shelf),
        Route("/opds", opds_root),
        Route("/opds/", opds_root),
        Route("/opds/{root}", opds_folder),
        Route("/opds/{root}/{path:path}", opds_folder),
        Route("/dl/{root}/{path:path}", download),
    ]
    if cfg.webdav:
        from .webdav import Dav
        dav = Dav(cfg, lib, urls)

        @guarded("basic")
        async def dav_handler(request: Request, user):
            return await run_in_threadpool(dav.handle, request, user)
        every = ["OPTIONS", "HEAD", "GET", "PROPFIND", "PROPPATCH", "PUT", "POST", "DELETE", "MKCOL", "COPY", "MOVE", "LOCK", "UNLOCK"]
        routes += [Route("/dav", dav_handler, methods=every), Route("/dav/", dav_handler, methods=every),
                   Route("/dav/{path:path}", dav_handler, methods=every)]

    class Throttle:
        """The Subsonic and KOReader logins share the web login's failure counting (same names, same locks)."""
        def wait(self, request, name):
            return limiter.wait_seconds(name, limiter_ip(request))

        def wait_key(self, request):
            return limiter.wait_seconds("", limiter_ip(request))

        def fail(self, request, name):
            note_failure(name, limiter_ip(request), "", False)

        def fail_key(self, request):
            limiter.failure_ip(limiter_ip(request))              # a wrong KEY counts against the address only

        def ok(self, request, name):
            """A real PASSWORD was proven for this name (never call it for an app key or a token made from one)."""
            limiter.success(name)

        def turn(self, name):
            """`async with throttle.turn(name):` around wait(), the password check and fail()/ok(): one check at a time per name."""
            return login_gate.turn(name)
    if cfg.subsonic:
        from .subsonic import Subsonic
        api = Subsonic(cfg, lib, state, auth, meta, Throttle())
        api.thumb_cache, api.thumb_gate = thumb_cache, thumb_gate
        routes.append(Route("/rest/{name}", api.handle, methods=["GET", "POST"]))
        if cfg.relay:
            async def subsonic_station(user, root, parts, number):
                """A Subsonic app playing a station of the radio list that needs the relay (plain http, or a stored login)."""
                if not lib.uploads_enabled(user):
                    return PlainTextResponse("The relay is not available to this user.", 404)
                info = await run_in_threadpool(lib.file_info, user, root, parts, True)
                stations = await run_in_threadpool(radio.read_file_streams, info.path)
                if not 0 <= number < len(stations):
                    return PlainTextResponse("No such station.", 404)
                entry, problem = stored_stream(user.name, stations[number][2])
                if stations[number][2] and entry is None:
                    return PlainTextResponse(problem, 409)
                return await relay_audio(user, "%s/%s#%d" % (root, "/".join(parts), number), stations[number][1], entry)
            api.relay_station = subsonic_station
    if cfg.kosync:
        from .kosync import KoSync
        routes.append(Route("/kosync/{route:path}", KoSync(auth, state, Throttle()).handle, methods=["GET", "PUT", "POST"]))
    def ereader_rows(user, root: str, entries) -> list:
        rows = []
        for e in entries:
            if e.is_dir:
                rows.append(("dir", lib.display_name(e.name), urls.ereader(root, e.parts), None))
            else:
                kind = "book" if ereader.readable(e.name) else "other"
                rows.append((kind, e.name, urls.download(root, e.parts), e.size if e.has_stat else None))
        return rows

    def ereader_view(user, root: str | None, parts: tuple, page: int) -> str:
        title = "Pluteus"
        if root is None:                                    # the start: Read next, then the libraries
            nxt = []
            for row, p, info in shelf_entries(user, "next", 60):
                if info is None:
                    nxt.append(("dir", lib.display_name(p[-1]), urls.ereader(row["root"], p), None))
                else:
                    nxt.append(("book" if ereader.readable(info.name) else "other", info.name, urls.download(row["root"], p), info.size))
            # what this user left unfinished in the web readers (phone, PC), as downloads; only what a Kobo can open.
            # The place in the book does not come along: the Kobo's own reader starts from the beginning.
            recent = [("book", c["name"], c["download"], c["size"]) for c in continue_reading(user) if ereader.readable(c["name"])]
            libs = [("dir", r.name, urls.ereader(r.name), None) for r in lib.roots_for(user)]
            sections = (([(web.RECENT_TITLE, recent)] if recent else []) + ([("Read next", nxt)] if nxt else [])
                        + [("Libraries", libs)])
            return ereader.page(title, "Tap a folder to open it, a book to download it.", sections, [])
        listing = lib.list_dir(user, root, parts, False, False)
        pages = max(1, -(-len(listing) // ereader.PER_PAGE))
        page = min(max(1, page), pages)
        shown = lib.with_stats(listing[(page - 1) * ereader.PER_PAGE: page * ereader.PER_PAGE])
        here = urls.ereader(root, parts)
        nav = [("Start", urls.ereader())]
        nav.append(("Up", urls.ereader(root, parts[:-1]) if parts else urls.ereader()))
        if page > 1:
            nav.append(("Previous", "%s?page=%d" % (here, page - 1)))
        if page < pages:
            nav.append(("Next", "%s?page=%d" % (here, page + 1)))
        where = " / ".join([root] + [lib.display_name(p) for p in parts]) + ("  (page %d of %d)" % (page, pages) if pages > 1 else "")
        name = lib.display_name(parts[-1]) if parts else root
        return ereader.page(name, where, [("", ereader_rows(user, root, shown))], nav)

    @guarded("web")
    async def ereader_page(request: Request, user):
        """The library for an e-reader's own web browser: plain pages, a tap on a book downloads it (pluteus/ereader.py)."""
        root = request.path_params.get("root")
        parts = _parts(request.path_params.get("path", ""))
        body = await run_in_threadpool(ereader_view, user, root, parts, _page_number(request))
        return HTMLResponse(body, headers={"Cache-Control": "no-store"})

    routes += [Route("/ereader", ereader_page), Route("/e", ereader_page), Route("/ereader/{root}", ereader_page),
               Route("/ereader/{root}/{path:path}", ereader_page)]

    if cfg.kobo:
        from .kobo import KoboSync

        class KoboLibrary:
            """What Kobo sync needs from the library, with this user's rights: the books of a shelf, one file, its cover and its metadata."""
            @staticmethod
            def books(user, shelf: str, most: int, per_folder: int) -> list:
                out = []
                for row, parts, info in shelf_entries(user, shelf, most):
                    if info is not None:
                        out.append((row["root"], parts, info, row["added"]))
                        continue
                    try:                                    # a folder on the shelf: the books directly inside it, in its order
                        listing = lib.list_dir(user, row["root"], parts, cfg.show_all_files, False)
                    except (NotFound, PathError, OSError):
                        continue
                    taken = 0
                    for e in listing:
                        if e.is_dir or not e.name.lower().endswith(".epub") or taken >= per_folder:
                            continue
                        found = KoboLibrary.file(user, row["root"], e.parts)
                        if found is not None:
                            out.append((row["root"], tuple(e.parts), found, row["added"]))
                            taken += 1
                return out

            @staticmethod
            def file(user, root: str, parts):
                try:
                    return lib.file_info(user, root, parts, cfg.show_all_files) if lib.has_root(user, root) else None
                except (NotFound, PathError, OSError):
                    return None

            @staticmethod
            def meta(info) -> dict:
                entry = SimpleNamespace(name=info.name, path=info.path, size=info.size, mtime=info.mtime, is_dir=False)
                return meta.lookup_many([entry]).get(info.path, {})

            @staticmethod
            async def cover(info, root: str, width: int):
                return await make_thumb_in_turn(info, root, width)

            display = staticmethod(lib.display_name)

        kobo_sync = KoboSync(cfg, auth, state, Throttle(), KoboLibrary())
        every_kobo = ["GET", "HEAD", "PUT", "POST", "DELETE"]
        routes += [Route("/kobo/{key}", kobo_sync.handle, methods=every_kobo),
                   Route("/kobo/{key}/{route:path}", kobo_sync.handle, methods=every_kobo)]
    cast_manager = None
    if cfg.cast:
        cast_manager = castdevices.Manager(cfg.cast_devices, castdevices.backends_for(cfg.cast_devices))
        cast_key = cast.load_key(cfg.data_dir)

        async def cast_json(request: Request) -> dict:
            raw = await read_limited(request, 16384)
            if raw is None:
                raise cast.CastError("That request is too large.", 413)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise cast.CastError("The request was not understood.")
            if not isinstance(data, dict):
                raise cast.CastError("The request was not understood.")
            return data

        def cast_number(data: dict, key: str, low: float, high: float, default=None) -> float:
            try:
                value = float(data.get(key)) if data.get(key) is not None else default
            except (TypeError, ValueError):
                value = None
            if value is None or not low <= value <= high:
                raise cast.CastError("%s must be a number from %g to %g." % (key, low, high))
            return value

        def cast_user(user) -> None:
            """Casting is for people who signed in: never the shared anonymous user, whom anyone on the network can be."""
            if cfg.anonymous_user and user.name == cfg.anonymous_user:
                raise NotFound("casting is not available to this user")

        def cast_origin(request: Request) -> str:
            """The address a device uses to reach this server: cast_media_base from the config, else the address the user opened the page with
            (the one that works for them is the likeliest to work for a device on the same network)."""
            if cfg.cast_media_base:
                return cfg.cast_media_base
            scheme, host = request.url.scheme, request.headers.get("host", "")
            if cfg.trust_proxy:
                scheme = request.headers.get("x-forwarded-proto", scheme).split(",")[0].strip()
                host = request.headers.get("x-forwarded-host", host).split(",")[0].strip()
            if scheme not in ("http", "https") or not re.fullmatch(r"[A-Za-z0-9.\[\]:-]+", host):
                raise cast.CastError("Could not tell which address a device should use to reach this server: set cast_media_base in the config.", 500)
            if (urlsplit("//" + host).hostname or "").lower() in ("localhost", "127.0.0.1", "::1"):
                raise cast.CastError("This page was opened as %s, which a TV cannot reach. Open Pluteus by this computer's network address, "
                                     "or set cast_media_base in the config." % host, 409)
            return "%s://%s" % (scheme, host)

        @guarded("api")
        async def cast_state(request: Request, user):
            """The devices this user may cast to and what each is doing (connecting to them starts in the background at the first request)."""
            cast_user(user)
            cast_manager.start()
            return JSONResponse({"devices": cast_manager.snapshot(user.name)}, headers={"Cache-Control": "no-store"})

        @guarded("api")
        async def cast_play(request: Request, user):
            """Play one music or video file of the library on a device: the device is sent a signed address for it."""
            cast_user(user)
            try:
                data = await cast_json(request)
                device, root, path = (str(data.get(k, "")) for k in ("device", "root", "path"))
                parts = _parts(path)
                start = cast_number(data, "start", 0, 10 ** 6, 0)
                cast_manager.device(device, user.name)
                info = await run_in_threadpool(lib.file_info, user, root, parts, True)
                mime = kinds.INLINE_MIME.get(kinds.extension(info.name), "")
                if kinds.kind_of(info.name) not in ("audio", "video"):
                    raise cast.CastError("Only music and video files can be played on a device.", 415)
                if mime not in cast_manager.types_for(device):
                    raise cast.CastError("%s cannot play %s files as they are." % (device, kinds.extension(info.name).lstrip(".")), 415)
                tags = await run_in_threadpool(mediainfo.read_info, info.path)
                title = " – ".join(x for x in (tags.get("artist"), tags.get("title")) if x) or info.name.rsplit(".", 1)[0]
                url = cast_origin(request) + urls.cast_media(cast.sign(cast_key, root, parts, user.name), info.name)
                cast_manager.start()
                await run_in_threadpool(cast_manager.command, user.name, device, "play", url=url, mime=mime, title=title, start=start)
            except cast.CastError as e:
                return JSONResponse({"error": e.message}, e.status)
            return JSONResponse({"ok": True, "title": title})

        @guarded("api")
        async def cast_control(request: Request, user):
            """Pause, resume, stop, seek or change the volume of what a device is playing."""
            cast_user(user)
            try:
                data = await cast_json(request)
                op, fields = str(data.get("op", "")), {}
                if op == "play":
                    raise cast.CastError("Playing needs a file: use /api/cast/play.")
                if op == "seek":
                    fields["value"] = cast_number(data, "value", 0, 10 ** 6)
                elif op == "volume":
                    fields["value"] = round(cast_number(data, "value", 0, 100))
                await run_in_threadpool(cast_manager.command, user.name, str(data.get("device", "")), op, **fields)
            except cast.CastError as e:
                return JSONResponse({"error": e.message}, e.status)
            return JSONResponse({"ok": True})

        async def cast_media(request: Request):
            """A file for a device. The token in the address is the only credential: it names one file for one user, and the file is looked up
            again with that user's current rights. Answers Range requests (FileResponse) and the CORS a receiver asks for."""
            if request.method == "OPTIONS":
                return Response(status_code=204, headers={**cast.CORS, "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS"})
            found = cast.verify(cast_key, request.path_params["token"])
            user = auth.users.get(found[2]) if found else None
            if user is None:
                return PlainTextResponse("Not found", 404, headers=cast.CORS)
            try:
                info = await run_in_threadpool(lib.file_info, user, found[0], found[1], True)
            except (NotFound, PathError, OSError):
                return PlainTextResponse("Not found", 404, headers=cast.CORS)
            mime = kinds.INLINE_MIME.get(kinds.extension(info.name)) or info.mime
            return FileResponse(info.path, media_type=mime, headers={**cast.CORS, "Cache-Control": "private, no-store"})

        routes += [Route("/api/cast", cast_state), Route("/api/cast/play", cast_play, methods=["POST"]),
                   Route("/api/cast/control", cast_control, methods=["POST"]),
                   Route("/cast/{token}/{name:path}", cast_media, methods=["GET", "HEAD", "OPTIONS"])]
    fetchimage.set_allowed(cfg.relay_allow)                     # the hosts the owner trusts on a private address (relay_allow)
    debug = debuglog.DebugLog(always=cfg.debug)
    if cfg.debug:
        log.warning("debug logging is ON (debug = true in the config): every request is described in the log; no passwords, keys or cookie values")
    app = Starlette(routes=routes, middleware=[Middleware(AccessLog, debug=debug), Middleware(SecurityHeaders),
                                              Middleware(Reload, reloader=reloader),
                                              Middleware(keypath.KeyPath, auth=auth, base=cfg.base_path)])
    app.state.login_gate = login_gate
    app.state.reloader = reloader
    app.state.library = lib
    app.state.state = state
    app.state.sessions = sessions
    app.state.themes = themes
    app.state.limiter = limiter
    app.state.auth = auth
    app.state.guarded = guarded          # lets the reader modules register routes with the same identity rules
    # What the admin page (adminapp.py, on its own port) shares with this app: the same state, throttle and users, the
    # same configuration, and the public routes for the stylesheets, icons and themes.
    app.state.cfg = cfg
    app.state.debuglog = debug
    app.state.relay_limits = relay_limits
    app.state.cast_manager = cast_manager
    app.state.relay_vault = vault_state
    app.state.config_path = config_path
    app.state.started = time.time()
    app.state.asset_routes = [r for r in routes if r.path in ("/static/{path:path}", "/favicon.ico", "/theme/{name}/{path:path}")]
    return StripBase(app, cfg.base_path) if cfg.base_path else app
