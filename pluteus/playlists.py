"""Playlists: a name and songs (or videos) in order, kept per user in the state database, plus the .m3u files people drop in a folder.

A playlist holds paths, not files: every time one is shown or played the library says which of them this user may open now, so a song that
moved, or lies in a folder that became private, simply is not there. The web pages, the Subsonic calls (subsonic.py) and the copies in the
upload folder all use what is here.

The copies (off by default, a choice under Settings) are written one way: from the database to `Playlists/NAME.m3u` in the upload folder. The
addresses in them are relative and lead through the libraries as WebDAV and the web pages show them, side by side with `uploads`, so a file
never tells where a library lies on the server. The same addresses work in a file somebody else made and dropped in.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from urllib.parse import unquote

from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from . import kinds, radio, uploads, web
from .bodies import read_limited
from .config import UPLOADS_ROOT
from .fs import NotFound, PathError, longpath
from .opds import writable
from .safetext import clean

log = logging.getLogger("pluteus.playlists")

MAX_NAME = 100
MAX_BODY = 4 * 1024 * 1024                      # the addresses of a full queue (2000 songs)
FOLDER = "Playlists"                            # in the user's upload folder
MARK = "#PLUTEUS-PLAYLIST"                      # the second line of a file written here: only files that carry it are replaced or deleted
_SPACES = re.compile(r"\s+")
_mirroring = threading.Lock()


class Refused(ValueError):
    """A change that cannot be made; the text says why, in words for the user."""


def clean_name(raw) -> str:
    """A playlist's name as it is stored; '' when nothing readable is left."""
    return _SPACES.sub(" ", clean(str(raw or ""))).strip()[:MAX_NAME].strip()


def playable(name: str) -> bool:
    return kinds.kind_of(name) in ("audio", "video")


def track(lib, urls, root: str, parts, title: str = "") -> dict:
    """One song or video as the player in the shell takes it (static/shell.js)."""
    item = {"title": title or os.path.splitext(parts[-1])[0], "url": urls.raw(root, parts), "view": urls.view(root, parts),
            "folder": lib.display_name(parts[-2]) if len(parts) > 1 else root}
    if kinds.kind_of(parts[-1]) == "video":                     # its picture shows under the bar; with "Sound only" a link in the bar brings it back
        item["video"], item["page"], item["linkText"] = True, item["view"], "Picture"
    return item


def open_now(lib, user, items) -> list:
    """[(index, root, parts, FileInfo)] of the items this user can open and play now, in their order."""
    items = list(items)
    return [(i, root, parts, info) for i, ((root, parts), info) in enumerate(zip(items, lib.file_infos(user, items)))
            if info is not None and playable(info.name)]


# ---- .m3u files -----------------------------------------------------------------------------------------------------------------
def resolve(here: tuple, address: str):
    """(library, parts) that a relative address in a file in folder `here` (library, *parts) leads to, or None. Above a library lie all of
    them side by side, as in WebDAV: `../../music/Artist/Song.mp3` from uploads/Playlists. Whether the user may open it is for the library."""
    steps = list(here)
    for part in address.replace("\\", "/").split("/"):
        if part == "..":
            if not steps:
                return None
            steps.pop()
        elif part not in ("", "."):
            steps.append(part)
    return (steps[0], tuple(steps[1:])) if len(steps) > 1 else None


def file_items(root: str, parts: tuple, text: str) -> list:
    """[((library, parts), title)] of the songs a local .m3u file names."""
    found = [(resolve((root, *parts[:-1]), address), title) for title, address in radio.parse_local(text)]
    return [(target, title) for target, title in found if target is not None]


def _file_text(name: str, items) -> str:
    lines = ["#EXTM3U", MARK, "#PLAYLIST:" + name]
    for root, parts in items:
        address = "/".join(("..", *parts) if root == UPLOADS_ROOT else ("..", "..", root, *parts))
        if address == clean(address) and "\n" not in address and "\r" not in address:      # else a line of UTF-8 text cannot hold the name
            lines += ["#EXTINF:-1," + os.path.splitext(parts[-1])[0], address]
    return "\n".join(lines) + "\n"


def _is_ours(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return MARK.encode() in f.read(200).splitlines()
    except OSError:
        return False


def _write_copies(lib, state, quota_mb: int, user) -> None:
    try:
        uploads.make_folder(lib.upload_dir(user, ()), FOLDER)
    except uploads.UploadError as e:
        if e.code != "exists":
            raise
    folder = longpath(lib.upload_dir(user, (FOLDER,)))
    there = {name.lower(): name for name in os.listdir(folder)}
    ours = {low for low, name in there.items() if low.endswith(".m3u") and _is_ours(os.path.join(folder, name))}
    wanted: dict = {}
    for playlist in sorted(state.playlists(user.name), key=lambda p: p["id"]):       # the oldest keeps the plain name
        stem, n = uploads.sanitize_name(playlist["name"], lib.is_hidden_name) or "Playlist", 1
        name = stem + ".m3u"
        while name.lower() in wanted or (name.lower() in there and name.lower() not in ours):
            n += 1
            name = "%s (%d).m3u" % (stem, n)
        wanted[name.lower()] = (name, _file_text(playlist["name"], playlist["items"]).encode("utf-8"))
    for low in ours - set(wanted):
        os.remove(os.path.join(folder, there[low]))
    left = quota_mb * 1024 * 1024 - uploads.tree_size(lib.upload_base(user)) if quota_mb else None
    for low, (name, raw) in wanted.items():
        before = b""
        if low in ours:
            with open(os.path.join(folder, there[low]), "rb") as f:
                before = f.read()
            if before == raw and there[low] == name:
                continue
        if left is not None:
            left -= len(raw) - len(before)
            if left < 0:
                raise uploads.UploadError("quota")
        if low in ours and there[low] != name:                  # only the letter case of the name changed
            os.remove(os.path.join(folder, there[low]))
        uploads.write_atomic(folder, name, raw)


def update_copies(lib, state, quota_mb: int, user) -> None:
    """Bring the .m3u copies in the user's upload folder in line with their playlists, when they chose to have them. The playlist itself is
    saved by now: a copy that cannot be written (the space limit, a full disk) is only noted in the log."""
    if not state.get_prefs(user.name).get("playlist_files") or not lib.uploads_enabled(user):
        return
    try:
        with _mirroring:
            _write_copies(lib, state, quota_mb, user)
    except (uploads.UploadError, NotFound, OSError) as e:
        log.warning("the playlist files of %r could not be updated: %s", user.name, e)


# ---- the web pages ----------------------------------------------------------------------------------------------------------------
def playlist_routes(*, cfg, lib, urls, state, guarded, ctx_for) -> list:
    def from_addresses(user, addresses) -> list:
        """[(library, parts)] for the player's own file addresses (/raw/...), those this user can open and play."""
        if not isinstance(addresses, list):
            raise Refused("The request was not understood.")
        prefix, found = urls.raw("", ()) + "/", []
        for address in addresses[:state.MAX_PLAYLIST_ITEMS]:
            if isinstance(address, str) and address.startswith(prefix):
                root, *parts = [unquote(part) for part in address[len(prefix):].split("/")]
                if parts:
                    found.append((root, tuple(parts)))
        return [(root, parts) for _, root, parts, _ in open_now(lib, user, found)]

    def rows(user, items, titles=None) -> list:
        return [{**track(lib, urls, root, parts, titles[i] if titles else ""), "index": i, "kind": kinds.kind_of(parts[-1])}
                for i, root, parts, _ in open_now(lib, user, items) if writable("/".join(parts))]

    def _ident(request) -> int:
        value = request.path_params["id"]
        if not (value.isascii() and value.isdigit() and len(value) <= 15):
            raise NotFound("no such playlist")
        return int(value)

    def one(user, ident: int) -> dict:
        playlist = state.playlist(user.name, ident)
        if playlist is None:
            raise NotFound("no such playlist")
        return playlist

    def create(user, data) -> dict:
        name = clean_name(data.get("name"))
        items = from_addresses(user, data.get("items"))
        if not name:
            raise Refused("Give the playlist a name.")
        if not items:
            raise Refused("There is nothing to save.")
        ident = state.playlist_create(user.name, name, items)
        if ident is None:
            raise Refused("You have %d playlists, and that is the most there can be." % state.MAX_PLAYLISTS)
        return {"id": ident, "name": name, "count": len(items), "url": urls.playlists(ident)}

    def edit(user, ident: int, data) -> dict:
        op, answer = data.get("op"), {"ok": True}
        items = from_addresses(user, data.get("items")) if op == "add" else []
        gone = set()
        if op == "tidy":
            stored = one(user, ident)["items"]
            opened = {i for i, *_ in open_now(lib, user, stored)}
            # a drive that is away is no reason to forget its songs
            gone = {item for i, item in enumerate(stored) if i not in opened and not (lib.has_root(user, item[0]) and lib.out_of_reach(user, *item))}

        def at(playlist, value) -> int:
            """The place `value`, when the song the page shows there is still the one stored there (a second tab, or an app, may have changed it)."""
            if type(value) is not int or not 0 <= value < len(playlist["items"]):
                raise Refused("The playlist has changed. Open it again.")
            return value

        def change(playlist) -> None:
            stored = playlist["items"]
            if op == "add":
                if len(stored) + len(items) > state.MAX_PLAYLIST_ITEMS:
                    raise Refused("A playlist can hold %d songs." % state.MAX_PLAYLIST_ITEMS)
                stored += items
                answer.update(count=len(stored), added=len(items), name=playlist["name"], url=urls.playlists(ident))
            elif op in ("move", "remove"):
                index = at(playlist, data.get("index"))
                if urls.raw(*stored[index]) != data.get("url"):
                    raise Refused("The playlist has changed. Open it again.")
                to = at(playlist, data.get("to")) if op == "move" else None
                item = stored.pop(index)
                if to is not None:
                    stored.insert(to, item)
            elif op == "rename":
                name = clean_name(data.get("name"))
                if not name:
                    raise Refused("Give the playlist a name.")
                playlist["name"] = answer["name"] = name
            elif op == "tidy":
                playlist["items"] = [item for item in stored if item not in gone]
            else:
                raise Refused("The request was not understood.")
        if op == "add" and not items:
            raise Refused("There is nothing to add.")
        if not state.playlist_change(user.name, ident, change):
            raise NotFound("no such playlist")
        return answer

    async def changed(request, user, work) -> JSONResponse:
        """Run a change with the JSON of the request, then bring the copies in line."""
        if user.name == cfg.anonymous_user:                      # every visitor without a login is this user
            return JSONResponse({"error": "Playlists are kept per user: sign in to make one."}, 403)
        raw = await read_limited(request, MAX_BODY)
        if raw is None:
            return JSONResponse({"error": "That is too many at once."}, 413)

        def run():
            result = work(json.loads(raw) if raw else {})
            update_copies(lib, state, cfg.upload_quota_mb, user)
            return result
        try:
            return JSONResponse(await run_in_threadpool(run))
        except Refused as e:
            return JSONResponse({"error": str(e)}, 409)
        except (PathError, ValueError, AttributeError, TypeError, RecursionError):
            return JSONResponse({"error": "The request was not understood."}, 400)

    @guarded("web")
    async def page(request, user):
        lists = await run_in_threadpool(state.playlists, user.name)
        return HTMLResponse(web.playlists_page(ctx_for(user), [(p["name"], urls.playlists(p["id"]), len(p["items"])) for p in lists]))

    @guarded("web")
    async def one_page(request, user):
        ident = _ident(request)

        def build():
            playlist = one(user, ident)
            shown = rows(user, playlist["items"])
            return web.playlist_page(ctx_for(user), playlist["name"], shown, missing=len(playlist["items"]) - len(shown),
                                     api_url="" if user.read_only else urls.playlists_api(ident))
        return HTMLResponse(await run_in_threadpool(build))

    @guarded("api")
    async def api(request, user):
        if request.method == "GET":
            lists = await run_in_threadpool(state.playlists, user.name)
            return JSONResponse({"playlists": [{"id": p["id"], "name": p["name"], "count": len(p["items"]), "url": urls.playlists(p["id"])} for p in lists]},
                                headers={"Cache-Control": "no-store"})
        return await changed(request, user, lambda data: create(user, data))

    @guarded("api")
    async def one_api(request, user):
        ident = _ident(request)

        def delete(_data):
            if not state.playlist_delete(user.name, ident):
                raise NotFound("no such playlist")
            return {"ok": True}
        return await changed(request, user, delete if request.method == "DELETE" else lambda data: edit(user, ident, data))

    def view_file(user, root: str, parts: tuple, info, text: str):
        """The page of a .m3u file that names songs in the libraries (libraryroutes.view), or None when none of them opens."""
        items = file_items(root, parts, text)[:state.MAX_PLAYLIST_ITEMS]
        shown = rows(user, [target for target, _ in items], [title for _, title in items])
        if not shown:
            return None
        return web.playlist_page(ctx_for(user), os.path.splitext(info.name)[0], shown, missing=len(items) - len(shown),
                                 file_links=(urls.browse(root, parts[:-1]), urls.download(root, parts), urls.view(root, parts) + "?as=text"))

    return [Route("/playlists", page), Route("/playlists/{id}", one_page), Route("/api/playlists", api, methods=["GET", "POST"]),
            Route("/api/playlists/{id}", one_api, methods=["POST", "DELETE"])], view_file
