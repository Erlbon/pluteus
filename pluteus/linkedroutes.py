"""A linked server's folders on this site (docs/ROADMAP.md, item 7, step 4).

Another Pluteus server does the work: every page and file comes through its /link/v1 API (linkapi.py) with the key kept sealed here, and this
server never reads that server's files. The pages are the ordinary folder page and readers, drawn from /linked/<server>/... addresses
(urls.LinkedUrls).

  /linked/<server>                          the libraries the other server shares
  /linked/<server>/browse/<library>/...     a folder page (the other server lists it; a page asks live)
  /linked/<server>/read/<library>/<file>    an EPUB or a comic in the readers (a comic carries its page count: ?pages=N)
  /linked/<server>/dl|cbz|thumb/...         the file, a comic's page or a cover, passed through piece by piece
  /linked/<server>/api/progress/...         the readers' place in a linked book
  /linked/<server>/dismiss/...              takes a linked book off the home page's list

The place in a linked book is kept here (state.linked_opened and on); keeping it and listing unfinished books on the home page make no call, so
"Continue reading" always comes from this copy. Opening a book does: it asks for the folder's adult mark, which is stored with the place.
On a plain guest link the place stays here and is never sent (card 121B). On a trusted link (this server names the reader, card 126A) the place
also goes to the server that owns the book, under the reader's name (cards 90, 130A-132A): saved here first, then sent; a place the other server
did not take waits (state.linked_waiting) and a small background thread sends it soon after that server answers again (131B); when a book is
opened, the newer of the two places is the one given to the reader, and this server's goes over if it is the newer (132A).

Who sees a server is ticked on the admin Users tab (state.linked_seen_set); anyone else gets "not found", also by direct address. Everyone
reads as one guest on the other server, so the 18+ rule is kept here as well: a user without the adult right never gets an entry or a folder
the other server marks `adult`, and a file is passed through only when its folder is not.

What this server last saw of each linked server (when it last answered, since when it has not) is kept in memory only and shown on the home
page without a call; a page of the server asks again, and says in words when it cannot be reached.
"""
from __future__ import annotations

import asyncio
import dataclasses
import functools
import hashlib
import json
import logging
import os
import re
import threading
import time
import weakref
from urllib.parse import quote, urlencode

from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route

from . import kinds, linkclient, safetext, vault, web
from .bodies import read_place
from .fs import Entry, NotFound, PathError, check_segment, clamp_time
from .libraryroutes import _page_number, _parts, attachment
from .linkapi import ADULT
from .linkclient import LinkError
from .urls import LinkedUrls

FORWARD = ("range", "if-range", "if-none-match")                      # the only request headers passed on to the other server
IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp", "image/avif", "image/bmp"}
ETAG = re.compile(r'(?:W/)?"[^"\r\n]{1,100}"')
CONTENT_RANGE = re.compile(r"bytes (?:\d+-\d+|\*)/(?:\d+|\*)")
ONE_DAY = re.compile(r"private, max-age=\d{1,9}")
log = logging.getLogger("pluteus.linkedroutes")
ADULT_KEPT = 60                 # seconds a folder's adult mark is remembered, so a page of covers does not ask for it once per cover
AT_ONCE = 6                      # calls to one linked server at a time: a slow one may not hold the threads the rest of the site needs
RETRY_AFTER = 30.0               # seconds between the tries to send places that did not go over (card 131B)


class Problem(Exception):
    """Why a linked server's answer cannot be shown, in words, and the status to answer with."""
    def __init__(self, text, status: int = 502):
        super().__init__(str(text))
        self.text, self.status = str(text), status


def _clock(when: float) -> str:
    t = time.localtime(when)
    return time.strftime("%H:%M" if time.strftime("%Y%m%d", t) == time.strftime("%Y%m%d") else "%d %b %H:%M", t)


def _api_path(kind: str, root: str, parts, query: str = "") -> str:
    return "/link/v1/%s/%s%s" % (kind, "/".join(quote(s, safe="") for s in (root, *parts)), "?" + query if query else "")


def _refused(body: bytes, name: str, reader: str) -> Problem | None:
    """The words for a 403 that the other server gave on purpose (linkapi.py's `reason`), or None for any other kind."""
    try:
        reason = json.loads(body).get("reason")
    except (ValueError, AttributeError, RecursionError):
        return None
    if reason == "not-trusted":
        return Problem("%s has not marked this link as one of its own, so it will not take your name and nothing is shown. An administrator there can "
                       "mark it, or an administrator here can take the tick for this server away." % name, 403)
    if reason == "no-user":
        return Problem("%s has no user named %s." % (name, reader), 403)
    return None


def _json(status: int, body: bytes, name: str, path: str, reader: str = "") -> dict:
    """The JSON object a call answered, or the reason it did not."""
    if status == 401:
        raise Problem("The key for %s was revoked at the other end. Ask for a new invite." % name)
    refusal = _refused(body, name, reader) if status == 403 and reader else None
    if refusal:
        raise refusal
    if status == 404:
        if path == "/link/v1":
            raise Problem("%s does not answer as a Pluteus link server of this version: it runs another version of Pluteus." % name)
        raise NotFound("not there on the linked server")
    if status != 200:
        raise Problem("%s answered with an error (HTTP %d)." % (name, status))
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise Problem("%s did not answer like a Pluteus link server." % name)
    return data


def _number(value, high: float) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= high else 0.0


def _text(value) -> str:
    return safetext.clean(value.strip()[:300]) if isinstance(value, str) else ""


def _plain_name(value) -> bool:
    """Whether this can be one name in a path, and be written into an address."""
    try:
        check_segment(value)
        value.encode("utf-8")
    except (ValueError, TypeError, AttributeError):
        return False
    return True


def _meta(meta: dict) -> dict:
    authors = meta.get("authors")
    return {"title": _text(meta.get("title")), "authors": [_text(a) for a in authors[:10]] if isinstance(authors, list) else [],
            "series": _text(meta.get("series")), "series_index": _text(meta.get("series_index"))}


def _their_place(body: bytes):
    """(locator, percent, saved at) from the place the owning server gave back, or None when it has none or what came is not a place. The time is
    cut to now, so a clock that runs ahead over there cannot make its place the newest for ever."""
    try:
        data = json.loads(body)
        locator, percent, saved = data.get("locator"), data.get("percent"), data.get("updated")
        str(locator).encode("utf-8")
    except (ValueError, AttributeError, RecursionError):
        return None
    if not isinstance(locator, str) or not 0 < len(locator) <= 2048:
        return None
    if any(isinstance(n, bool) or not isinstance(n, (int, float)) for n in (percent, saved)) or not (0 <= percent <= 1 and 0 < saved < 4e9):
        return None
    return locator, float(percent), min(float(saved), time.time())


def _listing(items: list, parts: tuple, may_adult: bool) -> tuple:
    """(entries, their book details by path, comic page counts by parts, how many were left out) from a folder page of the other server.
    Whatever arrives is checked on the way: a name that is not a plain name is dropped, and an entry marked adult is dropped for a user without the right."""
    entries, metas, pages, dropped = [], {}, {}, 0
    for item in items:
        name = item.get("name") if isinstance(item, dict) else None
        if not _plain_name(name):
            continue
        if item.get("adult") and not may_adult:
            dropped += 1
            continue
        here = parts + (name,)
        path = "/".join(here)
        entries.append(Entry(name, _text(item.get("display")) or name, bool(item.get("dir")), int(_number(item.get("size"), 2 ** 60)),
                             clamp_time(_number(item.get("mtime"), 4e9)), here, path))
        if isinstance(item.get("meta"), dict):
            metas[path] = _meta(item["meta"])
        if isinstance(item.get("pages"), int) and not isinstance(item["pages"], bool) and 0 < item["pages"] <= 100000:
            pages[here] = item["pages"]
    return entries, metas, pages, dropped


def linked_routes(*, cfg, state, link_vault, guarded, ctx_for, urls) -> tuple:
    """(routes, card, unfinished). card(user) is [(name, what was last seen of it)] for each linked server the user sees: the home page's box, no
    call made. unfinished(user, limit) is the linked books the user left unfinished, as rows for the home page's list, no call made either."""
    last: dict = {}              # name -> [when it last answered, when it first failed since]
    adult_of: dict = {}          # (name, library, folder parts) -> (adult mark, until when it is kept)
    turns = weakref.WeakValueDictionary()                        # name -> asyncio.Semaphore, there while someone holds or waits for it

    def turn(name: str) -> asyncio.Semaphore:
        """`async with turn(name):` around a call to a linked server. Those who wait do so on the event loop and hold no worker thread."""
        return turns.setdefault(name, asyncio.Semaphore(AT_ONCE))

    def seen(name: str, answered: bool) -> None:
        row = last.setdefault(name, [None, None])
        if answered:
            row[0], row[1] = time.time(), None
        elif row[1] is None:
            row[1] = time.time()

    def since(name: str) -> str:
        """"since 14:02, last answered 13:40": how long a server has not answered, for the words around it."""
        answered, failed = last.get(name, (None, None))
        return "since %s%s" % (_clock(failed), ", last answered %s" % _clock(answered) if answered else "")

    def card(user) -> list:
        def line(name: str) -> str:
            answered, failed = last.get(name, (None, None))
            if failed:
                return "not reachable " + since(name)
            return "answered %s" % _clock(answered) if answered else "not asked since this server started"
        return [(name, line(name)) for name in state.linked_names_for(user.name)]

    def unfinished(user, limit: int) -> list:
        out = []
        for r in state.linked_unfinished(user.name, user.adult, limit):
            root, parts = r["root"], tuple(r["path"].split("/"))
            u = LinkedUrls(urls.base, r["name"], {parts: r["pages"]})
            out.append({"href": u.read(root, parts), "label": os.path.splitext(parts[-1])[0], "percent": r["percent"], "kind": kinds.kind_of(parts[-1]),
                        "where": " / ".join((r["name"], root, *parts[-2:-1])), "dismiss": u.dismiss(root, parts), "updated": r["updated"]})
        return out

    def must_see(user, name: str) -> None:
        if name not in state.linked_names_for(user.name):
            raise NotFound("no such linked server")

    def target(user, name: str) -> tuple:
        """(address, key, reader) of a linked server this user sees: reader is the user's name when this server tells that server who is reading
        (the tick on its row), else "" (the guest). Someone who signed in nowhere (anonymous_user) is never named (card 129A). NotFound when the
        server is not theirs to see, or not there."""
        must_see(user, name)
        return link_for(user.name, name)

    def link_for(username: str, name: str) -> tuple:
        """target() for a user name, without asking whether they see the server (the background job has checked that in SQL)."""
        found = state.linked_get(name)
        if found is None:
            raise NotFound("no such linked server")
        address, blob, _ = found
        try:
            key = link_vault().open(blob, "linked", name)["key"]
        except vault.VaultError as e:
            raise Problem("The key kept for %s cannot be opened (%s). An administrator can link it again with a new invite." % (name, e), 500)
        named = name in state.linked_trusted() and username != cfg.anonymous_user
        return address, key, username if named else ""

    def unreachable(name: str, error: LinkError) -> Problem:
        seen(name, False)
        return Problem("%s Not reachable %s; tries again each time you open this page." % (error, since(name)), 503)

    def ask(link: tuple, name: str, path: str) -> dict:
        address, key, reader = link
        try:
            status, body = linkclient.send(address, "GET", path, key, reader=reader)
        except LinkError as e:
            raise unreachable(name, e)
        seen(name, True)
        return _json(status, body, name, path, reader)

    def folder_is_adult(link: tuple, name: str, root: str, folder: tuple, live: bool = False) -> bool:
        """The adult mark of a folder, from the other server (a listing of one entry); kept for a minute. live: asked for even when it is kept.
        The mark is the folder's, whoever asks; a reader the other server does not let in gets its refusal here, and nothing is kept."""
        kept = adult_of.get((name, root, folder))
        if kept and kept[1] > time.time() and not live:
            return kept[0]
        mark = bool(ask(link, name, _api_path("browse", root, folder, "per_page=1")).get("adult"))
        if len(adult_of) > 500:
            adult_of.clear()
        adult_of[(name, root, folder)] = (mark, time.time() + ADULT_KEPT)
        return mark

    def page_ctx(user, name: str, pages: dict | None = None) -> web.Ctx:
        return dataclasses.replace(ctx_for(user), urls=LinkedUrls(urls.base, name, pages), linked=name)

    def as_page(handler):
        """A page of a linked server: its problems are shown in words on a page of their own."""
        @guarded("web")
        @functools.wraps(handler)
        async def wrapper(request: Request, user):
            name = request.path_params["server"]
            try:
                async with turn(name):
                    return await handler(request, user)
            except Problem as p:
                return HTMLResponse(web.linked_page(page_ctx(user, name), name, problem=p.text), p.status)
        return wrapper

    def as_file(handler):
        @guarded("web")
        @functools.wraps(handler)
        async def wrapper(request: Request, user):
            try:
                async with turn(request.path_params["server"]):
                    return await handler(request, user)
            except Problem as p:
                return PlainTextResponse(p.text, p.status)
        return wrapper

    @as_page
    async def server_page(request: Request, user):
        name = request.path_params["server"]

        def libraries() -> list:
            found = ask(target(user, name), name, "/link/v1").get("libraries")
            if not isinstance(found, list):
                raise Problem("%s did not answer like a Pluteus link server." % name)
            return [f["name"] for f in found if isinstance(f, dict) and _plain_name(f.get("name")) and (user.adult or not f.get("adult"))]
        return HTMLResponse(web.linked_page(page_ctx(user, name), name, libraries=await run_in_threadpool(libraries)))

    @as_page
    async def folder(request: Request, user):
        name, root = request.path_params["server"], request.path_params["root"]
        parts = _parts(request.path_params.get("path", ""))
        for part in (root, *parts):
            check_segment(part)
        sort = request.query_params.get("sort", "name")
        sort = sort if sort in ("name", "type", "size", "date") else "name"
        desc = request.query_params.get("dir") == "desc"
        asked = request.query_params.get("view", "")
        asked = asked if asked in ("list", "grid") else ""
        query = urlencode({"page": _page_number(request), "per_page": cfg.page_size, "sort": sort, **({"dir": "desc"} if desc else {})})

        def fetch() -> tuple:
            link = target(user, name)
            return ask(link, name, "/link/v1"), ask(link, name, _api_path("browse", root, parts, query))

        about, data = await run_in_threadpool(fetch)
        if data.get("adult") and not user.adult:
            raise NotFound("an adult folder")
        try:
            entries, metas, comic_pages, dropped = _listing(data["entries"], parts, user.adult)
            page, count, total = int(data["page"]), int(data["pages"]), int(data["total"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise Problem("%s did not answer like a Pluteus link server." % name)
        covers = "thumbnails" in about.get("supports", ()) if isinstance(about.get("supports"), list) else False
        wanted = asked or (await run_in_threadpool(state.get_prefs, user.name)).get("view")
        ctx = page_ctx(user, name, comic_pages)
        ctx = dataclasses.replace(ctx, thumbs=covers, view="grid" if covers and wanted == "grid" else "list")
        return HTMLResponse(web.listing_page(root, parts, entries, page, count, max(0, total - dropped), ctx, metas, sort=sort, desc=desc, view_asked=asked))

    def check_adult(user, name: str, link: tuple, root: str, parts: tuple) -> None:
        """A file route by direct address: for a user without the adult right, the folder the file is in must not carry the adult mark."""
        if not user.adult and folder_is_adult(link, name, root, parts[:-1]):
            raise NotFound("an adult folder")

    @as_page
    async def read(request: Request, user):
        name, root = request.path_params["server"], request.path_params["root"]
        parts = _parts(request.path_params["path"])
        for part in (root, *parts):
            check_segment(part)
        await run_in_threadpool(must_see, user, name)
        if not parts:
            raise NotFound("no file named")
        comic = kinds.kind_of(parts[-1]) == "comic"
        if not comic and not parts[-1].lower().endswith(".epub"):
            return PlainTextResponse("There is no in-browser reader for this file type.", 404)
        try:
            count = int(request.query_params.get("pages", "0")) if comic else 0
        except ValueError:
            count = 0
        if comic and not 0 < count <= 100000:
            return PlainTextResponse("This comic cannot be opened here (its page count is not known). You can still download it.", 422)

        def opened() -> None:
            """Asks the other server, so one that is down is said so here and not by a reader without a book. The mark is stored also when it
            keeps the user out: a book read before its folder was marked adult then leaves their home page."""
            mark = folder_is_adult(target(user, name), name, root, parts[:-1], live=True)
            state.linked_opened(user.name, name, root, "/".join(parts), mark, count)
            if mark and not user.adult:
                raise NotFound("an adult folder")

        await run_in_threadpool(opened)
        ctx = page_ctx(user, name)
        u = ctx.urls
        title, key = os.path.splitext(parts[-1])[0], hashlib.sha1(("%s/%s/%s" % (name, root, "/".join(parts))).encode()).hexdigest()[:12]
        if comic:
            return HTMLResponse(web.comic_reader_page(ctx, title, pages_url=u.cbz(root, parts), count=count, progress_url=u.api("progress", root, parts),
                                                      back_url=u.browse(root, parts[:-1]), key=key))
        return HTMLResponse(web.epub_reader_page(ctx, title, "", book_url=u.download(root, parts), progress_url=u.api("progress", root, parts),
                                                 back_url=u.browse(root, parts[:-1]), content_css_url=u.theme("_", "reader-content.css"), key=key))

    def passed_on(request: Request, user, kind: str, query: str = "") -> Response:
        """The file, a comic page or a cover from the other server, passed through piece by piece. Range, If-Range and If-None-Match go on
        to it, and 200, 206, 304 and 416 come back. Its headers are not trusted: only a few are taken, each in a fixed form."""
        name, root = request.path_params["server"], request.path_params["root"]
        parts = _parts(request.path_params["path"])
        for part in (root, *parts):
            check_segment(part)
        link = target(user, name)
        check_adult(user, name, link, root, parts)
        address, key, reader = link
        try:
            got = linkclient.stream(address, _api_path(kind, root, parts, query), key, {h: request.headers[h] for h in FORWARD if h in request.headers},
                                    reader=reader)
        except LinkError as e:
            raise unreachable(name, e)
        seen(name, True)
        if got.status == 404:
            got.close()
            raise NotFound("not there on the linked server")
        if ADULT in got.headers and not user.adult:              # a link in an ordinary folder that leads into an adult one
            got.close()
            raise NotFound("in an adult folder")
        if got.status not in (200, 206, 304, 416):
            refusal = _refused(next(got.body, b""), name, reader) if got.status == 403 and reader else None
            got.close()
            raise refusal or Problem("The key for %s was revoked at the other end. Ask for a new invite." % name if got.status == 401
                                     else "%s answered with an error (HTTP %d)." % (name, got.status))
        h = got.headers
        out = {"X-Content-Type-Options": "nosniff"}
        if ETAG.fullmatch(h.get("etag", "")):
            out["ETag"] = h["etag"]
        if CONTENT_RANGE.fullmatch(h.get("content-range", "")):
            out["Content-Range"] = h["content-range"]
        if h.get("content-length", "").isdigit():
            out["Content-Length"] = h["content-length"]
        if h.get("accept-ranges") == "bytes":
            out["Accept-Ranges"] = "bytes"
        if ONE_DAY.fullmatch(h.get("cache-control", "")):
            out["Cache-Control"] = h["cache-control"]
        if kind == "dl":
            out["Content-Type"], out["Content-Disposition"] = "application/octet-stream", attachment(parts[-1])
        else:
            sent = h.get("content-type", "").split(";")[0].strip().lower()
            out["Content-Type"] = sent if sent in IMAGE_TYPES else "application/octet-stream"
        if got.status == 304:
            got.close()
            return Response(status_code=304, headers={k: v for k, v in out.items() if k in ("ETag", "Cache-Control", "X-Content-Type-Options")})

        async def body():
            pieces = iter(got.body)
            try:
                while True:
                    async with turn(name):                       # a turn for each piece, so a long download keeps nobody else waiting
                        piece = await run_in_threadpool(next, pieces, b"")
                    if not piece:
                        return
                    yield piece
            finally:
                got.close()
        return StreamingResponse(body(), status_code=got.status, headers=out, background=BackgroundTask(got.close))

    @as_file
    async def download(request: Request, user):
        return await run_in_threadpool(passed_on, request, user, "dl")

    @as_file
    async def comic_page(request: Request, user):
        number = request.query_params.get("page", "0")
        if not number.isdigit() or len(number) > 6:
            raise PathError("page must be a number")
        return await run_in_threadpool(passed_on, request, user, "cbz", "page=" + number)

    @as_file
    async def cover(request: Request, user):
        width = request.query_params.get("w", "")
        return await run_in_threadpool(passed_on, request, user, "thumb", "w=" + width if width.isdigit() and len(width) <= 4 else "")

    def the_book(request: Request, user) -> tuple:
        """What linked_place and its neighbours in state.py are asked with, for a server this user sees."""
        must_see(user, request.path_params["server"])
        return user.name, request.path_params["server"], request.path_params["root"], "/".join(_parts(request.path_params["path"]))

    working, running = threading.Lock(), [False]

    def deliver(username: str, name: str, root: str, path: str, locator: str, percent: float, updated: float) -> bool:
        """Send this user's place in one book to the server that owns it, on a link that names the reader (a guest link keeps the place here: nothing
        is sent). It is settled when it is taken, or refused in a way another try would not change (no such user, book or key there). Otherwise it
        waits for the background job. False when that is because the server cannot be reached, so that nothing else can go there now either."""
        try:
            address, key, reader = link_for(username, name)
            if not reader:
                return True
            status, _ = linkclient.send(address, "PUT", _api_path("progress", root, tuple(path.split("/"))), key, reader=reader,
                                        body={"locator": locator, "percent": percent, "updated": updated})
        except (LinkError, Problem) as e:
            if isinstance(e, LinkError):
                seen(name, False)
            state.linked_unsent(username, name, root, path)
            keep_trying()
            return False
        seen(name, True)
        if status >= 500:                                        # that server has trouble with this book, perhaps not with the next
            state.linked_unsent(username, name, root, path)
            keep_trying()
            return True
        state.linked_sent(username, name, root, path, updated)
        return True

    def send_waiting() -> None:
        """One round: every place that is waiting (-1: no limit, or old ones that fail would keep the rest out) goes to its server; a server that
        cannot be reached is left alone until the next round."""
        down = set()
        for r in state.linked_waiting(-1):
            if r["name"] in down:
                continue
            try:
                if not deliver(r["username"], r["name"], r["root"], r["path"], r["locator"], r["percent"], r["updated"]):
                    down.add(r["name"])
            except Exception:                                    # whatever one place runs into, the others still go
                log.exception("sending a waiting place to the linked server %r failed", r["name"][:40])

    def keep_trying() -> None:
        """Starts the thread that sends waiting places every RETRY_AFTER seconds until none is left (card 131B). One at a time."""
        def run() -> None:
            while True:
                time.sleep(RETRY_AFTER)
                try:
                    send_waiting()
                except Exception:                                # the thread must not end with `running` still set: places would wait for ever
                    log.exception("sending waiting places to a linked server failed")
                with working:
                    if not state.linked_waiting(1):
                        running[0] = False
                        return
        with working:
            if running[0]:
                return
            running[0] = True
        threading.Thread(target=run, name="pluteus-linked-places", daemon=True).start()

    if state.linked_waiting(1):                                  # places left waiting when this server was stopped
        keep_trying()

    def newest(user, book: tuple, saved: dict) -> dict:
        """The place to give a reader who opens a book on a trusted link: the newer of this server's copy and the owner's. The owner's, when newer,
        is kept here too (the home page's list). This server's, when newer (saved before the link was trusted, or while the owner was out), goes
        over now (card 132A). Without an answer from the owner the copy here is given."""
        username, name, root, path = book
        parts = tuple(path.split("/"))
        try:
            address, key, reader = link_for(username, name)
            if not reader:
                return saved
            status, body = linkclient.send(address, "GET", _api_path("progress", root, parts), key, reader=reader)
        except Problem:
            return saved
        except LinkError:
            seen(name, False)
            return saved
        seen(name, True)
        if status != 200:
            return saved
        theirs, mine = _their_place(body), saved.get("updated", 0)
        if theirs and theirs[2] > mine:
            state.linked_place_put(*book, user.adult, theirs[0], theirs[1], theirs[2])
            state.linked_sent(*book, theirs[2])
            return {"locator": theirs[0], "percent": theirs[1], "updated": theirs[2]}
        if mine and (not theirs or theirs[2] < mine):
            deliver(*book, saved["locator"], saved["percent"], mine)
        return saved

    @guarded("api")
    async def progress(request: Request, user):
        book = await run_in_threadpool(the_book, request, user)
        if request.method == "PUT":
            place, refused = await read_place(request)
            if refused:
                return refused
            now = time.time()
            if not await run_in_threadpool(state.linked_place_put, *book, user.adult, *place, now):
                raise NotFound("not a book this user opened")
            async with turn(book[1]):
                await run_in_threadpool(deliver, *book, *place, now)
            return JSONResponse({"ok": True})
        saved = await run_in_threadpool(state.linked_place, *book, user.adult)
        if saved is None:
            raise NotFound("not a book this user opened")
        async with turn(book[1]):
            return JSONResponse(await run_in_threadpool(newest, user, book, saved))

    @guarded("web")
    async def dismiss(request: Request, user):
        await run_in_threadpool(lambda: state.linked_dismiss(*the_book(request, user)))
        return RedirectResponse(urls.home(), 303)

    return [
        Route("/linked/{server}", server_page),
        Route("/linked/{server}/browse/{root}", folder),
        Route("/linked/{server}/browse/{root}/{path:path}", folder),
        Route("/linked/{server}/read/{root}/{path:path}", read),
        Route("/linked/{server}/dl/{root}/{path:path}", download),
        Route("/linked/{server}/cbz/{root}/{path:path}", comic_page),
        Route("/linked/{server}/thumb/{root}/{path:path}", cover),
        Route("/linked/{server}/api/progress/{root}/{path:path}", progress, methods=["GET", "PUT"]),
        Route("/linked/{server}/dismiss/{root}/{path:path}", dismiss, methods=["POST"]),
    ], card, unfinished
