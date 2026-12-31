"""The routes that show and hand out what is in a library: the folder page, the readers and viewers, and the file itself (whole, one page
of a comic, one entry of a zip, its cover, its subtitles).

They are one group because they are what a linked server will answer for its own libraries (docs/ROADMAP.md, item 7). Who is asking, the
notes and the thumbnail maker stay in app.py and are handed in.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from html import escape as escape_attr
from urllib.parse import quote, urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route

from . import cbz, kinds, markdown, mediainfo, notes, officedoc, officesheet, opds, radio, streams, subtitles, tabular, textview, thumbs, uploads, web, ziputil
from .cbz import CbzError
from .config import UPLOADS_ROOT
from .fs import SORTS, NotFound, PathError, clamp_time, sort_entries
from .web import IPTV_CSP, RADIO_CSP

log = logging.getLogger("pluteus")
# what a browser would run or apply if a page pointed a <script> or <link> at it: downloads of these go out as plain bytes
_ACTIVE_TYPES = {"text/javascript", "application/javascript", "application/x-javascript", "application/ecmascript", "text/ecmascript",
                 "text/css", "application/wasm", "text/html", "application/xhtml+xml", "image/svg+xml", "text/xml", "application/xml"}
MAX_OFFICE_BYTES = 64 * 1024 * 1024     # a Word, PowerPoint or Excel file bigger than this is a download only (it is read whole to be shown)


def _parts(path: str) -> tuple:
    path = path.rstrip("/")
    return tuple(path.split("/")) if path else ()


def attachment(name: str) -> str:
    """Content-Disposition for a download of something named by an archive or another server: a safe local name, never the given one."""
    safe = uploads.sanitize_name(name) or "file"
    ascii_name = safe.encode("ascii", "replace").decode("ascii").replace("?", "_").replace('"', "_")
    return 'attachment; filename="%s"; filename*=UTF-8\'\'%s' % (ascii_name, quote(safe))


def _page_number(request: Request) -> int:
    try:
        return int(request.query_params.get("page", "1"))
    except ValueError:
        return 1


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


def file_handlers(*, cfg, lib, meta, make_thumb_in_turn) -> tuple:
    """(one page of a comic, a book's thumbnail, a file's download) as plain `(request, user)` answers. The web routes below wrap them in their
    login; the link API (linkapi.py) wraps the same ones in a server user's key, so another pluteus server gets exactly what a reader app would."""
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

    return cbz_page, thumb, download


def library_routes(*, cfg, lib, urls, meta, state, guarded, ctx_for, may_edit_notes, note_candidate, about_url, make_thumb_in_turn, playlist_file_page) -> list:
    office_turns = asyncio.Semaphore(2)              # an Office file may take seconds and hundreds of MB: two at a time, the rest wait holding no thread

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
                return streams.collect(path, "" if user.child else lib.cfg.kids_marker) if streams.is_stream_folder(path, listed) else None      # no second look at the folder
            found = await run_in_threadpool(stream_folder)
            if found and found[0]:
                tiles = {s["parts"][0] for s in found[0] if len(s["parts"]) == 1}
                others = sum(1 for e in entries if not e.is_dir and e.name not in tiles)      # files the grid does not show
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
            head = await run_in_threadpool(decoded_head, info)
            page = await run_in_threadpool(playlist_file_page, user, root, parts, info, head[0]) if head else None
            if page is not None:
                return HTMLResponse(page)
        sheet = request.query_params.get("sheet", "")
        sheet = int(sheet) if sheet.isdigit() and len(sheet) < 6 else -1
        if kind in ("document", "sheet") and not as_text:
            async with office_turns:
                return HTMLResponse(await run_in_threadpool(view_page, user, root, parts, info, kind, as_text, sheet))
        return HTMLResponse(await run_in_threadpool(view_page, user, root, parts, info, kind, as_text, sheet))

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

    cbz_page, thumb, download = file_handlers(cfg=cfg, lib=lib, meta=meta, make_thumb_in_turn=make_thumb_in_turn)
    return [
        Route("/browse/{root}", browse),
        Route("/browse/{root}/{path:path}", browse),
        Route("/read/{root}/{path:path}", read),
        Route("/view/{root}/{path:path}", view),
        Route("/raw/{root}/{path:path}", raw),
        Route("/cover/{root}/{path:path}", cover),
        Route("/subs/{root}/{path:path}", subs),
        Route("/zip/{root}/{path:path}", zip_entry),
        Route("/cbz/{root}/{path:path}", guarded("media")(cbz_page)),
        Route("/thumb/{root}/{path:path}", guarded("media")(thumb)),
        Route("/dl/{root}/{path:path}", guarded("basic")(download)),
    ]
