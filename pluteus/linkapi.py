"""The /link/v1 API: what another pluteus server may ask this one (docs/ROADMAP.md, item 7; review cards 85 and 87).

A server user (config.ServerUser) opens it with its link key, sent as `Authorization: Bearer plk_...`. The key opens nothing else, and no
other login opens this. It answers for this server's own libraries only, read only, and only as far as the server user's rights go: its
libraries, the adult marker, and video (off unless switched on for that server user). `.private` and `.hidden` work as for any user.

A server user marked `trusted` (one of the owner's own servers, card 126A) may add `X-Pluteus-Reader: <user name, percent-encoded>`: the request is then
answered as that user of this server, limited by the link as well (ServerUser.as_user), and an administrator reads as an ordinary user. A name
that is not a user here, or a name sent on a link that is not trusted, is refused with 403 and a `reason` (`no-user`, `not-trusted`), never read as
the guest. Without the header the link is the guest it always was. The key reads, and writes one thing only: on a trusted link, the named
reader's place in a book that reader may open here (/link/v1/progress). It also reads this server's users, on a trusted link, in a window the
owner opens by hand (/link/v1/users).

  GET /link/v1                              the API version, what is supported, and the libraries this key may open
  GET /link/v1/browse/{library}[/{path}]    one page of a folder as JSON: ?page, ?per_page, ?sort=name|type|size|date, ?dir=desc
  GET /link/v1/dl/{library}/{path}          the file itself (Range works)
  GET /link/v1/cbz/{library}/{path}?page=N  one page of a comic, counted from 0
  GET /link/v1/thumb/{library}/{path}?w=    a book's cover as a small JPEG (only when this server has thumbnails on)
  GET|PUT /link/v1/progress/{library}/{path}  the named reader's place ({locator, percent, updated}); PUT {locator, percent, updated} keeps it
                                            unless this server holds one that is as new. Refused (403 `no-reader`) when the call names nobody.
  GET /link/v1/users                        {users: [{name, password_hash, roots, adult, upload, notes, child}]}: for the other server's one-off import of
                                            users. Only a trusted link, and only for ten minutes after an administrator here opened a copy for it
                                            (403 `not-trusted`, `no-copy`). Never admin, never `anonymous_user`.
  POST /link/v1/accept                     {"code": ...} -> {"key": ...}: the one door that needs no key (see accept below)

A listing says, for every entry, `name`, `display`, `dir`, `size`, `mtime` and `adult` (the folder or one above it has the adult marker); a
file also has its `kind`, an EPUB its `meta` (title, authors, series ...) and a comic its page count `pages`. Adding a field does not change
the version; changing or removing one does, and /link/v2 then runs beside this.
"""
from __future__ import annotations

import functools
import json
import logging
from urllib.parse import unquote

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import __version__, kinds, opds
from .bodies import read_limited, read_place
from .fs import SORTS, NotFound, sort_entries
from .libraryroutes import _page_number, _parts, file_handlers

log = logging.getLogger("pluteus.linkapi")
API_VERSION = 1
READER = "x-pluteus-reader"                       # the name of the reading user, percent-encoded (a user name may hold any character but a colon)
ADULT = "x-pluteus-adult"                         # on a file that lies in an adult folder, also when a link in another folder leads to it
MAX_PER_PAGE = 200
NO_STORE = {"Cache-Control": "no-store"}
ACCEPT_BODY_LIMIT = 1024


def _key(request: Request) -> str:
    kind, _, value = request.headers.get("authorization", "").partition(" ")
    return value.strip() if kind.lower() == "bearer" else ""


def _entry(e, folder_adult: bool, adult_dirs: set, metas: dict, comics: dict) -> dict:
    out = {"name": e.name, "display": e.display, "dir": e.is_dir, "size": e.size, "mtime": e.mtime,
           "adult": folder_adult or e.name in adult_dirs}
    if not e.is_dir:
        out["kind"] = kinds.kind_of(e.name)
        if metas.get(e.path):
            out["meta"] = metas[e.path]
        if e.path in comics:
            out["pages"] = len(comics[e.path])
    return out


def link_routes(*, cfg, lib, meta, state, server_users, users, answer, make_thumb_in_turn, guesses, client_ip) -> list:
    """server_users: a function giving the server users as the config file has them now (it is read again when the file changes).
    users: the same for this server's own users, which a trusted link may name (always the current ones, so a removed user stops at once).
    answer: app.py's way of turning what the library raises into a status.
    guesses: a FailureLimiter that counts only wrong invite codes, per address; client_ip: the address to count them against."""

    async def accept(request: Request):
        """Swap an invite's code for the server user's link key. Nothing here needs a key, so it is guarded by the code itself: 192 random bits,
        ten minutes, one use, kept only as a SHA-256 and compared in constant time (state.take_link_invite). Wrong, used and expired codes
        all get the same answer; each is counted against the caller's address, and from five in five minutes that address is turned away.
        The code travels in the body and is never written to the log. The new key replaces the server user's earlier one."""
        ip = client_ip(request)
        wait = guesses.wait_seconds("", ip)
        if wait:
            return JSONResponse({"error": "too many wrong invites from this address"}, 429, headers={"Retry-After": str(wait), **NO_STORE})
        body = await read_limited(request, ACCEPT_BODY_LIMIT)
        try:
            code = json.loads(body or b"{}").get("code")
        except (ValueError, AttributeError, RecursionError):
            code = None
        name = await run_in_threadpool(state.take_link_invite, code) if isinstance(code, str) and code and code.isascii() else None
        if name is None or name not in server_users():
            guesses.failure_ip(ip)
            log.warning("a link invite was refused (wrong, used or expired)")
            return JSONResponse({"error": "this invite is not valid"}, 403, headers=NO_STORE)
        key = await run_in_threadpool(state.make_link_key, name)
        log.info("link invite used: server user %r has a new key", name[:40])
        return JSONResponse({"key": key, "api": API_VERSION, "pluteus": __version__}, headers=NO_STORE)

    def refused(reason: str, text: str) -> JSONResponse:
        return JSONResponse({"error": text, "reason": reason}, 403, headers=NO_STORE)

    def reader_of(request: Request, server):
        """(the user this request acts as, None), or (None, the refusal). Without a name that is the link's own guest. With a name the link must
        be marked as trusted and the name must be a user of this server right now (exactly: nothing is loosened as at the login); a guest link
        that sends a name is refused, never read as the guest."""
        sent = request.headers.get(READER)
        if sent is None:
            return server.as_user(), None
        if not server.trusted:
            return None, refused("not-trusted", "this link is not marked as one of this server's own")
        try:
            reader = users().get(unquote(sent, errors="strict"))
        except UnicodeDecodeError:
            reader = None
        if reader is None:
            return None, refused("no-user", "this server has no user by that name")
        return server.as_user(reader), None

    def served(fn):
        @functools.wraps(fn)
        async def wrapper(request: Request):
            key = _key(request)
            name = await run_in_threadpool(state.link_key_user, key) if key else None      # also notes the time for "last seen"
            server = server_users().get(name) if name else None
            if server is None:                                  # no key, an unknown or revoked one, or any other kind of login: all the same
                return JSONResponse({"error": "a link key is needed"}, 401, headers={"WWW-Authenticate": "Bearer"})
            user, refusal = reader_of(request, server)
            if refusal:
                return refusal
            return await answer(request, fn(request, server, user))
        return wrapper

    async def about(request: Request, server, user):
        def libraries() -> list:
            return [{"name": r.name, "adult": lib.adult_marks(r.name, (), [])[0]} for r in lib.roots_for(user)]
        supports = ["browse", "download", "comic-pages"] + (["thumbnails"] if cfg.thumbnails else [])
        return JSONResponse({"api": API_VERSION, "pluteus": __version__, "supports": supports, "adult": user.adult, "video": server.video,
                             "libraries": await run_in_threadpool(libraries)}, headers=NO_STORE)

    async def browse(request: Request, server, user):
        root = request.path_params["root"]
        parts = _parts(request.path_params.get("path", ""))
        sort = request.query_params.get("sort", "name")
        sort = sort if sort in SORTS else "name"
        desc = request.query_params.get("dir") == "desc"
        try:
            per_page = min(max(1, int(request.query_params.get("per_page", cfg.page_size))), MAX_PER_PAGE)
        except ValueError:
            per_page = cfg.page_size
        entries = await run_in_threadpool(lib.list_dir, user, root, parts, cfg.show_all_files, sort in ("size", "date"))
        entries = opds.linkable(entries)
        if not server.video:
            entries = [e for e in entries if e.is_dir or kinds.kind_of(e.name) != "video"]
        if sort != "name" or desc:
            entries = sort_entries(entries, sort, desc)
        shown, page, pages = opds.paginate(entries, _page_number(request), per_page)
        shown = await run_in_threadpool(lib.with_stats, shown)
        metas = await run_in_threadpool(meta.lookup_many, shown)
        comics = await run_in_threadpool(meta.lookup_pages, shown)
        adult, adult_dirs = await run_in_threadpool(lib.adult_marks, root, parts, shown)
        return JSONResponse({"library": root, "path": list(parts), "adult": adult, "page": page, "pages": pages, "total": len(entries),
                             "entries": [_entry(e, adult, adult_dirs, metas, comics) for e in shown]}, headers=NO_STORE)

    async def place(request: Request, user):
        """The named reader's place in one book of this server (card 130-132): GET to compare, PUT to save. It is the one thing a link key writes, and only
        for a reader the trusted link names, in a book that reader may open here (checked as the site's own /api/progress checks it, with the reader's
        rights cut down by the link). The one saved last wins; a time in the future counts as now."""
        if READER not in request.headers:
            return refused("no-reader", "a place belongs to a named reader, and this link names nobody")
        root = request.path_params["root"]
        parts = _parts(request.path_params["path"])
        info = await run_in_threadpool(lib.file_info, user, root, parts, cfg.show_all_files)
        path = "/".join(await run_in_threadpool(lib.canonical_parts, user, root, info, parts))
        if request.method == "PUT":
            got, bad = await read_place(request, timed=True)
            if bad:
                return bad
            locator, percent, when = got

            def store() -> bool:
                kept = state.put_progress_if_newer(user.name, root, path, locator, percent, when)
                if kept and percent >= 0.98:                      # finished: it leaves the "Read next" list, as on the site
                    state.shelf_remove(user.name, "next", root, path)
                return kept
            return JSONResponse({"ok": True, "stored": await run_in_threadpool(store)}, headers=NO_STORE)
        return JSONResponse(await run_in_threadpool(state.get_progress, user.name, root, path) or {}, headers=NO_STORE)

    async def copy_users(request: Request, server, user):
        """This server's users, for the other server's one-off import (cards 97, 101A-104A): name, password hash, libraries, adult, upload, notes and child.
        Admin is never sent (103B) and neither is the shared login without a password. Only a trusted link, and only while the owner has opened a
        copy for this server user (state.allow_link_copy: ten minutes): the hashes are what a thief with a key would most like to have."""
        if not server.trusted:
            return refused("not-trusted", "this link is not marked as one of this server's own")
        if not await run_in_threadpool(state.link_copy_open, server.name):
            return refused("no-copy", "an administrator of this server has not opened a copy of its users for this link")
        rows = [{"name": u.name, "password_hash": u.password_hash, "roots": list(u.roots), "adult": u.adult, "upload": u.upload, "notes": u.notes, "child": u.child}
                for u in users().values() if u.name != cfg.anonymous_user]
        log.info("the users of this server were copied over the link of server user %r (%d users)", server.name[:40], len(rows))
        return JSONResponse({"users": rows}, headers=NO_STORE)

    cbz_page, thumb, download = file_handlers(cfg=cfg, lib=lib, meta=meta, make_thumb_in_turn=make_thumb_in_turn)

    def a_file(handler):
        """A file answer for a server user: the same one the site gives, except that a video it may not have is not there at all."""
        async def run(request: Request, server, user):
            parts = _parts(request.path_params["path"])
            if parts and not server.video and kinds.kind_of(parts[-1]) == "video":
                raise NotFound("video is not shared on this link")
            got = await handler(request, user)
            if await run_in_threadpool(lib.leads_to_adult, request.path_params["root"], parts):
                got.headers[ADULT] = "1"
            return got
        return run

    return [
        Route("/link/v1/accept", accept, methods=["POST"]),
        Route("/link/v1", served(about)),
        Route("/link/v1/browse/{root}", served(browse)),
        Route("/link/v1/browse/{root}/{path:path}", served(browse)),
        Route("/link/v1/dl/{root}/{path:path}", served(a_file(download))),
        Route("/link/v1/cbz/{root}/{path:path}", served(a_file(cbz_page))),
        Route("/link/v1/thumb/{root}/{path:path}", served(a_file(thumb))),
        Route("/link/v1/progress/{root}/{path:path}", served(a_file(place)), methods=["GET", "PUT"]),
        Route("/link/v1/users", served(copy_users)),
    ]
